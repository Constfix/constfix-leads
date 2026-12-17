"""Reply-weighted source scoring (IMP1, 16 Dec; Ray: "keep making this better").

Every source the finder uses (Companies House lists, each member directory, each bulk-file SIC, RICS, Fixflo portals,
new websites, the ICO register...) gets a funnel, counted per FIRM:

    found -> checked -> form/email lead -> sent -> accepted by the site -> auto-reply -> person replied -> positive

and a gentle weight for the checker queue. Until now a source's priority came from a fixed guess, corrected only by
its share of no-CAPTCHA form leads (priority.measured_base). This adds what actually matters: do its firms answer?

The weight is shrunk towards 1.0 so a handful of replies can't swing it (Bayesian prior of PRIOR_SENDS accepted
sends at the overall rate), it is only used once there are MIN_HUMAN person replies overall, and it moves a firm's
check priority by at most +-0.12. A source that brings replies is checked first; nothing is ever dropped by it.

Read-only report: python -m leadbot.finder.source_score --report   (allowlisted for live diagnostics)
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import timedelta

from .keywords import GOOD_STATUSES, POSITIVE_REPLIES

HUMAN = ("interested", "job", "price", "certs", "call", "keep_on_file", "question", "other", "stop", "complaint",
         "approved", "declined")
# BLOCKB 16 Dec: only a POSITIVE person reply raises a source (live: directories x1.379 from Courtney Green's 'No
# thanks', SIC 68310 x1.356 from Payinless's, and an automated 'valuation booked' mail counted as a person). An
# opt-out counts against the source (OPTOUT_WEIGHT of a positive), a question / 'other' reply is neutral, and an
# automated mail stored under a person's category (no-reply sender, CRM / booking system, acknowledgement wording)
# is an auto-reply, never a person.
POSITIVE = tuple(POSITIVE_REPLIES) + ("approved",)
OPTOUT = ("stop", "complaint", "declined")       # ENH-C 17 Dec: a polite no counts against the source too
OPTOUT_WEIGHT = 0.5
PRIOR_SENDS = 40          # shrink each source's reply rate towards the overall rate, as if it had 40 more sends
MIN_HUMAN = 10            # POSITIVE replies overall before any source weight is used (P3 spec: MIN_POSITIVE 10)
MIN_POSITIVE = MIN_HUMAN
MIN_ACCEPTED = 15         # accepted sends in a group before it gets its own weight
MAX_TILT = 0.12           # most a weight can move a found firm's check priority
REFRESH_MIN = 60
WEIGHTS_V = 3             # BLOCKB: weights cached by the old rule (opt-outs as a plus) are not used; B6: priors


def group_keys(source: str | None, keyword: str | None = None) -> list[str]:
    """Most specific first: 'sic:<code>' (bulk file), 'dir:<name>' (member directory), then 'source:<key>'."""
    from .health import key_of
    src = source or ""
    keys = []
    if src == "ch_bulk" and (keyword or "").startswith("bulk:"):
        keys.append("sic:" + keyword[5:].split(" ")[0])
    if src.startswith("directory:"):
        keys.append("dir:" + src.split(":", 1)[1])
    keys.append("source:" + key_of(src))
    return keys


def _blank() -> dict:
    return {k: 0 for k in ("found", "checked", "leads", "sent", "accepted", "acks", "human", "positive", "optout",
                           "won")}


_BOOKED = re.compile(r"(?i)\b(?:valuation|viewing|appointment|booking|meeting|visit|call ?back)\b.{0,40}?\b(?:booked|"
                     r"confirmed|confirmation|scheduled|reserved|arranged)\b|\b(?:booking|appointment) (?:reference|"
                     r"ref|number)\b|\byour (?:valuation|viewing|appointment|booking) (?:is|has been|on)\b")


# A site's copy of the form we filled in (live 16 Dec 14:17: Yasmeen Residential's 'WPForms' notification and AJ
# Estate Agent's 'The message was sent successfully.' were stored as 'stop'): replies.form_marker (counting only).


def automated(r) -> bool:
    """A stored reply that a system sent, whatever category it got: a no-reply / notification sender, a property CRM
    or helpdesk domain, acknowledgement or booking-confirmation wording ('Valuation confirmed - Wednesday 16 December
    at 17:00'), 'this is an automated message', or a site's copy of our form (not a 'Re:' / 'Fw:' mail)."""
    from ..outreach_mail import replies as R
    keys = r.keys() if hasattr(r, "keys") else r
    get = (lambda k: (r[k] or "") if k in keys else "")
    frm, subj, snip = get("from_addr"), get("subject"), get("snippet")
    addr = R.parseaddr(frm)[1] or frm
    if R.NOREPLY_RE.match(addr or "") or R._dom_in(R._addr_dom(frm), R.CRM_DOMAINS):
        return True
    if R.approved_us(snip):                    # 'you have been added to our approved contractor list': a person's act
        return False
    if R.form_marker(subj, snip):               # form-system wording: automatic mail (counting only - never a stop)
        return True
    return bool(R.ACK_SUBJ.search(subj) or R.AUTO_BODY.search(snip) or _BOOKED.search(f"{subj}\n{snip}"))


def funnel(ctx, days: int = 30) -> dict[str, dict]:
    """{group key: counts} over firms found / messaged in the last `days` days (firms, not messages)."""
    db = ctx.db
    since = f"-{int(days)} days"
    good = ",".join("?" * len(GOOD_STATUSES))
    out: dict[str, dict] = {}

    def bump(src, kw, field, n=1):
        for k in group_keys(src, kw) + ["all"]:
            out.setdefault(k, _blank())[field] += n or 0

    for r in db.all(f"SELECT source, keyword, COUNT(*) AS n, SUM(status NOT IN ('found','checking')) AS checked, "
                    f"SUM(status IN ({good}) AND channel IN ('form','email')) AS leads FROM firms "
                    "WHERE created_at >= datetime('now', ?) GROUP BY source, keyword", (*GOOD_STATUSES, since)):
        bump(r["source"], r["keyword"], "found", r["n"])
        bump(r["source"], r["keyword"], "checked", r["checked"])
        bump(r["source"], r["keyword"], "leads", r["leads"])
    cols = {r[1] for r in db.all("PRAGMA table_info(messages)")}
    accepted_sql = ("m.track_state='accepted'" if "track_state" in cols else "0") + \
        (" OR m.proof_level IN ('server','email','page')" if "proof_level" in cols else "")
    sent = db.all(
        f"SELECT f.id AS firm_id, f.source, f.keyword, MAX(m.status='sent') AS sent, MAX(m.status='sent' AND "
        f"({accepted_sql})) AS accepted FROM messages m JOIN firms f ON f.id=m.firm_id "
        "WHERE m.channel IN ('form','email') AND m.kind NOT IN ('reply','apology') "
        "AND m.created_at >= datetime('now', ?) GROUP BY f.id", (since,))
    firms = {r["firm_id"]: r for r in sent}
    for r in sent:
        if r["sent"]:
            bump(r["source"], r["keyword"], "sent")
        if r["accepted"]:
            bump(r["source"], r["keyword"], "accepted")
    if firms:
        flags: dict[int, set] = {}
        for r in db.all("SELECT * FROM replies WHERE firm_id IS NOT NULL"):
            if r["firm_id"] not in firms:
                continue
            cat = r["category"]
            if cat == "autoack" or (cat in HUMAN and automated(r)):
                kinds = {"acks"}
            elif cat in HUMAN:
                kinds = {"human"} | ({"positive"} if cat in POSITIVE else set()) | ({"optout"} if cat in OPTOUT else set())
            else:
                continue                       # bounce / out of office / newsletter: no reply at all
            flags.setdefault(r["firm_id"], set()).update(kinds)
        # BLOCKB P3: the outcomes table (lead_outcomes: Ray's inbox answers, Fixflo jobs, the bot's replies) for the
        # same firms - positive = job / approved / positive, 'won' = job / approved; stops count as opt-outs
        try:
            ids = list(firms)
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                for o in db.all(f"SELECT f.id fid, o.kind FROM lead_outcomes o JOIN firms f ON f.domain=o.domain "
                                f"WHERE f.id IN ({','.join('?' * len(part))})", part):
                    k = flags.setdefault(o["fid"], set())
                    if o["kind"] in ("job", "approved", "positive"):
                        k |= {"human", "positive"} | ({"won"} if o["kind"] in ("job", "approved") else set())
                    elif o["kind"] in ("stop", "complaint"):
                        k |= {"human", "optout"}
                    elif o["kind"] == "neutral":
                        k.add("human")
        except Exception:                      # noqa: BLE001 - no lead_outcomes table yet
            pass
        for fid, kinds in flags.items():
            f = firms[fid]
            for field in kinds:
                bump(f["source"], f["keyword"], field)
    return out


def weights(f: dict[str, dict], priors: dict[str, float] | None = None,
            expected: dict[str, float] | None = None) -> dict[str, float]:
    """{group: multiplier around 1.0}. POSITIVE person replies per accepted send, less OPTOUT_WEIGHT per opt-out,
    shrunk to the overall positive rate. Questions / 'other' replies and auto-replies move nothing.
    B6 / R3 card C: below MIN_HUMAN positives, `priors` (finder.value.prior_weights: E_g / E_all from the kind
    priors, clamped 0.8-1.25) are the weights from day one; from MIN_HUMAN on, a group with `expected` (its
    E_g / 100) is shrunk towards that instead of the flat overall rate. Without them: as before."""
    tot = f.get("all") or _blank()
    den = "accepted" if tot["accepted"] else "sent"      # before proof levels existed only 'sent' is known
    if tot["positive"] < MIN_HUMAN or tot[den] <= 0:
        return {k: v for k, v in (priors or {}).items() if k != "all"}
    rate = tot["positive"] / tot[den]
    out = {}
    for k, c in f.items():
        if k == "all" or c[den] < MIN_ACCEPTED:
            continue
        net = c["positive"] - OPTOUT_WEIGHT * c.get("optout", 0)
        target = (expected or {}).get(k, rate)
        shrunk = (net + PRIOR_SENDS * target) / (c[den] + PRIOR_SENDS)
        out[k] = round(min(1.6, max(0.6, shrunk / rate)), 3)
    return out


def _weights_with_priors(ctx, f: dict[str, dict]) -> dict[str, float]:
    try:
        from .value import expected_by_group, prior_weights
        groups = [k for k in f if k != "all"]
        return weights(f, priors=prior_weights(ctx, groups), expected=expected_by_group(ctx, groups))
    except Exception:                                    # noqa: BLE001 - the plain rule if the priors fail
        return weights(f)


def cached_weights(ctx) -> dict[str, float]:
    raw = ctx.db.kv_get("source_reply_weights")
    if raw:
        d = json.loads(raw)
        if d.get("v") == WEIGHTS_V and d.get("at", "") > (ctx.now() - timedelta(minutes=REFRESH_MIN)).isoformat():
            return d["w"]
    try:
        w = _weights_with_priors(ctx, funnel(ctx))
    except Exception:
        w = {}
    ctx.db.kv_set("source_reply_weights", json.dumps({"at": ctx.now().isoformat(), "w": w, "v": WEIGHTS_V}))
    return w


def tilt(ctx, source: str | None, keyword: str | None = None) -> float:
    """How much to add to a found firm's check priority (-MAX_TILT .. +MAX_TILT); 0 until there's enough data."""
    w = cached_weights(ctx)
    for k in group_keys(source, keyword):
        if k in w:
            return round(max(-MAX_TILT, min(MAX_TILT, (w[k] - 1.0) * 0.2)), 3)
    return 0.0


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def report_lines(ctx, days: int = 30, top: int = 25) -> list[str]:
    f = funnel(ctx, days)
    w = _weights_with_priors(ctx, f)
    tot = f.get("all") or _blank()
    lines = [f"Sources, last {days} days (firms): found -> checked -> leads -> sent -> accepted -> auto-reply -> "
             f"person replied -> positive (opted out) | weight",
             f"ALL: {tot['found']} -> {tot['checked']} -> {tot['leads']} -> {tot['sent']} -> {tot['accepted']} -> "
             f"{tot['acks']} -> {tot['human']} -> {tot['positive']} ({tot['optout']})"
             + ("" if tot["positive"] >= MIN_HUMAN else
                f"  (weights from priors ({tot['positive']} positives so far; measured from {MIN_HUMAN}))")]
    keys = sorted((k for k in f if k != "all"), key=lambda k: (-f[k]["sent"], -f[k]["found"], k))[:top]
    for k in keys:
        c = f[k]
        lines.append(f"{k}: {c['found']} -> {c['checked']} -> {c['leads']} -> {c['sent']} -> {c['accepted']} "
                     f"({_pct(c['accepted'], c['sent'])}) -> {c['acks']} -> {c['human']} "
                     f"({_pct(c['human'], c['accepted'])}) -> {c['positive']} ({c['optout']}) | "
                     + (f"x{w[k]}" if k in w else "-"))
    return lines


def report_line(ctx, days: int = 30) -> str | None:
    """One line for the daily report: the sources whose firms reply most (only once there are person replies)."""
    f = funnel(ctx, days)
    best = sorted(((c["human"], c["accepted"] or c["sent"], k) for k, c in f.items()   # each directory by name, not
                   if k.startswith(("source:", "dir:")) and k != "source:directories"      # the 'directories' total
                   and c["human"] > 0), key=lambda t: (t[0] / max(t[1], 1), t[0]), reverse=True)[:3]
    if not best:
        return None
    return "🧭 Replies by source: " + ", ".join(f"{k.split(':', 1)[1]} {h} of {a}" for h, a, k in best)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Reply-weighted source funnel (read-only)")
    ap.add_argument("--report", action="store_true", help="print the funnel per source (default)")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args(argv)
    from ..context import build_context
    for line in report_lines(build_context(), max(1, min(a.days, 120))):
        print(line)


if __name__ == "__main__":
    main()
