"""Dashboard cards in leadbot/webapp/cards.py: warm leads, tenders & portals, what's stopping forms (read-only)."""
import json
import sqlite3
import sys
import types
from datetime import date, datetime

from leadbot.webapp import cards, data
from leadbot.webapp.data import UK
from tests.test_webapp import get, init_data, live  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 17, 15, 0, tzinfo=UK)          # Thursday


def firm(ctx, name, dom, status="contacted"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, is_corporate) VALUES (?,?,?,?,?,1)",
                         (name, dom, f"https://{dom}/", "test", status))


def reply(ctx, fid, cat, when, snippet="", subject="Re: Repairs"):
    return ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, snippet, category, received_at) "
                         "VALUES (?,?,?,?,?,?,?)", (fid, "sales@constfix.co.uk", f"jo@{fid}.co.uk", subject, snippet,
                                                    cat, when))


def ro(ctx):
    return data.connect_ro(ctx.settings.db_path)


def test_warm_leads_from_warm_module_read_only(ctx, monkeypatch):
    import leadbot.webapp as pkg                    # test the fallback path: hide agent 9's warm_card module
    monkeypatch.setitem(sys.modules, "leadbot.webapp.warm_card", None)
    monkeypatch.delattr(pkg, "warm_card", raising=False)
    a = firm(ctx, "Waiting Ltd", "waiting.co.uk")
    reply(ctx, a, "certs", "2026-12-14 09:00:00", "Please send your insurance certificate")
    b = firm(ctx, "Approved Ltd", "approved.co.uk", status="approved")
    reply(ctx, b, "approved", "2026-12-15 10:00:00", "We've added you to our approved contractor list")
    c = firm(ctx, "Portal Ltd", "portal.co.uk")
    reply(ctx, c, "interested", "2026-12-16 11:00:00", "Please register at https://acme.fixflo.com/supplier")
    d = firm(ctx, "Robot Ltd", "robot.co.uk")
    reply(ctx, d, "autoack", "2026-12-16 11:00:00", "Thanks for your message")      # not a warm lead
    before = ctx.db.scalar("SELECT COUNT(*) FROM kv")
    import leadbot.webapp as pkg
    monkeypatch.delattr(pkg, "warm_card", raising=False)
    w = cards.warm_leads(ro(ctx), {}, NOW, False)
    assert w["source"] == "warm" and w["total"] == 3
    st = {x["stage"]: x["n"] for x in w["stages"]}
    assert st["approved"] == 1 and st["onboarding"] == 1 and st["new"] + st["waiting_on_us"] == 1
    assert w["oldest_on_us"]["firm"] in ("Waiting Ltd", "Portal Ltd") and "working" in w["oldest_on_us"]["wait"]
    names = [x["firm"] for x in w["actions"]]
    assert "Approved Ltd" not in names and "Robot Ltd" not in names and {"Waiting Ltd", "Portal Ltd"} <= set(names)
    assert any("Fixflo" in x["next"] for x in w["actions"])
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv") == before                       # nothing written


def test_agent9_warm_card_is_used_and_normalised(ctx):
    a = firm(ctx, "Waiting Ltd", "waiting.co.uk")
    reply(ctx, a, "certs", "2026-12-14 09:00:00", "Please send your insurance certificate")
    b = firm(ctx, "Approved Ltd", "approved.co.uk", status="approved")
    reply(ctx, b, "approved", "2026-12-15 10:00:00", "We've added you to our approved contractor list")
    before = ctx.db.scalar("SELECT COUNT(*) FROM kv")
    w = cards.warm_leads(ro(ctx), {}, NOW, False)
    assert w["source"] == "warm_card" and w["total"] == 2
    st = {x["stage"]: x["n"] for x in w["stages"]}
    assert st["approved"] == 1 and sum(st.values()) == 2
    assert [x["firm"] for x in w["actions"]] == ["Waiting Ltd"] and w["actions"][0]["next"]
    assert w["oldest_on_us"]["firm"] == "Waiting Ltd" and "won_this_week" in w
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv") == before


def test_warm_card_module_wins_when_present(ctx, monkeypatch):
    mod = types.ModuleType("leadbot.webapp.warm_card")
    mod.card_data = lambda conn: {"total": 7, "stages": [], "actions": [], "oldest_on_us": None}
    monkeypatch.setitem(sys.modules, "leadbot.webapp.warm_card", mod)
    import leadbot.webapp as pkg
    monkeypatch.setattr(pkg, "warm_card", mod, raising=False)
    w = cards.warm_leads(ro(ctx), {}, NOW, False)
    assert w == {"total": 7, "stages": [], "actions": [], "oldest_on_us": None, "source": "warm_card"}


def test_tenders_and_portals(ctx):
    q = ctx.db.queue_for_ray
    q("tender", "Repairs framework (Hackney HA)", "Buyer: Hackney HA · Closes Mon 21 Dec 2026 (2 working days left).",
      "https://www.find-tender.service.gov.uk/x")
    q("tender", "Voids lot (Camden)", "Buyer: Camden · Closes Fri 18 Dec 2026 (1 working days left).", "https://x.gov.uk/v")
    q("tender", "Old one", "Closes Mon 14 Dec 2026 (0 working days left).", "https://x.gov.uk/o")
    q("tender", "Later one", "Closes Thu 14 Jan 2027 (18 working days left).", "javascript:alert(1)")
    q("tender", "No date", "Deadline not stated.", None)
    q("portal", "Register: Fixflo", "Who buys through it: agents. What you need: PAID. membership", "https://fixflo.com")
    q("portal", "Register: SSIP", "What you need: Free. our certificates", "https://ssip.org.uk")
    done = q("portal", "Register: Done one", "x", None)
    ctx.db.execute("UPDATE ray_queue SET status='done', created_at='2026-12-10 10:00:00' WHERE id=?", (done,))
    t = cards.tenders_portals(ro(ctx), {}, NOW, False)
    assert t["tenders_open"] == 4 and t["no_deadline"] == 1                           # the closed one is hidden
    assert [x["title"] for x in t["closing_this_week"]] == ["Voids lot (Camden)", "Repairs framework (Hackney HA)"]
    assert t["closing_this_week"][0]["days_left"] == 1 and t["closing_this_week"][0]["deadline"] == "Fri 18 Dec"
    later = next(x for x in t["tenders"] if x["title"] == "Later one")
    assert later["url"] == "" and later["days_left"] == 28                              # only http(s) links
    assert t["portals_open"] == 2 and {p["title"]: p["paid"] for p in t["portals"]} == {
        "Register: Fixflo": True, "Register: SSIP": False}
    assert t["done_30d"] == {"tenders": 0, "portals": 1}
    assert cards.tender_deadline("Closes Tue 5 January 2027 (x)") == date(2027, 1, 5)
    assert cards.tender_deadline("Deadline not stated") is None


def test_whats_stopping_forms(ctx):
    for ts, blocked in (("2026-12-17 10:00:00", {"captcha": 5, "property_address": 2, "weird_field": 1}),
                        ("2026-12-14 10:00:00", {"property_address": 9, "multi_step": 3, "captcha": 1}),
                        ("2026-12-01 10:00:00", {"password": 50})):
        ctx.db.execute("INSERT INTO events(type, source, data, ts) VALUES ('forms_run','forms',?,?)",
                       (json.dumps({"blocked_by": blocked, "attempted": 20, "forms_found": 15}), ts))
    ctx.db.execute("INSERT INTO events(type, data, ts) VALUES ('forms_run', 'not json', '2026-12-17 11:00:00')")
    b = cards.form_blockers(ro(ctx), {}, NOW, False)
    rows = {r["cat"]: r for r in b["rows"]}
    fixed = {r["cat"]: r for r in b["fixed"]}
    # what still blocks, apart from what is answered now (Ray 15 Dec: 'many of these shouldn't be blocking')
    assert [r["cat"] for r in b["rows"]] == ["captcha", "weird_field"]
    assert [r["cat"] for r in b["fixed"]] == ["property_address", "multi_step"]
    assert fixed["property_address"]["week"] == 11 and fixed["property_address"]["day"] == 2
    assert fixed["property_address"]["label"] == "Asks for a property address"
    assert fixed["property_address"]["hint"] == "answered with our office address"
    assert fixed["multi_step"]["hint"] == "filled page by page now"
    assert rows["captcha"]["hint"].startswith("goes to your CAPTCHA queue")
    assert rows["weird_field"]["label"] == "Required 'weird field' field" and "password" not in rows   # 16 days ago
    assert b["attempted_day"] == 20 and b["attempted_week"] == 40


def test_cards_fail_alone_and_reach_the_api(ctx, tmp_path):
    empty = tmp_path / "e.sqlite3"
    sqlite3.connect(empty).execute("CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT)").connection.commit()
    out = cards.all_cards(data.connect_ro(empty), {}, NOW, True)
    assert all("error" in out[k] for k in ("tenders", "blockers")) and set(out) == {"warm", "tenders", "blockers", "registrations",
                                                                                     "byhand"}


def test_api_includes_cards(live):
    base, _ = live
    assert get(base + "/api/dashboard")[0] == 403
    d = json.loads(get(base + "/api/dashboard", {"X-Telegram-Init-Data": init_data()})[2])
    assert {"warm", "tenders", "blockers"} <= set(d) and not any("error" in d[k] for k in ("tenders", "blockers"))


def test_portal_sheet_tap_to_expand(ctx):
    q = ctx.db.queue_for_ray
    q("portal", "Register: London Tenders Portal", "Who buys through it: 23 boroughs. What you need: Free. Copy-ready "
      "answers: send /sheet london_tenders. The bot never signs up for you; tap Done when registered.", "https://x.gov.uk")
    q("portal", "Register: No sheet", "What you need: Free. nothing", "https://y.org.uk")
    q("portal", "Register: Bad key", "Copy-ready answers: send /sheet ../../etc", "https://z.org.uk")
    ctx.db.kv_set("portal_sheet:london_tenders", "ConstFix Ltd · company no. 12550743\n" + "x" * 5000)
    t = cards.tenders_portals(ro(ctx), {}, NOW, False)
    p = {x["title"]: x for x in t["portals"]}
    lt = p["Register: London Tenders Portal"]
    assert lt["key"] == "london_tenders" and lt["sheet"].startswith("ConstFix Ltd") and len(lt["sheet"]) == cards.SHEET_MAX
    assert "/sheet" not in lt["note"] and "23 boroughs" in lt["note"]
    assert p["Register: No sheet"]["sheet"] == "" and p["Register: No sheet"]["key"] == ""
    assert p["Register: Bad key"]["sheet"] == ""                                   # no kv row for a junk key
    assert cards.portal_sheet(ro(ctx), None) == ("", "")
