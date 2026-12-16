"""Ray (15 Dec 23:50): 'many of these shouldn't be blocking, fix them'. Multi-page forms, required consent boxes
(his 23:53 'yes click them i agree'), one-page sites whose boxes were wrongly taken for spam traps, and the live
failures of 15 Dec: their mail broken, their firewall, an expired page, a server error, a slow server, a hidden
CAPTCHA. Fixed on OUR side only: nothing on theirs is ever evaded."""
import json
from datetime import timedelta

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.forms.inspect import consents_on, tick_allow, tick_kind
from tests.test_forms import Handler, Override, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser, n=5):
    return submit_due_forms(ctx, n, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


def _event(ctx, typ, fid):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC", (typ, fid))
    return json.loads(r["data"]) if r else None


def _posted():
    return dict(Handler.posts).get("/submit")


# ---------------------------------------------------------------- multi-page forms
def test_two_page_form_with_a_check_on_page_one(live, site, browser):
    fid = add_firm(live, site, "multistep2.html")
    assert _run(live, browser)["sent"] == 1
    p = _posted()
    assert p["full-name"] == "Ray Tsatiashvili" and p["email"] == "sales@constfix.co.uk"
    assert p["who"] == "other"          # CONV1 (review S3): never 'Landlord' - not who we are (was: property side)
    assert p["ref"] == "New enquiry" and "rather not hear from us" in p["message"]
    assert p["confirm"] == "yes" and "news" not in p                # required consent ticked, marketing never
    got = {a["label"]: a["as"] for a in _event(live, "form_sent", fid)["auto_answered"]}
    assert got["I confirm my details are correct *"] == "ticked (required consent)"
    assert got["Reference number *"] == "'New enquiry'"


def test_three_page_form_with_a_send_type_next_and_a_choice_group(live, site, browser):
    add_firm(live, site, "multistep3.html")
    assert _run(live, browser)["sent"] == 1
    p = _posted()
    assert (p["first"], p["last"], p["email"]) == ("Ray", "Tsatiashvili", "sales@constfix.co.uk")
    # Ray 16 Dec 01:42 ('select random'): an 'interested in' question takes Lettings first (his order), never Sales
    assert p["svc[]"] == "lettings" and p["message"].startswith("Hello")


def test_a_captcha_on_a_later_page_goes_to_rays_queue(live, site, browser):
    fid = add_firm(live, site, "multistep_captcha.html")
    assert _run(live, browser)["skipped_captcha"] == 1 and not Handler.posts
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "assist"
    assert _event(live, "form_skipped", fid)["where"] == "step 2"


def test_an_account_page_after_continue_is_never_sent_or_ticked(live, site, browser):
    fid = add_firm(live, site, "multistep_signup.html")
    assert _run(live, browser)["skipped"] == 1 and not Handler.posts
    reason = _event(live, "form_skipped", fid)["reason"]
    assert reason.startswith("step 2:") and "password" in reason.lower()


# ---------------------------------------------------------------- required consent boxes (Ray 15 Dec 23:53)
def test_required_terms_and_confirm_boxes_are_ticked_marketing_never(live, site, browser):
    assert live.settings.allow_privacy_tickbox is None and consents_on(live) and tick_allow(live) is True
    fid = add_firm(live, site, "consent.html")
    assert _run(live, browser)["sent"] == 1
    p = _posted()
    assert p["terms"] == "yes" and p["confirm"] == "yes" and "mkt" not in p   # the terms box sits off-screen
    labels = [a["label"] for a in _event(live, "form_sent", fid)["auto_answered"]]
    assert "I accept the terms and conditions *" in labels and "I confirm the information above is accurate *" in labels


def test_a_required_tick_on_an_account_page_is_left_alone(live, site, browser):
    fid = add_firm(live, site, "signup_tick.html")
    assert _run(live, browser)["skipped"] == 1 and not Handler.posts
    notes = json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert notes["signup_form"] and notes["blockers"] == ["signup_tickbox"]


def test_consent_switch_and_rays_no_are_respected(live, site, browser):
    live.settings.allow_privacy_tickbox = False                      # Ray said no: nothing is ticked
    assert not consents_on(live) and tick_allow(live) is False
    live.settings.allow_privacy_tickbox = None
    base = live.limits
    live.limits = Override(base, {("forms", "tick_required_consents"): False})
    assert not consents_on(live) and tick_allow(live) is None
    live.limits = base


@pytest.mark.parametrize("text,kind", [("I confirm my details are correct", "consent"),
                                       ("I understand how my data will be used", "consent"),
                                       ("I'm happy for you to contact me", "consent"),
                                       ("I declare the information is true and authorise a credit check", "declaration"),
                                       ("I agree to the terms and to receive marketing emails", "marketing"),
                                       ("I am over 18", "other")])
def test_tick_kinds(text, kind):
    assert tick_kind(text) == kind


# ---------------------------------------------------------------- one-page sites ('never reached a message box')
def test_one_page_site_boxes_are_not_taken_for_spam_traps(live, site, browser):
    add_firm(live, site, "onepage.html")
    assert _run(live, browser)["sent"] == 1
    p = _posted()
    assert p["full_name"] == "Ray Tsatiashvili" and p["email"] == "sales@constfix.co.uk"   # shown on scroll
    assert p["message"].startswith("Hello") and not p.get("trap")                         # the real trap stays empty


# ---------------------------------------------------------------- their side (live 15 Dec) - routed, never evaded
def test_their_broken_mail_goes_on_rays_send_by_hand_list_never_to_email(live, site, browser, monkeypatch):
    import leadbot.checker.apis as apis
    from leadbot.forms import by_hand
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    fid = add_firm(live, site, "proof.html?p=mailbroken", key="mailbroken")
    assert _run(live, browser)["failed"] == 1
    m = _msg(live, fid)
    assert m["status"] == "failed" and m["sent_at"] is None
    assert m["blocked_reason"] == ("their website's email is broken, so the message never reached them – put on your "
                                   "'send by hand' list (their address: hello@mailbroken.test)")
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"         # never moved to email
    assert live.db.scalar("SELECT source_kind FROM contacts WHERE email='hello@mailbroken.test'") == "form_error"
    item = by_hand.todays(live.db.conn, live.limits, live.now())["items"][0]
    assert item["firm"] == "Mailbroken Ltd" and item["emails"] == ["hello@mailbroken.test"]
    assert item["message"].startswith("Hello") and "email is broken" in item["why"] and "mailbroken" in item["url"]


def test_a_firewall_block_is_never_retried_and_goes_to_rays_queue(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=waf", key="waf")
    assert _run(live, browser)["failed"] == 1
    reason = _msg(live, fid)["blocked_reason"]
    assert "firewall" in reason and "HTTP 403" in reason and "never try to get round it" in reason
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"
    assert live.db.one("SELECT * FROM ray_queue WHERE kind='form_by_hand' AND firm_id=?", (fid,))
    assert live.db.kv_get(f"form_retry:{fid}") == "0" and not live.db.kv_get(f"form_retry_at:{fid}")


def test_an_expired_nonce_gets_one_retry_on_a_fresh_page(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=nonce", key="nonce")
    assert _run(live, browser)["failed"] == 1
    assert "gone stale (HTTP 403: rest_cookie_invalid_nonce)" in _msg(live, fid)["blocked_reason"]
    assert live.db.kv_get(f"form_fresh:{fid}") == "1" and live.db.kv_get(f"form_retry_at:{fid}")
    assert fid not in [r["id"] for r in S.pick_firms(live, 10)]               # not before its time
    later = live.now() + timedelta(minutes=20)
    live.now = lambda: later
    Handler.posts.clear()
    assert _run(live, browser)["failed"] == 1                                  # the fresh page fails too
    reason = _msg(live, fid)["blocked_reason"]
    assert reason.startswith("their form refused it again on a freshly loaded page")
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"


def test_a_server_error_means_unknown_and_one_retry_six_hours_later(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=broken", key="broken500")
    assert _run(live, browser)["failed"] == 1
    m = _msg(live, fid)
    assert m["blocked_reason"].startswith("their site had an error (HTTP 500), so we can't tell whether it arrived")
    assert m["sent_at"] is None                                               # not counted against today's cap
    from leadbot.proof_words import caption
    tone, words = caption("failed", None, None, m["blocked_reason"])
    assert tone == "warn" and words.startswith("Not sure it arrived")
    later = live.now() + timedelta(hours=7)
    live.now = lambda: later
    assert _run(live, browser)["failed"] == 1                                  # tried again, errors again
    assert "their form looks broken" in _msg(live, fid)["blocked_reason"]
    assert "send by hand" in _msg(live, fid)["blocked_reason"]
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"         # Ray's by-hand list,
    assert live.db.one("SELECT * FROM ray_queue WHERE kind='form_by_hand' AND firm_id=?", (fid,))   # never email
    assert not live.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND channel='email'", (fid,))


def test_confirm_youre_human_is_a_hidden_captcha_for_rays_queue(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=human", key="human")
    assert _run(live, browser)["failed"] == 1
    assert _msg(live, fid)["blocked_reason"].startswith("CAPTCHA refused")
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "assist"


def test_a_slow_server_is_waited_for_while_send_is_grey(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=slow", key="slow")
    assert _run(live, browser)["sent"] == 1                                    # answered after 7 s: sent
    assert _msg(live, fid)["proof_level"] in ("server", "page")


def test_a_send_button_that_greys_and_sends_nothing_is_reported_truthfully(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=stuck", key="stuck")
    assert _run(live, browser)["failed"] == 1
    assert _msg(live, fid)["blocked_reason"].startswith("their page never sent it: the Send button went grey")


# ---------------------------------------------------------------- Ray's 'send by hand' list (16 Dec 00:13)
def _hand_firm(ctx, name, score):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
                        "VALUES (?,?,?,?,?,?,?,?,1)", (name, f"{name.lower()}.test", f"https://{name.lower()}.test",
                                                      "test", "verified", "ray", score, f"https://{name.lower()}.test/c"))
    mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                        (fid, "form", "first", f"Hello {name}", "failed"))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)), mid


def test_send_by_hand_list_best_first_capped_and_marked_by_ray(fctx):
    from leadbot.forms import by_hand
    ids = {}
    for name, score in (("Low", 0.1), ("High", 0.9), ("Mid", 0.5)):
        f, mid = _hand_firm(fctx, name, score)
        ids[name] = by_hand.add(fctx, f, "their firewall turned the form away (HTTP 403)", f["form_url"], mid)
    assert by_hand.add(fctx, fctx.db.one("SELECT * FROM firms WHERE name='High'"), "again", None, None) == ids["High"]
    fctx.limits = Override(fctx.limits, {("forms", "by_hand_per_day"): 2})
    t = by_hand.todays(fctx.db.conn, fctx.limits, fctx.now())
    assert [i["firm"] for i in t["items"]] == ["High", "Mid"] and t["waiting"] == 3 and t["cap"] == 2
    assert t["items"][0]["message"] == "Hello High" and t["items"][0]["why"] == "again"
    assert by_hand.mark(fctx, ids["High"], sent=True) == {"ok": True, "status": "done"}
    m = fctx.db.one("SELECT * FROM messages WHERE firm_id=(SELECT id FROM firms WHERE name='High') AND status='sent'")
    assert m["variant"] == "by_hand" and m["body"] == "Hello High" and m["sent_at"]
    assert fctx.db.scalar("SELECT status FROM firms WHERE name='High'") == "contacted"
    assert S.done_today(fctx) == 0                                  # Ray's own sends never use the bot's cap
    t = by_hand.todays(fctx.db.conn, fctx.limits, fctx.now())
    assert [i["firm"] for i in t["items"]] == ["Mid"] and t["done_today"] == 1          # 2 a day: 1 left today
    assert by_hand.mark(fctx, ids["Mid"], sent=False)["status"] == "dismissed"
    assert by_hand.todays(fctx.db.conn, fctx.limits, fctx.now())["items"] == []
    assert by_hand.mark(fctx, ids["Mid"], sent=True) == {"ok": True, "already": "dismissed"}
    assert not fctx.db.scalar("SELECT COUNT(*) FROM messages WHERE variant='by_hand' AND firm_id="
                              "(SELECT id FROM firms WHERE name='Mid')")                  # skipped: nothing recorded


def test_send_by_hand_in_telegram_and_the_dashboard(fctx, monkeypatch):
    from leadbot.assist import telegram as AT
    from leadbot.forms import by_hand
    from leadbot.webapp import cards
    f, mid = _hand_firm(fctx, "Acme", 0.7)
    qid = by_hand.add(fctx, f, "their website's email is broken", f["form_url"], mid, ["hi@acme.test"])
    said = []
    monkey = type("N", (), {"send": lambda self, t: said.append(t)})()
    monkeypatch.setattr(AT, "_say", lambda n, text, markup=None: said.append((text, markup)))
    reply = AT.hand_list(fctx, notifier=monkey)
    assert reply.startswith("📮 1 form to send by hand")
    text, markup = said[0]
    assert "Acme" in text and "https://acme.test/c" in text and "Hello Acme" in text and "hi@acme.test" in text
    assert markup["inline_keyboard"][0][0]["callback_data"] == f"assist_hand:{qid}"
    assert AT.handle_callback(fctx, monkey, f"assist_hand:{qid}") and said[-1] == "📮 Marked as sent. Thanks!"
    card = cards.send_by_hand(fctx.db.conn, fctx.limits, fctx.now(), False)
    assert card["items"] == [] and card["done_today"] == 1


# ---------------------------------------------------------------- requeue what is fixed now (once)
def test_requeue_fixed_dry_run_then_apply_once(fctx):
    from leadbot.forms import by_hand, requeue_fixed as R

    def firm(name, channel="none", status="verified"):
        return fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, "
                              "is_corporate) VALUES (?,?,?,?,?,?,?,?,1)", (name, f"{name}.test", f"https://{name}.test",
                                                                           "test", status, channel, 0.5,
                                                                           f"https://{name}.test/contact"))

    def msg(fid, status, reason):
        fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason) VALUES (?,?,?,?,?,?)",
                       (fid, "form", "first", "Hello", status, reason))

    ms = firm("multistep")
    msg(ms, "blocked", "multi-step form: never reached a message box")
    pa = firm("propaddr")
    fctx.db.log_event("form_field_blockers", pa, "forms", {"fields": ["property_address", "postcode"]})
    up = firm("upload")
    fctx.db.log_event("form_field_blockers", up, "forms", {"fields": ["file_upload", "postcode"]})    # still blocks
    ref = firm("refresh", channel="form")
    msg(ref, "failed", "error or validation message: 'Please refresh the page and try again. SUBMIT'")
    smtp = firm("smtp", channel="form")
    msg(smtp, "failed", "error shown: generic:Message could not be sent. Error: SMTP Error: Could not authenticate.")
    cap = firm("captchaone")
    msg(cap, "blocked", "captcha form (we only use forms without a CAPTCHA)")
    s500 = firm("fivehundred", channel="form")
    msg(s500, "failed", "the site's server refused it (HTTP 500)")
    fctx.db.kv_set(f"form_try:{ref}", fctx.now().date().isoformat())

    rows = R.plan(fctx)
    got = {r["name"]: r["action"] for r in rows}
    assert got == {"multistep": "retry", "propaddr": "retry", "refresh": "fresh", "smtp": "hand", "fivehundred": "server"}
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (ms,)) == "none"     # dry run: nothing changed

    assert R.apply(fctx, rows) == {"retry": 2, "fresh": 1, "server": 1, "hand": 1}
    ch = {r["name"]: r["channel"] for r in fctx.db.all("SELECT name, channel FROM firms")}
    assert ch["multistep"] == "form" and ch["propaddr"] == "form" and ch["upload"] == "none" and ch["smtp"] == "ray"
    assert fctx.db.kv_get(f"form_fresh:{ref}") == "1" and fctx.db.kv_get(f"form_try:{ref}") is None
    assert fctx.db.kv_get(f"form_5xx:{s500}") == "1"
    assert [i["firm"] for i in by_hand.todays(fctx.db.conn, fctx.limits, fctx.now())["items"]] == ["smtp"]
    assert R.plan(fctx) == []                                          # once per firm
    fctx.settings.dry_run = False
    assert R.auto_once(fctx) == {"retry": 0, "fresh": 0, "server": 0, "hand": 0}
    assert R.auto_once(fctx) is None                                   # never twice


# ---------------------------------------------------------------- more live cases (15 Dec 21:00 diagnostics)
def test_error_try_again_gets_one_fresh_try_then_rays_list(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=tryagain", key="tryagain")           # apexairspace.co.uk
    assert _run(live, browser)["failed"] == 1
    assert _msg(live, fid)["blocked_reason"] == ("their form said 'ERROR - TRY AGAIN' – one more try on a freshly "
                                                 "loaded page in 15 minutes")
    later = live.now() + timedelta(minutes=20)
    live.now = lambda: later
    assert _run(live, browser)["failed"] == 1
    assert "put on your 'send by hand' list" in _msg(live, fid)["blocked_reason"]
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"


def test_a_choice_their_script_insists_on_is_answered(live, site, browser):
    fid = add_firm(live, site, "gfgroup.html")                                     # berkleys.co.uk (Gravity)
    assert _run(live, browser)["sent"] == 1
    assert _posted()["pref"] == "email"            # answered before Send now (INV1: every choice off its placeholder),
    ev = _event(live, "form_sent", fid)                # or after their error as before
    assert {"label": "Preferred method of contact", "as": "closest option"} in ev["auto_answered"] or \
        not any("Preferred method" in f for f in ev["fixes"])


def test_an_email_box_that_shows_up_late_gets_our_email(live, site, browser):
    add_firm(live, site, "lateemail.html")                                         # agrichards / ajfire
    assert _run(live, browser)["sent"] == 1
    p = _posted()
    assert p["email"] == "sales@constfix.co.uk" and p["fullname"] == "Ray Tsatiashvili"


def test_a_message_box_their_script_redraws_still_gets_our_message(live, site, browser):
    add_firm(live, site, "redraw.html")                                            # platform.life / aohomelettings
    assert _run(live, browser)["sent"] == 1
    assert _posted()["message"].startswith("Hello") and "rather not hear from us" in _posted()["message"]
