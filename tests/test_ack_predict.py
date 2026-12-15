"""INV3 (Ray 15 Dec 01:48 Tbilisi: "before submitting, can you tell whether the site will send an automated
email?"): the pre-send prediction, stored before the click, and its effect on the honest tracking. It never changes
who gets a form."""
import json
from datetime import datetime, timezone

from leadbot.forms import ack_predict as A
from leadbot.forms import submit as S
from leadbot.forms import tracking as T
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


def test_detect_tool_form_first_then_page():
    assert A.detect_tool({"cls": "wpcf7-form init"}, {}) == "Contact Form 7"
    assert A.detect_tool({"cls": "elementor-form"}, {"scripts": ["https://x/wp-content/a.js"]}) == "Elementor"
    # a HubSpot iframe on a WordPress page is a HubSpot form
    assert A.detect_tool({"cls": ""}, {"iframes": ["https://share.hsforms.com/1abc"],
                                       "scripts": ["https://x/wp-content/a.js"]}) == "HubSpot"
    assert A.detect_tool({}, {"frame_url": "https://form.jotform.com/123"}) == "Jotform"
    assert A.detect_tool({}, {"scripts": ["https://cdn.homeflow.co.uk/app.js"]}) == "Homeflow"
    assert A.detect_tool({"action": "/wp-admin/admin-ajax.php"}, {}) == "WordPress (other plugin)"
    assert A.detect_tool({"cls": "contact"}, {"scripts": ["https://cdn.example.com/app.js"]}) is None


def test_copy_box():
    form = {"fields": [{"i": 3, "type": "checkbox", "label": "Send me a copy of this message"},
                       {"i": 4, "type": "checkbox", "label": "I agree to the privacy policy"}]}
    assert A.copy_box(form, [{"i": 4, "act": "tick"}]) == "present"
    assert A.copy_box(form, [{"i": 3, "act": "tick"}]) == "ticked"
    assert A.copy_box({"fields": [{"i": 1, "type": "text", "label": "Send me a copy"}]}, []) is None


def test_predict_order_and_learning():
    assert A.predict("Contact Form 7", copy="ticked") == ("yes", "we tick their 'send me a copy' box")
    v, why = A.predict("Contact Form 7", "You will receive a confirmation email shortly.")
    assert v == "yes" and why.startswith("the page says:")
    assert A.predict("Contact Form 7", hist="acked")[0] == "yes"
    assert A.predict("Fluent Forms", hist="silent") == ("unlikely", "no automatic reply to our last form")
    assert A.predict("Contact Form 7") == ("unlikely", "Contact Form 7 usually only emails the site owner")
    assert A.predict("HubSpot") == ("likely", "HubSpot sites often send an automatic reply")
    assert A.predict(None)[0] == "unknown"
    # measured rates replace the defaults once a tool has 10+ known outcomes
    learned = {"Elementor": [12, 7], "HubSpot": [20, 6], "Contact Form 7": [9, 9]}
    assert A.predict("Elementor", learned=learned) == ("likely", "7 of 12 Elementor sites auto-replied")
    assert A.predict("HubSpot", learned=learned) == ("unknown", "6 of 20 HubSpot sites auto-replied")
    assert A.predict("Contact Form 7", learned=learned)[0] == "unlikely"          # 9 sends: still the default


def test_learn_rates_and_tracking_uses_them(ctx):
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    for i in range(11):
        fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)",
                            (f"F{i}", f"f{i}.co.uk", "t", "contacted"))
        mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, "
                            "proof_level, proof_net, form_tool) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (fid, "form", "first", "x", "sent", "2026-12-15 10:00:00", "2026-12-15 10:00:00",
                             "server", "Elementor: success", "Elementor"))
        if i < 6:
            ctx.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, category, received_at) VALUES (?,?,?,?,?)",
                          (fid, mid, "sales", "autoack", "2026-12-15 10:05:00"))
    T.refresh(ctx, since="2026-12-15 00:00:00", now=now)
    ctx.now = lambda: now
    got = A.learn_rates(ctx, days=30)
    assert got == {"Elementor": [11, 6]}
    T.refresh(ctx, since="2026-12-15 00:00:00", now=now)           # old rows re-read with the measured rate
    r = ctx.db.one("SELECT ack_expect, ack_expect_why FROM messages WHERE ack_state='none' LIMIT 1")
    assert (r["ack_expect"], r["ack_expect_why"]) == ("likely", "6 of 11 Elementor sites auto-replied")


def test_before_click_never_raises_and_changes_nothing_else(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)", ("X", "x.co.uk", "t", "verified"))
    mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                        (fid, "form", "first", "x", "drafted"))
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))

    class Broken:
        @property
        def frames(self):
            raise RuntimeError("page gone")

    assert A.before_click(ctx, Broken(), {"frame": 0, "cls": "wpcf7-form"}, [], firm, mid) == ("unlikely",
        "Contact Form 7 usually only emails the site owner")
    row = ctx.db.one("SELECT status, form_tool, ack_predict FROM messages WHERE id=?", (mid,))
    assert (row["status"], row["form_tool"], row["ack_predict"]) == ("drafted", "Contact Form 7", "unlikely")
    assert A.before_click(ctx, Broken(), None, [], firm, mid) is None          # anything odd: no prediction, no error


def test_real_send_stores_the_prediction_before_the_click(fctx, site, browser):
    fctx.settings.dry_run = False
    fid = add_firm(fctx, site, "cf7promise.html")
    firm = fctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert S._process(fctx, None, browser, firm, lambda s: None) == "sent"      # same outcome as without it
    m = fctx.db.one("SELECT * FROM messages WHERE firm_id=? AND channel='form'", (fid,))
    assert m["form_tool"] == "Contact Form 7"
    assert m["ack_predict"] == "yes" and "confirmation email" in m["ack_predict_why"]   # the page promised one
    assert "/submit" in dict(Handler.posts)
    T.refresh(fctx, since="2026-01-01 00:00:00")
    m = fctx.db.one("SELECT ack_expect, provider FROM messages WHERE id=?", (m["id"],))
    assert (m["ack_expect"], m["provider"]) == ("yes", "Contact Form 7")
