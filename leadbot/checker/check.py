"""check_firm: crawl the firm's own site, confirm it is a corporate body (PECR), fit, area, one quoted fact,
published contacts (MX + MillionVerifier), contact form, channel and score."""
from __future__ import annotations

import json
from datetime import datetime, timezone
import re
import threading
import time

from ..db import norm_domain
from . import apis, corpname, fixflags, legal, names, rules
from .site import crawl, fact_pages, fetch_legal

NOT_CORPORATE = "not confirmed corporate (PECR)"
PARKED = "parked or for-sale website"


def home_text(site) -> str:
    """Visible text of the home page (title/meta/h1 first), or '' if the crawl got nothing."""
    home = next((p for p in site.pages if p.kind == "home"), site.pages[0] if site.pages else None)
    return f"{site.strong} {home.text}" if home else ""


class Reject(Exception):
    pass


def _lap(ev: dict, step: str, since: float) -> float:
    """FIND1 16 Dec: seconds spent in one checker step, added up in ev['secs'] (kept in the verified / rejected
    event; 'total' is the whole check). -> now, the start of the next step."""
    now = time.monotonic()
    secs = ev.setdefault("secs", {})
    secs[step] = round(secs.get(step, 0) + (now - since), 1)
    return now


def check_firm(ctx, firm_id: int) -> str:
    db = ctx.db
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        raise ValueError(f"no firm {firm_id}")
    final = ("dnc", "contacted", "replied", "approved", "dup", "excluded")
    if ctx.paused or firm["status"] in final:
        return firm["status"]
    cur = db.execute(f"UPDATE firms SET status='checking', updated_at=datetime('now') WHERE id=? "
                     f"AND status NOT IN ({','.join('?' * len(final))})", (firm_id, *final))
    if not cur.rowcount:                # changed to a final status a moment ago
        return db.scalar("SELECT status FROM firms WHERE id=?", (firm_id,))
    ev: dict = {}
    t0 = time.monotonic()
    try:
        upd = _check(ctx, firm, ev)
    except Reject as r:
        reason = str(r)
    except Exception as e:     # never leave a firm half-checked; a retry can run later
        reason = f"checker error ({type(e).__name__}), retry later"
        try:                   # BUG2 (16 Dec): what and where (redacted message, our file:line), like job_failed
            from leadbot.main import failure_info
            ev["error"] = failure_info(e)
        except Exception:      # noqa: BLE001 - the record is extra, the reject still happens
            ev["error"] = {"error": type(e).__name__}
    else:
        ev.setdefault("secs", {})["total"] = round(time.monotonic() - t0, 1)    # FIND1: seconds per step (_lap)
        cols = ", ".join(f"{k}=?" for k in upd)
        cur = db.execute(f"UPDATE firms SET {cols}, status='verified', reject_reason=NULL, checked_at=datetime('now'), "
                         f"updated_at=datetime('now') WHERE id=? AND status='checking'", (*upd.values(), firm_id))
        if not cur.rowcount:            # hygiene / a reply / Ray changed this firm while we were checking: theirs wins
            return db.scalar("SELECT status FROM firms WHERE id=?", (firm_id,))
        db.log_event("verified", firm_id, "checker", {**ev, "channel": upd["channel"], "score": upd["score"]})
        if upd.get("channel") in ("ray", "assist", "form"):
            try:                        # agent 10: file the check-time filter (mailto / human check)
                from leadbot.forms import prefilter
                prefilter.after_verify(ctx, firm_id)
            except Exception:           # noqa: BLE001
                pass
        return "verified"
    ev.setdefault("secs", {})["total"] = round(time.monotonic() - t0, 1)        # FIND1: seconds per step (_lap)
    from .. import ch_rate
    if ch_rate.BUSY in reason or "Companies House HTTP 429" in reason:
        # STARTUP1: Companies House is busy (our limiter is full or it said 429) - nothing is known about the firm,
        # so it goes back to the queue unchecked: no reject, no retry used, no 6-hour wait
        cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND status='checking'",
                         (firm_id,))
        if cur.rowcount:
            db.log_event("check_deferred", firm_id, "checker", {"why": "companies house busy",
                                                                "secs": ev.get("secs", {})})
            return "deferred"
        return db.scalar("SELECT status FROM firms WHERE id=?", (firm_id,))
    cur = db.execute("UPDATE firms SET status='rejected', reject_reason=?, checked_at=datetime('now'), "
                     "updated_at=datetime('now') WHERE id=? AND status='checking'", (reason, firm_id))
    if not cur.rowcount:
        return db.scalar("SELECT status FROM firms WHERE id=?", (firm_id,))
    db.log_event("rejected", firm_id, "checker", {**ev, "reason": reason})
    return "rejected"


# Rejections that say nothing about the firm itself: our own error, Companies House down, a site that timed out.
# 16 Dec: 'blocked HTTP 429' too - 'too many requests' means try later (same identity, 6 h on, at most 3 times)
RETRYABLE = re.compile(r"retry later$|^site unreachable or blocks bots \((?:ConnectTimeout|ReadTimeout|PoolTimeout|"
                       r"WriteTimeout|ConnectError|RemoteProtocolError|blocked HTTP 429)\)$")


# BLOCKB F5 (live 16 Dec 14:38 UTC): 113 firms rejected 'ConnectError' / 'ConnectTimeout' used all 3 quick retries
# within ~10 h of a burst from 15 Dec 23:06 (a site, or the network, down for a night), and the 7-day second chance
# was still days away. A network error only (never a refusal: 403 / 401 / challenge / robots / 429 stay as they
# are) gets ONE more try at least LATE_RETRY_H after its last check (kv check_retry_late:<id>).
LATE_RETRY = re.compile(r"^site unreachable or blocks bots \((?:ConnectTimeout|ReadTimeout|PoolTimeout|WriteTimeout|"
                        r"ConnectError|RemoteProtocolError)\)$")
LATE_RETRY_H = 24


def requeue_retryable(ctx, after_hours: int = 6, max_tries: int = 3, stale_checking_hours: int = 1) -> dict:
    """Put retryable rejects back to 'found' after `after_hours` (at most `max_tries` times per firm, counted in kv
    check_retry:<id>), and free firms left in 'checking' by a restart. A network error that used its tries gets one
    late try LATE_RETRY_H after its last check. Returns counts."""
    db = ctx.db
    out = {"requeued": 0, "gave_up": 0, "unstuck": 0}
    rows = db.all("SELECT id, reject_reason, checked_at FROM firms WHERE status='rejected' AND reject_reason IS NOT "
                  "NULL AND checked_at <= datetime('now', ?)", (f"-{int(after_hours)} hours",))
    late_cut = db.scalar("SELECT datetime('now', ?)", (f"-{LATE_RETRY_H} hours",))
    for r in rows:
        if not RETRYABLE.search(r["reject_reason"]):
            continue
        key = f"check_retry:{r['id']}"
        tries = int(db.kv_get(key) or 0)
        if tries >= max_tries:
            if (LATE_RETRY.search(r["reject_reason"]) and (r["checked_at"] or "") <= late_cut
                    and not db.kv_get(f"check_retry_late:{r['id']}")):
                db.kv_set(f"check_retry_late:{r['id']}", late_cut)
                db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                           "status='rejected'", (r["id"],))
                out["late"] = out.get("late", 0) + 1          # also counted in 'requeued'
                out["requeued"] += 1
                continue
            out["gave_up"] += 1
            continue
        db.kv_set(key, str(tries + 1))
        db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND status='rejected'",
                   (r["id"],))
        out["requeued"] += 1
    cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE status='checking' "
                     "AND updated_at <= datetime('now', ?)", (f"-{int(stale_checking_hours)} hours",))
    out["unstuck"] = cur.rowcount or 0
    if out["requeued"] or out["unstuck"]:
        db.log_event("check_requeued", source="checker", data=out)
    return out


def _check(ctx, firm, ev: dict) -> dict:
    db = ctx.db
    domain = firm["domain"] or norm_domain(firm["website"])
    if not domain:
        raise Reject("no website")
    from ..finder.store import terms_off_host
    if terms_off_host(domain) or terms_off_host(norm_domain(firm["website"] or "")):
        raise Reject("its website is a directory whose terms forbid reading it (TPO / RICS) - not fetched")
    hit = rules.suppressed_domain(db, domain, firm["website"])
    if hit:
        raise Reject(f"suppressed domain {hit} (exclude/DNC list)")
    hit = rules.suppressed_name(db, firm["name"])
    if hit:
        raise Reject(f"suppressed name '{hit}' (exclude/DNC/client list)")
    from . import firm_types
    ftv = firm_types.early(ctx, firm["name"], {domain})   # agent 13: councils / NHS / police / Royal Parks: no fetch
    if ftv.drop:
        raise Reject(ftv.reason)
    if domain.endswith(".gov.uk") or firm["segment"] == "portals":
        _portal(ctx, firm)

    t = time.monotonic()
    site = crawl(ctx.fetcher, firm["website"], domain, name=firm["name"])
    t = _lap(ev, "crawl", t)
    if getattr(site, "alt_from", None) and site.pages:   # NET1: the stored address failed, another spelling answered
        from ..finder.store import homepage
        fixed = homepage(site.pages[0].url) or site.pages[0].url
        ev["website_fixed"] = {"was": site.alt_from[0][:200], "why": site.alt_from[1], "now": fixed[:200]}
        db.execute("UPDATE firms SET website=?, updated_at=datetime('now') WHERE id=?", (fixed, firm["id"]))
    ev["pages"] = [p.url for p in site.pages]
    portals = getattr(site, "portals", None) or {}
    if portals:                          # links to / embeds a repair portal (Fixflo, Dwellant): strong-lead tag
        ev["portals"] = dict(portals)
        from leadbot.portal_hosts import tag
        for name, url in portals.items():
            tag(db, firm["id"], name, url, "site")
    if not site.pages:
        raise Reject(f"site unreachable or blocks bots ({site.error})")
    parked = rules.parked_reason(home_text(site), site.domains)
    if parked:
        ev["parked"] = parked
        raise Reject(PARKED)
    hit = rules.suppressed_domain(db, *site.domains)
    if hit:
        raise Reject(f"suppressed domain {hit} (site redirects there)")
    ev["phones"] = sorted(site.phones)
    for p in site.phones:
        if rules.suppressed_phone(db, p):
            raise Reject("phone number on do-not-contact / already-messaged list")
    text = site.scan        # space between elements: 'LettingsRTM' / 'SE1 7PBTel' don't hide words (agent 12)
    from . import activity
    if activity.enabled():          # Ray 16 Dec: a site that isn't in English isn't a London lead for us (before any AI)
        lang = activity.language(site)
        if lang:
            raise Reject(lang)

    # ---- fit: group-owned / chain, segment, competitor, area
    g = rules.group_or_chain(text)
    if g:
        raise Reject(g)
    from . import blocks                     # BLOCK1: a self-managed block company's own site (finder/rmc_self.py)
    is_block = blocks.is_block_firm(firm)
    if is_block:
        bj = blocks.judge(f"{site.strong} {text}", portals)
        if bj.agent_run:                     # a managing agent runs it: the agent is the lead (existing agent path)
            ev["block_agent"] = {"agent": bj.agent, "why": bj.why,
                                 "handed": bool(bj.agent) and blocks.hand_to_agent(ctx, firm, bj.agent)}
            raise Reject(blocks.AGENT_REJECT)
        if bj.self_managed:
            ev["block_self_managed"] = bj.why
    segment, firm_type, seg_score, comp = rules.classify(site.strong, text)
    if is_block:                             # what it is comes from the register, not from words on its pages
        segment, firm_type = "core", blocks.FIRM_TYPE
        ev["segment_from"] = "residents' block company (Companies House)"
    # agent 5 (Ray, 16 Dec): a firm running a Fixflo repair portal manages repairs and hires contractors - that is
    # proof enough of a target type (segment / firm-type rules only; group, competitor, area, PECR, DNC all still apply)
    from leadbot.portal_hosts import tags_of
    try:
        on_fixflo = "fixflo" in tags_of(db, firm["id"])
    except (KeyError, IndexError, TypeError):   # stub firms in tests carry no id
        on_fixflo = False
    if segment is None and on_fixflo:
        segment, firm_type = "core", "managing / letting agent (uses Fixflo)"
        ev["segment_from"] = "fixflo portal"
    if segment is None:              # the site says nothing: an official record may (agent 6, idea #5: block
        from .records import enabled as _rec_on, record_segment     # companies care of it, SIC 68320, TPI ...)
        rec = record_segment(ctx, firm) if _rec_on(ctx) else None   # (free: before the paid AI - IMP3b, 16 Dec)
        from .records import sic_only
        if rec and sic_only(rec):            # BLOCKB R8: the SIC code alone is no target type - the AI decides
            ev["sic_record"] = rec[2]
        elif rec:
            segment, firm_type, ev["segment_record"] = rec
            ev["segment_from"] = "record"
    from . import landlords                 # ENH1 (Ray 16 Dec 03:00 'its about lead'): a company that owns homes and
    sic = landlords.sic_of(db, firm) if landlords.enabled() else None      # lets / looks after them itself (free)
    if segment is None and landlords.enabled():
        j = landlords.judge(firm["name"], site.strong, text, sic)
        if j.lead:
            segment, firm_type, seg_score = "core", landlords.LABEL, max(seg_score, 2)
            ev["segment_from"] = "landlord"
            ev["landlord"] = {"why": j.why, "signals": j.signals[:6]}
    if segment is None and (firm["segment"] or "") == "subcontract_partner":    # LEAD3 (R1 A2): a contractor the
        from . import subcontract                     # register finder found (lane OFF: at_check is None, as before)
        sub = subcontract.at_check(ctx, firm, site, text)
        if sub is not None:
            ev["subcontract"] = sub.as_ev()
            if sub.lead:
                segment, firm_type, seg_score = subcontract.SEGMENT, subcontract.FIRM_TYPE, max(seg_score, 2)
                ev["segment_from"] = "subcontract judge"
    # IMP3b (16 Dec, AI cost): when the free rules can't tell, the paid AI segment call waits until the free checks
    # below (area, PECR, still alive) have passed - a firm those reject never costs an AI call.
    ev["segment_by"] = "rules" if segment else "none"          # IMP1: where the segment came from
    ai_segment = segment is None and getattr(ctx.llm, "available", False) and _ai_segment_deferred(ctx)
    if segment is None and getattr(ctx.llm, "available", False) and not ai_segment:
        t = _lap(ev, "rules", t)
        segment, firm_type, comp = _llm_segment(ctx, firm["name"], site, comp, domain, firm_id=firm["id"])
        t = _lap(ev, "ai", t)
        ev["segment_by"] = "ai" if segment else "ai: none"
    if segment is None and not ai_segment:
        raise Reject("no target segment fit (site doesn't show a target type)")
    # agent 8: target-looking firms that never/rarely hire contractors (agent 13: + parks / museums / public bodies;
    # agent 5: a firm that runs a Fixflo repair portal manages property, so a firm-type drop doesn't apply)
    from . import finance_legal              # ENH1: two drop rules judged again on the firm's own signals
    ftv, skip, kept = firm_types.judged(ctx, firm["name"], site.strong, text, site.domains | {domain}, sic)   # BUG1: shared
    if is_block and ftv.drop and ftv.key not in blocks.DROPS_KEPT:     # BLOCK1: agents' drops don't fit a block
        keys = {r.get("key") for r in firm_types.config(ctx).get("drop") or []} - set(blocks.DROPS_KEPT)
        kept.append(f"{blocks.KEEP_WHY} (not '{ftv.key}')")
        ftv = firm_types.verdict(ctx, firm["name"], site.strong, text, site.domains | {domain}, skip=keys)
    if kept:
        ev["firm_type_kept"] = "; ".join(kept)
    if ftv.drop and not (on_fixflo and ftv.key not in ("public_body", "public_attraction")):
        raise Reject(ftv.reason)
    if landlords.enabled() and not on_fixflo and finance_legal.KEY not in skip and \
            landlords.finance_only(firm["name"], site.strong, text, sic):
        raise Reject(landlords.FINANCE_REASON)          # ENH1: only funds / lends / advises / invests
    from . import umbrella as _umb           # ENH1: membership / umbrella bodies, directories, redress schemes
    if _umb.enabled() and not on_fixflo:
        umb, umb_why = _umb.judge(firm["name"], site.strong, text, site.domains | {domain})
        if umb:
            ev["umbrella"] = umb_why
            raise Reject(_umb.UMBRELLA)
    if ftv.reason:
        ev["firm_type_rank"] = ftv.reason
    if not ai_segment:
        segment, firm_type = _segment_rules_after(ctx, firm, site, text, ev, segment, firm_type, seg_score, comp)
    places = (ctx.tunables.get("areas", "boroughs", default=[]) or []) + (ctx.tunables.get("areas", "towns", default=[]) or [])
    postcodes = list(site.postcodes) + ([firm["postcode"]] if firm["postcode"] else [])
    from . import area as _area             # ENH1 16 Dec: wider postcode reading, one more page, landline fallback
    t = _lap(ev, "rules", t)
    ar = _area.decide(ctx, firm, site, places)
    t = _lap(ev, "area", t)
    closeness, best_pc, place = ar.closeness, ar.best_pc, ar.place
    ev.update(postcodes=postcodes[:10], closeness=closeness)
    extra = [p for p in ar.postcodes if p not in postcodes]
    if extra:
        ev["postcodes_more"] = extra[:10]
    if ar.how not in ("postcode", "none"):
        ev["area_how"] = ar.how
    if ar.more:
        ev["area_more"] = ar.more
    if closeness == 0.0:
        raise Reject(ar.reject)
    from . import oddities as _odd           # BUG1 (live: GP Properties, Dublin, with one London registered office)
    far = _odd.abroad(site.strong, text, list(dict.fromkeys(postcodes + list(ar.postcodes))))
    if far:
        raise Reject(far)

    # ---- corporate (PECR)
    t = _lap(ev, "rules", t)
    try:
        corp = _corporate(ctx, firm, site, domain)
    except Reject as r:                 # not shown on the usual pages: the firm's legal pages (agent 13)
        corp = _legal_corporate(ctx, firm, site, str(r), ev)
    finally:
        t = _lap(ev, "corporate", t)
    ev["corporate_evidence"] = corp.pop("evidence")
    ch_name = corp.pop("ch_name", None)
    hit = rules.suppressed_name(db, ch_name)
    if hit:
        raise Reject(f"registered name matches suppressed '{hit}'")
    new_name = _better_name(db, firm, site, ch_name, places, ev)     # IMP6: page-title names ('London EC2M')
    name = new_name or firm["name"]
    if not is_block:                    # BLOCKLINE: its Companies House managing-agent row, linked now (not ~1 h later)
        _link_agent(ctx, firm, corp.get("company_no"), [ch_name, new_name], postcodes + list(ar.postcodes), ev)

    # ---- still alive? (Ray 16 Dec 02:18: no dead or forgotten companies; checker/activity.py)
    act = activity.verdict(ctx, firm, site, corp.get("company_no"))
    t = _lap(ev, "activity", t)
    if act.drop:
        ev["activity"] = act.as_ev()
        raise Reject(act.reason)
    if act.signs or act.reason or act.newest_year:
        ev["activity"] = act.as_ev()

    if ai_segment:                   # IMP3b: area, PECR and still-alive all passed - now the paid segment call
        t = _lap(ev, "rules", t)
        segment, firm_type, comp = _llm_segment(ctx, firm["name"], site, comp, domain, firm_id=firm["id"])
        t = _lap(ev, "ai", t)
        ev["segment_from"] = ev.get("segment_from") or "ai"
        ev["segment_by"] = "ai" if segment else "ai: none"
        if segment is None:
            ev.update(segment=None, finder_segment=firm["segment"], segment_score=seg_score, competitor_score=comp)
            raise Reject("no target segment fit (site doesn't show a target type)")
        segment, firm_type = _segment_rules_after(ctx, firm, site, text, ev, segment, firm_type, seg_score, comp)

    # ---- the personal fact
    t = _lap(ev, "rules", t)
    use_llm = True
    if db.kv_get(f"fact_nollm:{firm['id']}") == "1":     # re-run of a recent 'no fact' reject: the AI found none
        use_llm = False
        db.kv_set(f"fact_nollm:{firm['id']}", "used")
    # Ray (16 Dec): quotes switched off -> no quote search at all (no AI spend); the no-quote wording is used
    fact = _fact(ctx, name, site, places, use_llm=use_llm) if rules.quotes_on(ctx) else None
    fact_fb = False
    if fact is None:
        if (firm["source"] or "") == "forms_used":
            fact = (None, None, None)      # Ray's past form firms: rotation wording doesn't need a fact
        elif rules.fact_fallback_on(ctx) or not rules.quotes_on(ctx):
            # agent 13 (coordinator, 15 Dec): a firm that passed fit, area and PECR isn't dropped for want of a
            # quotable sentence; it gets the no-fact wording (writer: '-nf' variants, messages.fact_fallback=1)
            fact, fact_fb = (None, None, None), True
            ev["fact_fallback"] = True
        else:
            raise Reject("no verifiable fact")

    # ---- contacts + form + channel
    t = _lap(ev, "fact", t)
    contacts = _contacts(ctx, firm["id"], site, domain, own_only=is_block)
    t = _lap(ev, "contacts", t)
    form_url, notes = _form(ctx, firm["id"], site, ev)
    t = _lap(ev, "form", t)
    from .site import site_no_solicit     # REVIEW1 S1: a notice on the home / contact / about page stops every channel
    nos = site_no_solicit(site) or db.kv_get(f"{NO_SALES_KV}{firm['id']}")     # N4: sticky once seen
    if nos:
        notes = {**({"has_form": False} if not notes else notes), "no_solicitation_site": nos}
        db.kv_set(f"{NO_SALES_KV}{firm['id']}", nos)
    if is_block and form_url and not blocks.own_host(form_url, site.domains | {domain}):
        ev["form_offsite"] = form_url            # BLOCK1: only the block's own website form, never someone else's
        form_url, notes = None, {**(notes or {}), "has_form": False, "offsite": True}
    from . import subcontract              # LEAD3: a subcontractor application / supply-chain form is never ours
    if segment == subcontract.SEGMENT and subcontract.application_form(form_url):
        ev["subcontract_form_skipped"] = form_url
        form_url, notes = None, {}
    if form_url and notes:          # agent 10: learned human checks, mailto (leadbot/forms/prefilter.py)
        sig = (site.form_flags or {}).get("signals")
        if sig and not notes.get("signals") and form_url == site.form_url:
            notes = {**notes, "signals": sig}
        try:
            from leadbot.forms import prefilter
            notes = prefilter.at_check(ctx, firm["id"], notes)
        except Exception as e:      # noqa: BLE001 - the filter is extra, never stops a check
            ev["prefilter_error"] = type(e).__name__
    sendable = [c for c in contacts if contact_sendable(ctx, c)]
    # Ray (15 Dec): form leads first. 'form' whenever there's a usable form without a CAPTCHA; email only when
    # there's no such form; neither -> not a lead for us.
    platform_widget = bool(notes.get("platform_widget")) or (
        bool(notes.get("platform") or _finder_hint(ctx, firm["id"], "agent_platform"))
        and notes.get("form_kind") in ("valuation", "unknown"))
    if platform_widget:
        notes["platform_widget"] = True
    if form_url and usable_form(notes) and not (platform_widget and sendable):
        channel = "form"
    elif form_url and notes.get("mailto") and _by_hand_on(ctx):   # agent 10: a mailto 'form' -> by-hand list (off live)
        channel = "ray"
    elif form_url and notes.get("human_check") and _assist_wanted(ctx, notes):
        channel = "assist"                          # agent 10: a human check on the page -> Ray's CAPTCHA queue
    elif sendable:      # no usable no-CAPTCHA form, or an estate-agency platform widget: email is better there
        channel = "email"
    elif notes.get("inspect_transient") and not form_url:
        raise Reject(f"form check failed ({notes.get('inspect_reason') or 'site not loading'}), retry later")
    elif form_url and _assist_wanted(ctx, notes):   # only a CAPTCHA form: Ray solves it (CAPTCHA assist, agent 14)
        channel = "assist"
    else:
        raise Reject(no_channel_reason(notes))
    big = {}
    try:                # IMP4 (Ray 16 Dec 03:12 / 03:34): firms managing 20+ blocks and Fixflo / Dwellant users get a
                        # professional email, not forms
        from . import big_managers
        channel, n_blocks, why_big = big_managers.route(ctx, firm, (site.text or "") + " " + (site.strong or ""),
                                                        channel, sendable, domain)
        if n_blocks:
            big = {"big_blocks": n_blocks}
            ev["blocks"] = {"n": n_blocks, "why": why_big}
            if channel == "email" and n_blocks >= big_managers.min_blocks(ctx):
                ev["big_manager"] = why_big
        if channel == "email" and "repair portal" in why_big:       # Ray 03:34: Fixflo / Dwellant user
            ev["portal_user"] = why_big
    except Exception as e:      # noqa: BLE001 - routing is extra, never stops a check
        ev["big_manager_error"] = type(e).__name__
    stop = stop_note(notes)
    if stop and channel != "none":   # R3 round 4: 'no sales approaches' / blocks bots - no email, no form, no queue
        ev["no_contact"] = {"was": channel, "why": stop}
        channel = "none"
    seg_cfg = ctx.tunables.get("segments", segment, default={}) or {}
    evidence = min(1.0, 0.6 + (0.2 if corp["strong"] else 0) + (0.1 if any(not c["is_generic"] for c in sendable) else 0)
                   + (0.1 if any(c["verify_status"] == "good" for c in sendable) else 0))
    pot = _potential(ctx, firm, site, ev)          # IMP2d (Ray 16 Dec): per-lead job potential + its reasons
    landlord_factor = 1.0
    if ev.get("segment_from") == "landlord":       # ENH1: landlord companies ranked by their own job potential
        from .potential import queue_factor
        landlord_factor = queue_factor(pot.get("potential")) if pot.get("potential") is not None else 0.85
        ev["landlord_factor"] = round(landlord_factor, 3)
    return {
        **pot,
        **big,
        "segment": segment, "firm_type": firm_type, "area": firm["area"] or place or (best_pc or "").split(" ")[0] or None,
        "postcode": firm["postcode"] or best_pc, "company_no": corp["company_no"], "company_type": corp["company_type"],
        "company_status": corp["company_status"], "is_corporate": 1,
        **_queue_score(ctx, round(float(seg_cfg.get("weight", 0.5)) * closeness * evidence * ftv.factor * act.factor
                                  * landlord_factor
                                  * rules.block_manager_factor(ctx, segment, firm_type, firm["firm_type"], site.strong, ev,
                                                             name=firm["name"]),
                                  3), notes),
        "angle": seg_cfg.get("angle"), "fact_text": fact[0], "fact_quote": fact[1], "fact_url": fact[2],
        "fact_fallback": 1 if fact_fb else 0,
        "form_url": form_url, "form_notes": json.dumps(notes) if form_url or notes.get("no_solicitation_site") else None,
        "channel": channel,
        "phones": json.dumps(sorted(site.phones)) if site.phones else None,
        **({"name": new_name} if new_name else {}),
    }


def _link_agent(ctx, firm, company_no, names, postcodes, ev: dict) -> None:
    """BLOCKLINE (research R1 round 8, Fowler & Spenceley): a new firm was found, checked and sent its first form
    within ~1 minute, but its agent -> firm link waited for the next agents run (~70 min), so no first message ever
    carried the Companies House line (0 of 431). Link here, right after the corporate step proved the company, with
    agent_relink's strict matcher: company number, or exact name + the agent's office postcode - never a name alone.
    Never stops a check."""
    try:
        from leadbot.finder.agent_relink import link_at_check
        rec = apis.cached_profile(company_no) if company_no else None      # no Companies House call
        pcs = list(postcodes) + ([rec["postcode"]] if rec and rec.get("postcode") else [])
        linked = link_at_check(ctx, firm, company_no, [n for n in names if n], pcs)
        if linked:
            ev["ch_agent_link"] = linked[:3]
    except Exception as e:              # noqa: BLE001 - the link is extra
        ev["ch_agent_link_error"] = type(e).__name__


NAME_RECHECK = "name looks like a page title, no registered or site name to use (needs re-check)"


def _better_name(db, firm, site, ch_name, places, ev) -> str | None:
    """IMP6 (16 Dec): web-search firms carry a placeholder name from the page title, and live ones read 'London EC2M',
    'Brentwood Brentwood', 'HOME', 'Managing agent'. That name goes into the subject line and the message. A junk
    placeholder name is replaced by the Companies House name the corporate check just confirmed, else by the site's
    own og:site_name; with neither the firm is rejected for a re-check, so nothing is sent under a page title.
    Returns the new name, or None to keep the current one."""
    if not fixflags.ON.get("junk_names") or (firm["source"] or "") not in names.PLACEHOLDER_SOURCES:
        return None
    why = names.junk_name(firm["name"], places)
    if not why and (firm["name"] or "").strip().lower() in {firm["domain"] or "", norm_domain(firm["website"]) or ""}:
        why = "the firm's domain (a web-search placeholder)"      # LEAD3: Brave names never come from a result
    if not why:
        return None
    pick = names.better_name(ch_name, site.site_name, places)
    if not pick:
        ev["junk_name"] = {"name": firm["name"], "why": why}
        raise Reject(NAME_RECHECK)
    new, src = pick
    if src == "og:site_name" and rules.suppressed_name(db, new):
        raise Reject(f"site name matches suppressed '{rules.suppressed_name(db, new)}'")
    ev["renamed_from"] = {"name": firm["name"], "why": why, "to": new, "source": src}
    return new


def _potential(ctx, firm, site, ev: dict) -> dict:
    """{'potential', 'potential_why'} for the firm being verified (checker/potential.py); {} if it can't be scored."""
    try:
        from . import potential
        fid = firm["id"]
        text = (site.text or "") + " " + (site.strong or "")
        p, why = potential.score(ctx.db, fid, text, ev, getattr(site, "portals", None))
        ev["potential"] = {"score": p, "why": why}
        return {"potential": p, "potential_why": " · ".join(why)}
    except Exception:              # noqa: BLE001 - a score never stops a check (and stub firms carry no id)
        return {}


def _portal(ctx, firm) -> None:
    ctx.db.queue_for_ray("portal", f"Supplier portal / tenders only: {firm['name']}",
                         "Council or large housing association: register via their supplier portal (Ray only).",
                         firm["website"], firm["id"])
    raise Reject("council / large housing association: supplier portal only, listed for Ray")


SEGMENT_AI_FAILED = "segment check failed (AI error), retry later"     # IMP1: retried (RETRYABLE), not a 'no fit'


def _segment_rules_after(ctx, firm, site, text, ev, segment, firm_type, seg_score, comp):
    """The segment-dependent rules, run once the segment is known (straight away when the free rules decided it;
    after area / PECR / still-alive when the paid AI had to - IMP3b). -> (segment, firm_type)."""
    # The firm's own website must show it is one of our target types (the finder's guess is not enough), unless an
    # official record does.
    firm_type = firm_type or firm["firm_type"]
    ev.update(segment=segment, finder_segment=firm["segment"], segment_score=seg_score, competitor_score=comp)
    from . import oddities                    # agent 6 (Ray 16 Dec): what the firm IS by its own name / headline
    odd, odd_why, segment, firm_type = oddities.judge(firm["name"], site.strong, segment, firm_type)
    if odd == "reject":
        raise Reject(odd_why)
    if odd == "relabel":
        ev["relabel"] = odd_why
        ev["segment"] = segment
    seg_weight = float((ctx.tunables.get("segments", segment, default={}) or {}).get("weight", 0.5))
    if seg_weight <= 0:
        raise Reject(f"segment '{segment}' is switched off")
    from . import blocks                      # BLOCK1: a residents' block company at Companies House is no contractor
    block_spared = blocks.is_block_firm(firm) and not _finder_hint(ctx, firm["id"], "fm_sic")   # BLOCKB: not a
    if comp >= 3 and comp > seg_score and segment not in rules.FINDER_SELLER and not block_spared \
            and segment != "subcontract_partner":          # LEAD3: already judged a firm that gives work out
        from . import subcontract           # LEAD3 (Ray 16 Dec: contractors that subcontract are a lead type) -
        sub = subcontract.at_check(ctx, firm, site, text)     # None while contact_rules.subcontract_lane is off
        if sub is not None:
            ev["subcontract"] = sub.as_ev()
            if sub.lead:
                ev["segment"] = subcontract.SEGMENT
                return subcontract.SEGMENT, subcontract.FIRM_TYPE
        raise Reject(subcontract.COMPETITOR_REASON)
    if rules.large_landlord(text) and segment == "core":
        _portal(ctx, firm)
    return segment, firm_type


def _ai_segment_deferred(ctx) -> bool:
    """fixflags 'segment_ai_last' (IMP3b, 16 Dec): the paid segment call runs after the free checks. On by default."""
    return bool(fixflags.ON.get("segment_ai_last", True))


# IMP3b (16 Dec): the AI says 'none' to ~87% of the sites the free rules can't place (live, fixed path). A site with
# not one word from ANY of our segments' worlds (property, lettings, blocks, fire safety, kitchens, claims ...) is
# almost never a target. 'Shadow' first: the AI is still asked and the bot records what it said for those sites; the
# gate only starts skipping the call once >= GATE_MIN_SAMPLES shadow answers show <= GATE_MAX_YES of them were targets.
PROPERTY_WORDS = re.compile(
    r"\b(?:propert(?:y|ies)|lettings?|letting agents?|landlords?|tenants?|tenanc(?:y|ies)|leasehold\w*|freehold\w*|"
    r"blocks? of flats|block manage\w*|managing agents?|estate agents?|estates?|residential|housing|homes?|flats?|"
    r"apartments?|buildings?|maintenance|repairs?|refurbish\w*|surveys?|surveyors?|surveying|facilities|"
    r"accommodation|rental|rent(?:ing|ed)?|leases?|portfolio|real estate|service charges?|hmos?|co-?living|"
    r"students?|care homes?|almshouses?|fire (?:safety|risk|doors?)|eicr|electrical|damp|mould|leak\w*|"
    r"kitchens?|bathrooms?|flooring|doors?|windows?|plumb\w*|insurance|claims?|loss (?:adjust|assess)\w*|"
    r"restoration|health and safety|asbestos|epc|inventor(?:y|ies)|rtm|rmc|leaseholders?|housing association)\b", re.I)
GATE_MIN_SAMPLES = 150
GATE_MAX_YES = 0.02


def _gate_state(ctx) -> str:
    """'off' | 'shadow' | 'on'. fixflags 'segment_gate' (default 'auto': shadow until the evidence says on)."""
    mode = fixflags.ON.get("segment_gate", "auto")
    if mode in (False, "off"):
        return "off"
    if mode in (True, "on"):
        return "on"
    if ctx.db.kv_get("segment_gate_on") == "1":
        return "on"
    try:
        rows = ctx.db.all("SELECT data FROM events WHERE type='segment_gate' AND ts >= datetime('now','-14 days')")
        said = [json.loads(r["data"]).get("ai_segment") for r in rows]
        if len(said) >= GATE_MIN_SAMPLES and sum(1 for x in said if x) / len(said) <= GATE_MAX_YES:
            ctx.db.kv_set("segment_gate_on", "1")
            ctx.db.log_event("segment_gate_switched_on", None, "checker",
                             {"samples": len(said), "targets": sum(1 for x in said if x)})
            return "on"
    except Exception:                 # noqa: BLE001
        pass
    return "shadow"


SEG_AI_TEXT = 2000          # IMP3b: half the old 4000 characters, the most telling text first
SEG_AI_CACHE_DAYS = 90
SEG_PROMPT_V = "2"          # ENH1 16 Dec: landlord companies are core; finance / investment-only firms are none
SEG_MAX_TOKENS = 250
# FIND1 16 Dec (live 24 h: 205 of ~1,700 segment answers came back EMPTY at the 250-token limit - 'stop=max_tokens,
# 0 chars' - and 32 firms failed on all 4 tries, so they were dropped for good after passing area, PECR and
# still-alive): an answer cut off at the limit gets ONE immediate retry with more room, instead of a 'retry later'
# that re-reads the whole site 6 hours on and fails the same way.
SEG_RETRY_TOKENS = 1024


def _seg_ask(ctx, system: str, user: str, firm_id=None):
    """The segment AI's JSON answer; cut off at the token limit -> asked once more with SEG_RETRY_TOKENS (an error
    from that second answer goes to the caller, which logs it and retries the firm later, as before)."""
    try:
        return ctx.llm.json(system, user, max_tokens=SEG_MAX_TOKENS, purpose="checker:segment")
    except Exception as e:            # noqa: BLE001
        if "stop=max_tokens" not in str(e):
            raise
        first = str(e)[:160]
    d = ctx.llm.json(system, user, max_tokens=SEG_RETRY_TOKENS, purpose="checker:segment")
    try:
        ctx.db.log_event("segment_llm_retry", firm_id, "checker", {"first": first, "ok": isinstance(d, dict)})
    except Exception:                 # noqa: BLE001
        pass
    return d
_SEG_PAGE_HINT = re.compile(r"about|who-we-are|what-we-do|services|our-services|management|lettings|landlords", re.I)


def segment_text(site, limit: int = SEG_AI_TEXT) -> str:
    """What the segment AI reads: the home page's own lines first, then about / services pages, then the rest -
    at most `limit` characters (IMP3b: the classifier needs the headline and what the firm does, not every page)."""
    pages = list(site.pages or [])
    home = [p for p in pages if p.kind == "home"][:1]
    hinted = [p for p in pages if p not in home and (p.kind == "about" or _SEG_PAGE_HINT.search(p.url or ""))]
    rest = [p for p in pages if p not in home and p not in hinted and p.kind != "contact"]
    out, left = [], limit
    for p in home + hinted + rest:
        if left <= 0:
            break
        chunk = (p.body or p.text or "")[:max(0, min(left, 900 if p in rest else left))]
        if chunk.strip():
            out.append(chunk)
            left -= len(chunk) + 2
    return "\n\n".join(out)[:limit]


def _seg_cache_get(ctx, domain: str | None):
    if not domain:
        return None
    try:
        raw = ctx.db.kv_get(f"segai:{domain}")
        if not raw:
            return None
        d = json.loads(raw)
        if (datetime.now(timezone.utc).replace(tzinfo=None) - datetime.fromisoformat(d["at"])).days > SEG_AI_CACHE_DAYS:
            return None
        if not d.get("segment") and d.get("v") != SEG_PROMPT_V:   # ENH1: a 'none' from the older prompt is asked again
            return None
        return d
    except Exception:                 # noqa: BLE001 - a bad cache entry just means asking again
        return None


def _seg_cache_put(ctx, domain: str | None, d: dict) -> None:
    if not domain:
        return
    try:
        ctx.db.kv_set(f"segai:{domain}", json.dumps({**d, "at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")}))
    except Exception:                 # noqa: BLE001
        pass


def _llm_segment(ctx, name, site, comp, domain: str | None = None, firm_id=None):
    """Paid AI segment verdict, used only when the free rules can't tell. IMP3b (16 Dec, AI cost): half the text
    (headline + about/services first) and the verdict remembered per website for 90 days (a re-check, rotation or a
    second firm on the same site doesn't pay again)."""
    segs = ctx.tunables.get("segments", default={}) or {}
    no_words = not PROPERTY_WORDS.search(f"{site.strong}\n{site.text}")
    gate = _gate_state(ctx) if no_words else "off"
    if gate == "on":                  # proven: sites with none of these words are never targets - no paid call
        try:
            ctx.db.execute("INSERT INTO events(type, source, data) VALUES ('segment_ai', 'checker', ?)",
                           (json.dumps({"gated": True}),))
        except Exception:             # noqa: BLE001
            pass
        return None, None, comp
    d = _seg_cache_get(ctx, domain)
    cached = d is not None
    try:                              # a daily count for the AI spend guard / report: paid calls vs cache hits
        ctx.db.execute("INSERT INTO events(type, source, data) VALUES ('segment_ai', 'checker', ?)",
                       (json.dumps({"cached": d is not None}),))
    except Exception:                 # noqa: BLE001
        pass
    if d is None:
        try:
            d = _seg_ask(
                ctx,
                "Classify a UK firm for a London repairs contractor's outreach. Segments and their firm types: "
                + json.dumps({k: v.get("types", []) for k, v in segs.items()})
                + ". Judge the firm by what it does itself: a company that owns residential homes AND lets or looks "
                "after them itself (its own rental portfolio, tenants, maintenance) is 'core'; a firm that only funds, "
                "lends, advises, raises capital or invests (finance, asset / wealth management, bridging or "
                "development finance, insurance capital) and does not look after buildings itself is 'none'."
                + ' Return {"segment": "<segment key or none>", "firm_type": "<short>", "repair_contractor": true|false}.',
                f"Firm: {name}\nHome page: {site.strong}\n\n{segment_text(site)}", firm_id)
        except Exception as e:        # IMP1: an AI error is not a verdict - logged, and the firm is retried later
            try:
                ctx.db.log_event("segment_llm_error", firm_id, "checker", {"error": str(e)[:200] or type(e).__name__})
            except Exception:
                pass
            raise Reject(SEGMENT_AI_FAILED)
        if not isinstance(d, dict):
            raise Reject(SEGMENT_AI_FAILED)
        _seg_cache_put(ctx, domain, {"segment": d.get("segment"), "firm_type": d.get("firm_type"),
                                     "repair_contractor": bool(d.get("repair_contractor")), "v": SEG_PROMPT_V})
    seg = d.get("segment") if d.get("segment") in segs else None
    if gate == "shadow" and not cached:   # what the AI said for a no-property-words site (the gate's evidence)
        try:
            ctx.db.log_event("segment_gate", firm_id, "checker", {"ai_segment": seg, "domain": domain})
        except Exception:             # noqa: BLE001
            pass
    return seg, (d.get("firm_type") or None) if seg else None, comp + (10 if d.get("repair_contractor") else 0)


# ---------------------------------------------------------------- corporate check
def _corporate(ctx, firm, site, domain: str) -> dict:
    out = {"company_no": None, "company_type": None, "company_status": None, "strong": True}
    text = site.text
    if apis.is_public_body(domain):
        return {**out, "company_type": "public-body", "company_status": "active",
                "evidence": f"public body domain ({domain})"}
    if re.search(r"\bsole trader\b|\b(?:is|are) an? (?:ordinary )?partnership\b", text, re.I):
        raise Reject("sole trader / ordinary partnership (PECR)")
    st = site.statements
    stated = None
    if "society" in st:
        stated = ("registered-society", st["society"])
    elif "cio" in st:
        stated = ("charitable-incorporated-organisation", st["cio"])
    elif "charter" in st:
        stated = ("royal-charter", st["charter"])
    has_key = bool(ctx.settings.companies_house_key)
    if (reg := corpname.from_register(ctx, firm, site)):    # register firm + number/postcode on its site (agent 12)
        return {**out, **reg}
    from . import society                                   # IMP6 (coordinator 16 Dec): a society / HA / co-op's
    if (reg := society.prove(ctx, firm, site)):             # own registration number on its site (FCA society no.
        return {**out, **reg}                               # at Companies House, or the regulator's list) + name
    # Directory listings (agent 3): the directory gave the company number; one Companies House look-up confirms it
    if firm["company_no"] and (firm["source"] or "").startswith("directory:") and has_key and not site.company_numbers:
        try:
            rec = apis.ch_profile(ctx, firm["company_no"])
        except apis.APIError as e:
            raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
        if apis.is_corporate_record(rec):
            listing = firm["corporate_evidence"] if "corporate_evidence" in firm.keys() else None
            return {**out, "company_no": rec["number"] or firm["company_no"], "company_type": rec["type"],
                    "company_status": "active",
                    "evidence": {"directory_listing": listing, "companies_house": rec["name"]}, "ch_name": rec["name"]}
    if site.company_numbers and has_key:
        why = "company number on site is not an active Companies House record"
        for no, quote, url in site.company_numbers:
            try:
                rec = apis.ch_profile(ctx, no)
            except apis.APIError as e:
                raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
            if apis.is_corporate_record(rec):
                return {**out, "company_no": rec["number"] or no, "company_type": rec["type"], "company_status": "active",
                        "evidence": {"quote": quote, "url": url, "companies_house": rec["name"]}, "ch_name": rec["name"]}
            if rec:
                why = f"Companies House {no} is {rec['status']} {rec['type']}"
        if not stated:      # the number isn't an active company: the name may still be (agent 12)
            return corpname.by_name(ctx, firm, site, out, f"{NOT_CORPORATE}: {why}")
    if stated:
        quote, url = stated[1]
        return {**out, "company_type": stated[0], "company_status": "active", "evidence": {"quote": quote, "url": url}}
    if site.company_numbers and "charity" in st:   # charitable company, no CH key to confirm the number
        no, quote, url = site.company_numbers[0]
        return {**out, "company_no": no, "company_type": "charitable-company", "company_status": "active",
                "evidence": {"quote": quote + " | " + st["charity"][0], "url": url}}
    if not has_key:
        raise Reject(f"{NOT_CORPORATE}: no Companies House key")
    # no number on the site: exact name match, plus 'Name Ltd' on the site or the registered postcode on the site
    return corpname.by_name(ctx, firm, site, out, NOT_CORPORATE)


def _legal_corporate(ctx, firm, site, reason: str, ev: dict) -> dict:
    """The corporate check found nothing on the usual pages: read up to 3 of the firm's legal pages (privacy, terms,
    complaints, legal, cookies) through the polite fetcher and try again there, with the same rule (its own
    Ltd / LLP / PLC or company number, active at Companies House) plus a tie to the firm (checker/legal.py).
    Nothing found -> the original reject. Companies House down / no key -> the original reject too.
    ENH1 (16 Dec, approved for Ray, strict): then the 'name+domain+postcode' proof (checker/namepostcode.py) - the
    site's own name exactly an active company's, a site postcode its registered office / officer address, and
    nothing on the site (legal pages included) naming another entity or a sole trader."""
    if not legal.rescuable(reason):
        raise Reject(reason)
    pages: list = []
    if fixflags.ON.get("legal_pages"):
        try:
            most = int((ctx.tunables.get("checker", "legal_pages_max", default=3) if ctx.tunables else 3) or 0)
        except Exception:
            most = 3
        pages, tried = fetch_legal(ctx.fetcher, site, min(most, 3))
        ev["legal_pages"] = tried
        res = legal.prove(ctx, firm, site, pages)
        if res is not None:
            ev["corporate_via"] = "legal_page"
            return res
    from . import namepostcode
    res = namepostcode.prove_agent(ctx, firm, site, pages, ev)      # ENH1: a block-company agent's own number
    if res is not None:
        ev["corporate_via"] = namepostcode.AGENT_PROOF
        return res
    res = namepostcode.prove(ctx, firm, site, pages, ev)
    if res is None:
        raise Reject(reason)
    ev["corporate_via"] = namepostcode.PROOF
    return res


# ---------------------------------------------------------------- fact
QUOTE_MAX_WORDS = 45          # INV3 15 Dec: long website sentences made the JSON overflow max_tokens
FACT_MAX_TOKENS = 500


def trim_quote(quote: str) -> str:
    """The AI's quote, at most QUOTE_MAX_WORDS whole words (the start of a longer sentence), with a trailing '...'
    or '…' removed. A prefix of a sentence on the page is still a word-for-word match, so _verify_quote still
    checks it against the site exactly."""
    q = rules.ws(quote)
    q = re.sub(r"\s*(?:\.\.\.|…)\s*$", "", q)
    words = q.split()
    return " ".join(words[:QUOTE_MAX_WORDS]) if len(words) > QUOTE_MAX_WORDS else q


def _verify_quote(site, quote: str, url: str | None):
    """The page the quote is on, or None. The quote may be the first words of a longer sentence (a prefix match):
    it still has to appear on the page word for word."""
    q = trim_quote(quote)
    if len(q.split()) < 5:
        return None
    pages = sorted(site.pages, key=lambda p: p.url != url)
    return next((p.url for p in pages if rules.quote_in(q, p.text)), None)


_PRONOUNS = re.compile(r"(?i)\b(we|we're|we've|our|ours|us|you|your|yours|i|my)\b")


def short_firm(name: str) -> str:
    """The name a person would use: 'ACME BLOCK MANAGEMENT LTD' -> 'Acme Block Management';
    'Lawson Rutter Estate Agents in Fulham, Hammersmith & West Kensington' -> 'Lawson Rutter Estate Agents'."""
    s = re.split(r"\s+[|\u2013\u2014-]\s+|:\s|,\s|\s+\(", (name or "").strip())[0]
    parts = re.split(r"\s+in\s+(?=[A-Z])", s)
    if len(parts) > 1 and len(parts[0].split()) >= 2:
        s = parts[0]
    s = re.sub(r"(?i)[\s,]+(ltd\.?|limited|llp|plc|cic)\.?$", "", s.strip()).strip(" ,.-")
    if s.isupper():
        s = " ".join(w if len(w) <= 3 and w.isalpha() and w not in ("THE", "AND") else w.title()
                     for w in s.split()).replace("&", "&")
    return s


def fact_ok(fact: str, firm_short: str) -> bool:
    """A clause that completes 'I saw that ...': third person, starts with the firm's name, short, no pronouns."""
    words = fact.split()
    first = re.sub(r"'s$", "", (firm_short.split() or [""])[0].lower())
    return (4 <= len(words) <= 24 and bool(first) and re.sub(r"'s$", "", words[0].lower()) == first
            and not _PRONOUNS.search(fact) and not fact.endswith("?") and not rules.bad_fact(fact))


def _fact(ctx, name: str, site, places, use_llm: bool = True) -> tuple[str, str, str] | None:
    short = short_firm(name)
    if use_llm and getattr(ctx.llm, "available", False):
        try:
            pages = "\n\n".join(f"PAGE {p.url}\n{(p.body or p.text)[:1800]}" for p in fact_pages(site)[:3])
            d = ctx.llm.json(
                "From this UK firm's own website text, pick ONE true, specific fact about the firm's business that a "
                "repairs contractor could mention in a first email: e.g. how many blocks/homes/properties it manages, "
                "the areas it covers, how long it has been trading, the types of property, a named development or a "
                "service it offers. Not a story, not a person, not a price. NEVER a regulatory or boilerplate line: "
                "client money protection, redress schemes, Property Ombudsman / PRS / TPO, Propertymark / ARLA / RICS "
                "membership, 'we are members of', accreditations, ICO / GDPR / privacy / cookies, registered office, "
                "company number, VAT, 'all rights reserved', complaints procedure, fees or tenant fees, insurance or "
                "professional indemnity, deposit schemes. Never a fact about a person (no names, directors, founders, "
                "'who brings X years'), never an address or postcode, and no self-praise ('No.1', 'leading', 'best', "
                "'award-winning', 'recognised as'): a concrete business fact. Never a property listing (bedrooms, "
                "semi/detached/terraced, prices, pcm, 'for sale', 'to let', 'delighted to present', 'viewing', "
                "'chain free', 'garden') and never marketing fluff ('built to provide', 'a more satisfying "
                "experience', 'second to none', 'passionate', 'dedicated to', 'proud to'). Best of all: what the firm "
                "manages or who it serves, and where (e.g. how many blocks, which boroughs). Use only the text given. Return {\"fact\": \"<a clause that completes 'I saw that "
                "...', third person, starting with the firm's name exactly as given below, max 20 words, no we/our/you>\", "
                "\"quote\": \"<the sentence from the text that proves it, copied character for character; at most "
                f"{QUOTE_MAX_WORDS} words: if the sentence is longer, copy only its first {QUOTE_MAX_WORDS} whole words "
                "exactly, no '...'>\", "
                "\"url\": \"<the PAGE url of the quote>\"}. If there is no such fact, return {\"fact\": \"\"}.",
                # INV3 15 Dec: was 200 - fact + a long quote + url didn't fit, the JSON was cut off and 1,460 paid
                # answers in 9 h failed as 'no JSON in answer'. Output is billed per token used, not per token allowed.
                f"Firm name to start with: {short}\n\n{pages}", max_tokens=FACT_MAX_TOKENS, purpose="checker:fact")
            ft = rules.ws(d.get("fact", "")).rstrip(".")
            quote = trim_quote(d.get("quote", ""))
            if ft and (rules.bad_fact(ft) or rules.bad_fact(quote) or rules.self_praise(ft)):
                ft = ""      # boilerplate / a person / an address / a listing / fluff / self-praise: never the opener
            url = _verify_quote(site, quote, d.get("url")) if ft else None
            if url and fact_ok(ft, short):
                return ft, quote, url
            why = "no fact offered" if not ft else ("quote not found on the site" if not url else "fact not in house style")
            ctx.db.log_event("fact_llm_skip", source=short, data={"why": why, "fact": ft[:160]})
        except Exception as e:
            # INV3 15 Dec: 1,460 of these in 9 h said only 'LLMError' - the reason (not configured / monthly AI cap /
            # 'anthropic 4xx') is in the message, which never holds the key
            ctx.db.log_event("fact_llm_error", source=short, data={"error": type(e).__name__, "msg": str(e)[:100]})
    # No-AI fallback: a 'we ...' sentence from their own site, turned round to name the firm; or one that already
    # names the firm. Stories, quotes and anything that doesn't read cleanly are skipped.
    for quote, url in rules.pick_facts(site.pages, places)[:12]:
        sent = rules.ws(quote).rstrip(" .")
        clause = sent if fact_ok(sent, short) else rules.third_person(quote, short)
        if clause and fact_ok(clause, short) and _verify_quote(site, quote, url):
            return clause, rules.ws(quote), url
    return None


# ---------------------------------------------------------------- contacts
def contact_sendable(ctx, c) -> bool:
    """base_sendable + the cold-email address rules (ENH2 16 Dec, outreach_mail/address_rules.py: no glued digits,
    no malformed domain, published on the firm's own site and seen there in 90 days, the firm's own domain, never a
    mailbox that bounced at a twin domain, no domain that answered 5.4.1). No network here."""
    if not base_sendable(ctx, c):
        return False
    try:
        from leadbot.outreach_mail.address_rules import static_hold
        return static_hold(ctx, c) is None
    except Exception:                                            # noqa: BLE001 - a rule error never sends: hold
        return False


def base_sendable(ctx, c) -> bool:
    """Per limits email.verification: good; catch_all only if published on own site; unverified only in dry run."""
    if c["dead"] or c["mx_ok"] != 1 or not c["source_url"]:
        return False
    if rules.email_problem(c["email"]):     # malformed / glued-on address (agent 12): never send, it would bounce
        return False
    if ctx.db.is_suppressed("email", c["email"]) or rules.suppressed_domain(ctx.db, c["email"].split("@")[1]):
        return False
    from . import blocks
    if not blocks.contact_ok(ctx, c):     # BLOCK1: a block company - its own website domain only, never free-mail
        return False
    v = c["verify_status"]
    ver = ctx.limits.get("email", "verification", default={}) or {}
    if v in (ver.get("send") or ("good",)):
        return True
    if v in (ver.get("send_if_published_on_own_site") or ()) and c["published_on_own_site"]:
        return True
    if v is None and ver.get("unverified_ok_if_published_and_mx") and not ctx.settings.millionverifier_key \
            and c["published_on_own_site"]:
        return True                     # free mode: published on their own site + MX checked above
    return v is None and ctx.dry_run


def _store(db, firm_id, email, url, kind, own, first_name=None, role=None) -> None:
    # B4 (R2 round 5, #335 Mylako): a first name is stored only when it is a real person's - never a role / department
    # / place word (Hunter or a page may give 'Valuations' / 'Sales' for valuations@ / sales@)
    first_name = rules.person_first_name(first_name, email) if first_name else None
    row = db.one("SELECT firm_id, published_on_own_site FROM contacts WHERE email=?", (email,))
    if row is None:
        db.insert("INSERT INTO contacts(firm_id, email, first_name, role, is_generic, source_url, source_kind, "
                  "published_on_own_site) VALUES (?,?,?,?,?,?,?,?)",
                  (firm_id, email, first_name, role, int(rules.is_generic(email)), url, kind, int(own)))
    elif own and row["firm_id"] == firm_id and not row["published_on_own_site"]:
        # an address we already had (e.g. Ray's prospects file) that the crawl now finds on the firm's own site
        db.execute("UPDATE contacts SET published_on_own_site=1, source_url=? WHERE email=?", (url, email))
    if own and (row is None or row["firm_id"] == firm_id):
        try:                       # ENH2: last time the crawl found it on their own site (cold email: within 90 days)
            db.execute("UPDATE contacts SET seen_at=datetime('now') WHERE email=?", (email,))
        except Exception:          # noqa: BLE001 - a DB without the column yet: created_at stands in
            pass


def _contacts(ctx, firm_id: int, site, domain: str, own_only: bool = False) -> list:
    """own_only (BLOCK1, self-managed block companies): generic company addresses on its own website domain only - a
    free-mail address or a named person's address there is a director's / resident's personal mailbox (an individual,
    PECR) and is not even stored."""
    db = ctx.db
    found = {e: u for e, u in site.emails.items() if rules.email_class(e, site.domains)}
    own = {e: u for e, u in found.items() if rules.email_class(e, site.domains) == "own"}
    if own_only:
        from . import blocks
        own = {e: u for e, u in own.items() if blocks.role_address(e, site.domains | {domain})}
    for e, u in (own if own_only else (own or found)).items():   # firm-domain addresses preferred; free-mail only if none
        if not db.is_suppressed("email", e) and not rules.suppressed_domain(db, e.split("@")[1]):
            _store(db, firm_id, e, u, "own_site", True, rules.first_name_for(e, site.text))
    if not found and not own_only:
        for h in apis.hunter_published(ctx, domain):
            if db.is_suppressed("email", h["email"]) or apis.mx_lookup(domain) is not True:
                continue
            if apis.mv_verify(ctx, h["email"]) == "good":
                _store(db, firm_id, h["email"], h["source_url"], "hunter", h["own"], h.get("first_name"), h.get("role"))
                db.execute("UPDATE contacts SET mx_ok=1, verify_status='good', verified_at=datetime('now') "
                           "WHERE email=? AND firm_id=?", (h["email"], firm_id))
    rows = db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 ORDER BY is_generic, id", (firm_id,))
    recheck = set(ctx.limits.get("email", "verification", "recheck_later", default=("unknown", "error")) or ())
    checks = 0
    for c in rows:
        mx = c["mx_ok"]
        if mx is None:
            r = apis.mx_lookup(c["email"].split("@")[1])
            mx = None if r is None else int(r)
            db.execute("UPDATE contacts SET mx_ok=? WHERE id=?", (mx, c["id"]))
        if mx == 1 and checks < 3 and (c["verify_status"] is None or c["verify_status"] in recheck):
            v = apis.mv_verify(ctx, c["email"])
            if v is not None:
                checks += 1
                db.execute("UPDATE contacts SET verify_status=?, verified_at=datetime('now') WHERE id=?", (v, c["id"]))
    return db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 ORDER BY is_generic, id", (firm_id,))


# ---------------------------------------------------------------- form
def _form_ev(ev: dict | None, how: str, url: str | None, notes: dict, r: dict | None = None) -> None:
    """FIND1 16 Dec: what the form step did, in the verified / rejected event (the firm row keeps no notes when no
    form was found, so 'why no form' was lost): static / browser / none, its reason, pages looked at, what they showed."""
    if ev is None:
        return
    src = r if isinstance(r, dict) else notes
    out: dict = {"how": how, "found": bool(url) and usable_form(notes)}
    for k in ("reason", "inspect_reason", "inspect_error"):
        v = src.get(k) or notes.get(k)
        if v:
            out[k] = str(v)[:90]
    if src.get("pages"):
        out["pages"] = [str(u)[:120] for u in list(src["pages"])[:4]]
    for k in ("seen", "hints", "unfinished", "transient", "blocked"):
        if src.get(k):
            out[k] = src[k][:4] if k == "seen" else src[k]
    ev["form"] = out


def _call_inspect(fn, ctx, firm_id: int, hints: list[str]):
    """inspect_form with the crawl's contact pages when it takes them (older stand-ins take (ctx, firm_id) only)."""
    import inspect as _py
    try:
        params = _py.signature(fn).parameters
        takes = "hints" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        takes = False
    return fn(ctx, firm_id, hints=hints) if takes else fn(ctx, firm_id)


def _form(ctx, firm_id: int, site, ev: dict | None = None) -> tuple[str | None, dict]:
    """The firm's contact form and what we know about it. Static crawl first (CAPTCHA kinds, form kind, JS-only
    embeds); then the browser's view (Agent 5), which wins when it saw a form, except that a CAPTCHA either of us
    found counts. A transient browser failure (site slow / down) keeps the crawled form: unknown, try again later.
    FIND1 16 Dec: no contact page found by the crawl -> the site's sitemap names one (read like a contact page); the
    browser is given the contact pages the crawl read, so it looks at them even when no link on the start page
    leads there. ev: the check's event record (ev['form'], see _form_ev)."""
    from .site import CONTACT_KINDS, has_usable_form, read_sitemap_contact
    sitemap: list[str] = []
    if site.pages and not has_usable_form(site):
        try:
            sitemap = read_sitemap_contact(ctx.fetcher, site)
        except Exception as e:                      # noqa: BLE001 - extra, never stops a check
            if ev is not None:
                ev["sitemap_error"] = type(e).__name__
        if sitemap and ev is not None:
            ev["sitemap_contact"] = sitemap[:2]
    hints = list(dict.fromkeys([p.url for p in site.pages if p.kind in CONTACT_KINDS] + sitemap))
    url, notes = site.form_url, {**site.form_flags, "inspected": False}
    if not url:
        notes = {}
    if url:
        ctx.db.execute("UPDATE firms SET form_url=? WHERE id=?", (url, firm_id))
    if url and notes.get("form_kind") == "general" and not notes.get("captcha") and not notes.get("unknown_js") \
            and not notes.get("no_solicitation"):
        # a plain enquiry form with no CAPTCHA anywhere on its page: no need to start a browser now (slow); the
        # forms lane looks at the live form again right before it sends
        notes = {**notes, "inspect_skipped": "static form without CAPTCHA"}
        _form_ev(ev, "static", url, notes)
        return url, notes
    try:
        from leadbot.forms import inspect_form     # Agent 5 (Playwright); optional
    except ImportError:
        _form_ev(ev, "static", url, notes)
        return url, notes
    if not url and not site.pages:
        _form_ev(ev, "none", None, notes)
        return None, notes
    try:
        with _BROWSERS:                             # at most 2 checker browsers at once (memory)
            r = _call_inspect(inspect_form, ctx, firm_id, hints)
    except Exception as e:
        notes["inspect_error"] = type(e).__name__
        _form_ev(ev, "browser failed", url, notes)
        return url, notes
    if not isinstance(r, dict):
        _form_ev(ev, "static", url, notes)
        return url, notes
    if r.get("transient"):
        notes.update(inspect_transient=True, inspect_reason=r.get("reason"))
        _form_ev(ev, "browser failed", url, notes, r)
        return url, notes
    if not r.get("has_form"):
        if url and r.get("blocked"):
            notes = {**notes, "inspected": True, "browser_blocked": True, "usable": False,
                     "inspect_reason": r.get("reason")}
            _form_ev(ev, "browser", url, notes, r)
            return url, notes
        # the browser (what will submit) found no form: none usable, whatever the crawl thought
        notes = {**notes, **{k: v for k, v in r.items() if k != "form_url"}, "has_form": False, "inspected": True,
                 "usable": False}
        _form_ev(ev, "browser", url, notes, r)
        return url, notes
    b_url = r.get("form_url") or url
    static_caps = site.page_captcha.get(b_url, []) if b_url else []
    caps = sorted(set(static_caps) | set(notes.get("captcha_kind", []) if b_url == url else [])
                  | ({"browser"} if r.get("captcha") else set()))
    kind = ("repair" if r.get("resident_repair_form") else "careers" if r.get("careers")
            else "booking" if r.get("booking_form")                   # BUG1: the bot never books anything
            else notes.get("form_kind") if b_url == url and notes.get("form_kind") not in (None, "unknown") else "general")
    merged = {**r, "inspected": True, "form_kind": kind, "captcha": bool(caps), "captcha_kind": caps,
              "unknown_js": False,
              "no_solicitation": bool(r.get("no_solicitation")) or bool(site.page_no_solicit.get(b_url))}
    merged["usable"] = bool(r.get("usable", True)) and not merged["captcha"] and not merged["no_solicitation"] \
        and kind == "general"
    _form_ev(ev, "browser", b_url, merged)
    if ev is not None and r.get("via_hint"):
        ev["form"]["via_hint"] = True
    return b_url, merged


def _queue_score(ctx, base: float, notes: dict) -> dict:
    """The checker's own score, and the forms-queue score = it x predicted form success (agent 10, prefilter)."""
    out = {"score": base}
    try:
        from leadbot.forms import prefilter
        have = {r["name"] for r in ctx.db.all("PRAGMA table_info(firms)")}
        if "check_score" not in have:
            return out
        score, pred, why = prefilter.score_for(ctx, base, notes)
        out.update(score=score, check_score=base, form_pred=pred, form_pred_why=why[:120])
    except Exception:               # noqa: BLE001 - never stops a check
        pass
    return out


def _finder_hint(ctx, firm_id: int, key: str) -> bool:
    """A homepage hint the finder logged when it found the firm (e.g. 'agent_platform')."""
    r = ctx.db.one("SELECT data FROM events WHERE type='found' AND firm_id=? ORDER BY id DESC LIMIT 1", (firm_id,))
    try:
        return bool(((json.loads(r["data"] or "{}") if r else {}).get("site_hints") or {}).get(key))
    except (ValueError, TypeError):
        return False


_BROWSERS = threading.BoundedSemaphore(2)


ASSIST_HOOK = 1      # agent 14: CAPTCHA-only firms become channel 'assist' while Ray has /assist on


def _by_hand_on(ctx) -> bool:
    """forms.by_hand_list (Ray 16 Dec 04:04 Tbilisi: off - no send-by-hand list; a mailto 'form' takes the normal
    no-form route instead)."""
    try:
        from leadbot.forms import by_hand
        return by_hand.enabled(ctx.limits)
    except Exception:                                   # noqa: BLE001
        return True


def _assist_wanted(ctx, notes: dict) -> bool:
    try:
        from leadbot.assist.core import assist_wanted
        return assist_wanted(ctx, notes)
    except Exception:
        return False


def usable_form(notes: dict) -> bool:
    """A form we may send to: a general enquiry form, no CAPTCHA, no 'no sales approaches' notice, nothing the browser
    couldn't fill. A JS-only embed nobody could inspect yet counts (the forms lane's browser decides at send time)."""
    if not notes or not notes.get("has_form", True):
        return False
    if notes.get("captcha") or notes.get("no_solicitation") or notes.get("no_solicitation_site") \
            or notes.get("resident_repair_form") or notes.get("careers") or notes.get("mailto"):
        return False
    if notes.get("inspected"):
        return bool(notes.get("usable", True))
    if notes.get("unknown_js"):
        return True
    return notes.get("form_kind", "general") == "general"


NO_SALES_KV = "no_sales:"            # no_sales:<firm id> = the page that said it (sticky: later looks never drop it)


def _whole_site_block(n: dict) -> bool:
    """REVIEW1 N2: a bot block that stands for the whole site (HTTP 403, a bot challenge, a block we can't read) -
    not robots.txt or a login (401) covering only the contact page: then there is just no form, email is fine."""
    if not (n.get("browser_blocked") or n.get("blocked")) or n.get("transient"):
        return False
    why = f"{n.get('inspect_reason') or ''} {n.get('reason') or ''}".lower()
    if "robots" in why or re.search(r"\b401\b|login|sign in|password", why):
        return False
    return True


def stop_note(notes: dict | None) -> str | None:
    """R3 round 4 (16 Dec): what the firm's own site says or does that means it is never contacted, by email or form:
    a 'no sales approaches' notice - on the form's page or, REVIEW1 S1, anywhere on its home / contact / about pages
    (no_solicitation_site) - or a site that blocks bots as a whole (Ray: 403 / challenge = stop; a busy 429 / 503
    that will pass is not this; REVIEW1 N2: robots.txt or a login on the contact page alone is not either).
    -> the reason, or None."""
    n = notes or {}
    if n.get("no_solicitation") or n.get("no_solicitation_site"):
        return "their website says no sales approaches: never contacted"
    if _whole_site_block(n):
        return "their website blocks bots: never contacted"
    return None


def firm_stop(db, firm) -> str | None:
    """stop_note of the firm's stored notes, or the sticky record of a notice seen at an earlier look (REVIEW1 N4)."""
    try:
        notes = json.loads(firm["form_notes"] or "{}")
    except (ValueError, TypeError):
        notes = {}
    why = stop_note(notes)
    if why:
        return why
    try:
        if db.kv_get(f"{NO_SALES_KV}{firm['id']}"):
            return "their website says no sales approaches: never contacted"
    except Exception:                                  # noqa: BLE001
        pass
    return None


def no_channel_reason(notes: dict) -> str:
    if not notes:
        return "no usable form without CAPTCHA, no email (no contact form found)"
    if notes.get("captcha"):
        return f"no usable form without CAPTCHA, no email (form has a CAPTCHA: {', '.join(notes.get('captcha_kind') or ['yes'])})"
    if notes.get("no_solicitation"):
        return "no usable form without CAPTCHA, no email (site says no sales approaches)"
    kind = notes.get("form_kind")
    if kind and kind not in ("general", "unknown"):
        return f"no usable form without CAPTCHA, no email (only a {kind} form)"
    return "no usable form without CAPTCHA, no email"
