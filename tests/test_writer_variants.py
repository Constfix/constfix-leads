"""Contact-form wording variants: honest, MEMORY facts only, under 90 words, balanced, stored, measured."""
import re
from collections import Counter

from leadbot.facts import MAY_NAME_CLIENTS, check_form_message, check_text
from leadbot.outreach_mail import writer as w
from leadbot.webapp import data as wdata

LONG_FACT = "Acme Estates " + " ".join(["manages"] + ["homes"] * 20)        # 23 words, the checker allows 24
PARTNERS = ("Hazard Free", "London Fire Risk", "Bakers Fire", "AWJ", "Gila", "Reactik")


def firm(ctx, name="Acme Estates Ltd", dom="acme-estates.co.uk", segment="core", angle=None, fact=None, ftype=None):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, angle, firm_type, fact_text, fact_quote, "
        "fact_url, channel, form_url, is_corporate) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
        (name, dom, f"https://{dom}/", "test", "verified", segment, angle, ftype,
         fact or f"{name.split()[0]} manages 40 blocks in Hackney", "We manage 40 blocks in Hackney.",
         f"https://{dom}/about", "form", f"https://{dom}/contact"))


def msg(ctx, mid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))


def test_every_variant_is_honest_and_short(ctx):
    names = set(MAY_NAME_CLIENTS[4:])                           # HML, Fexco, Encore: not in form messages
    angles = {"approved_contractor": "core", "two_way_referrals": "finders", "reinstatement": "event_driven",
              "white_label_install_support": "sellers"}
    for angle, seg in angles.items():
        for label in w.FORM_VARIANTS[angle]:
            for i, fact in enumerate((None, LONG_FACT)):
                fid = firm(ctx, f"Acme {label} {i} Ltd", f"{label}-{i}.co.uk", seg, angle,
                           fact=fact and fact.replace("Acme Estates", f"Acme {label} {i}"),
                           ftype="leak detection firm" if seg == "finders" else None)
                ctx.tunables.set(["forms", "variant_weights"], {v: (100.0 if v == label else 1.0)
                                                                for v in w.FORM_VARIANTS[angle]}, "test")
                m = msg(ctx, w.write_message(ctx, fid, "first", "form"))
                assert m["status"] == "drafted", (label, m["blocked_reason"])
                assert m["variant"] == label
                body = m["body"]
                assert check_form_message(body).ok and check_text(body, require_signature=False, max_words=90).ok
                assert w.words_before_signoff(body) <= 90, (label, w.words_before_signoff(body))
                assert body.startswith("Hello,\n\nI saw that Acme")
                assert not any(n in body for n in names | set(PARTNERS)), label
                assert "£" not in body or "£120 + VAT" in body
                if seg == "finders":
                    assert not re.search(r"leak", body, re.I), label          # never offer leak work to finders
    assert w.finder_fixes({"firm_type": "EICR testing firm", "name": "X"}).count("electrics") == 0
    assert "damp" not in w.finder_fixes({"firm_type": "damp and mould surveyor", "name": "X"})


def test_balanced_and_weighted_assignment(ctx):
    used = [msg(ctx, w.write_message(ctx, firm(ctx, f"Core {i} Ltd", f"core{i}.co.uk"), "first", "form"))["variant"]
            for i in range(6)]
    assert Counter(used) == Counter({"form-approved-1": 2, "form-approved-2": 2, "form-approved-3": 2})
    ctx.tunables.set(["forms", "variant_weights"], {"form-approved-3": 2.0}, "test")
    more = [msg(ctx, w.write_message(ctx, firm(ctx, f"More {i} Ltd", f"more{i}.co.uk"), "first", "form"))["variant"]
            for i in range(8)]
    c = Counter(used + more)
    assert c["form-approved-3"] > c["form-approved-1"] and c["form-approved-3"] > c["form-approved-2"]
    # emails keep the subject A/B labels; forms never take them
    e = msg(ctx, w.write_message(ctx, firm(ctx, "Mail Ltd", "mail.co.uk"), "first", "email"))
    assert e["variant"] in ("A", "B", None) and not (e["variant"] or "").startswith("form-")


def test_rotation_variants_change_per_firm_and_balance(ctx):
    seen = []
    fid = firm(ctx, "Rota Ltd", "rota.co.uk")
    for _ in range(4):
        m = msg(ctx, w.write_message(ctx, fid, "rotation", "form"))
        assert m["status"] == "drafted", m["blocked_reason"]
        assert m["variant"].startswith("rot-") and check_form_message(m["body"]).ok
        assert w.words_before_signoff(m["body"]) <= 90
        seen.append(m["variant"])
    assert all(a != b for a, b in zip(seen, seen[1:]))                         # never the same wording twice running
    nofact = firm(ctx, "Nofact Ltd", "nofact.co.uk")
    ctx.db.execute("UPDATE firms SET fact_text=NULL WHERE id=?", (nofact,))
    for _ in range(3):
        assert msg(ctx, w.write_message(ctx, nofact, "rotation", "form"))["variant"] != "rot-2"


def _send(ctx, fid, variant, t):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, variant, status, sent_at) "
                         "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", "x", variant, "sent", t))


def _reply(ctx, fid, cat, t):
    ctx.db.insert("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?,?,?,?)",
                  (fid, "sales@constfix.co.uk", cat, t))


def test_variant_stats_best_and_brain_hook(ctx):
    db = ctx.db
    a, b, c, d = (firm(ctx, f"F{i} Ltd", f"f{i}.co.uk") for i in range(4))
    _send(ctx, a, "form-approved-1", "2026-12-01 10:00:00")
    _send(ctx, a, "rot-1", "2026-12-15 10:00:00")
    _reply(ctx, a, "interested", "2026-12-16 09:00:00")       # counts for rot-1 (the latest before the reply)
    _send(ctx, b, "form-approved-2", "2026-12-01 10:00:00")
    _reply(ctx, b, "autoack", "2026-12-01 10:05:00")          # not a reply
    _reply(ctx, b, "newsletter", "2026-12-03 10:05:00")
    _send(ctx, c, "form-approved-2", "2026-12-02 10:00:00")
    _reply(ctx, c, "stop", "2026-12-02 12:00:00")
    _send(ctx, d, "form-approved-3", "2026-12-02 10:00:00")
    _reply(ctx, d, "approved", "2026-12-04 12:00:00")
    _reply(ctx, d, "job", "2026-12-05 12:00:00")              # same message: counted once
    st = w.variant_stats(db.all)
    assert st["rot-1"] == {"sent": 1, "replied": 1, "positive": 1, "stops": 0}
    assert st["form-approved-1"]["replied"] == 0
    assert st["form-approved-2"] == {"sent": 2, "replied": 1, "positive": 0, "stops": 1}
    assert st["form-approved-3"] == {"sent": 1, "replied": 1, "positive": 1, "stops": 0}
    assert w.best_variants(ctx)["approved_contractor"]["best"] is None          # too early
    assert w.apply_best_variants(ctx) == []
    for i in range(30):                                       # make every approved variant 'ready'
        for v in ("form-approved-1", "form-approved-2", "form-approved-3"):
            _send(ctx, firm(ctx, f"G{v}{i} Ltd", f"g{v}{i}.co.uk"), v, "2026-12-05 10:00:00")
    res = w.best_variants(ctx)
    assert res["approved_contractor"]["best"] == "form-approved-3"
    ch = w.apply_best_variants(ctx)
    assert len(ch) == 1 and "£120 + VAT call-out" in ch[0]
    assert ctx.tunables.get("forms", "variant_weights")["form-approved-3"] == 2.0
    assert w.apply_best_variants(ctx) == []                                      # no change the second time
    m = wdata.messages(wdata.connect_ro(ctx.settings.db_path), {}, None, False)
    g = {x["group"]: x for x in m["groups"]}["Approved contractor (block managers, agents)"]
    v3 = {r["variant"]: r for r in g["variants"]}["form-approved-3"]
    assert v3["favoured"] and not v3["too_early"] and v3["positive"] == 1
    rot = {x["group"]: x for x in m["groups"]}["2-week rotation"]
    assert {r["variant"]: r for r in rot["variants"]}["rot-1"]["too_early"] is True
