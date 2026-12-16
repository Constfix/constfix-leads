"""IMP1 (16 Dec): reply-weighted source scoring - funnel per source, shrunk weights, check-priority tilt, report."""
import pytest

from deploy.updater import core
from leadbot.finder import priority, source_score as ss


def firm(ctx, name, source, keyword=None, status="contacted", channel="form"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, keyword, status, channel) VALUES "
                         "(?, ?, ?, ?, ?, ?, ?)", (name, name.lower().replace(" ", "") + ".co.uk",
                                                   "https://x.co.uk/", source, keyword, status, channel))


def send(ctx, fid, accepted=True, status="sent"):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, proof_level, sent_at) VALUES "
                         "(?, 'form', 'first', 'hi', ?, ?, datetime('now'))",
                         (fid, status, "server" if accepted else "unconfirmed"))


def reply(ctx, fid, cat, from_addr=None, subject=None, snippet=None):
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, from_addr, subject, snippet, received_at) VALUES "
                   "(?, 'sales', ?, ?, ?, ?, datetime('now'))", (fid, cat, from_addr, subject, snippet))


GOOD = ("interested", "job", "price", "call", "keep_on_file", "certs")


def build(ctx, per_source):
    """per_source: {source: (n_firms, n_accepted, n_positive, n_acks, keyword)} - BLOCKB: only positive person
    replies move a weight, so the person replies built here are positive ones."""
    for src, (n, acc, hum, acks, kw) in per_source.items():
        for i in range(n):
            fid = firm(ctx, f"{src.replace(':', ' ')} Firm {i}", src, kw)
            send(ctx, fid, accepted=i < acc)
            if i < hum:
                reply(ctx, fid, GOOD[i % len(GOOD)])
            elif i < hum + acks:
                reply(ctx, fid, "autoack")


def test_funnel_counts_firms_per_group(ctx):
    build(ctx, {"ch_bulk": (10, 8, 1, 2, "bulk:68320 property management"), "directory:tpi": (5, 5, 2, 0, None)})
    fid = firm(ctx, "Not Yet Ltd", "ch_bulk", "bulk:68320 property management", status="found")
    f = ss.funnel(ctx)
    assert f["sic:68320"]["sent"] == 10 and f["sic:68320"]["accepted"] == 8 and f["sic:68320"]["human"] == 1
    assert f["sic:68320"]["acks"] == 2 and f["sic:68320"]["positive"] == 1 and f["sic:68320"]["found"] == 11
    assert f["dir:tpi"]["human"] == 2 and f["source:directories"]["sent"] == 5
    assert f["all"]["sent"] == 15 and f["all"]["human"] == 3
    assert fid


def test_no_weights_until_enough_person_replies(ctx):
    build(ctx, {"ch_bulk": (30, 30, 2, 0, None), "osm": (30, 30, 1, 0, None)})
    assert ss.weights(ss.funnel(ctx)) == {}
    assert ss.tilt(ctx, "ch_bulk") == 0.0


def test_weights_favour_sources_whose_firms_reply_and_stay_bounded(ctx):
    build(ctx, {"directory:tpi": (40, 40, 8, 0, None), "ch_bulk": (60, 60, 1, 5, None),
                "osm": (10, 10, 3, 0, None)})
    w = ss.weights(ss.funnel(ctx))
    assert w["dir:tpi"] > 1.0 > w["source:ch_bulk"]
    assert "source:osm" not in w                      # too few accepted sends for its own weight
    assert all(0.6 <= v <= 1.6 for v in w.values())
    # an auto-reply is not a person replying
    assert ss.funnel(ctx)["source:ch_bulk"]["human"] == 1


def test_found_priority_tilts_but_only_a_little(ctx):
    build(ctx, {"directory:tpi": (40, 40, 10, 0, None), "ch_bulk": (60, 60, 0, 0, None)})
    ctx.db.execute("DELETE FROM kv WHERE key='source_reply_weights'")
    good = ss.tilt(ctx, "directory:tpi")
    bad = ss.tilt(ctx, "ch_bulk")
    assert 0 < good <= ss.MAX_TILT and -ss.MAX_TILT <= bad < 0
    p_good = priority.found_priority(ctx, "directory:tpi", "core")
    p_bad = priority.found_priority(ctx, "ch_bulk", "core")
    assert p_good > p_bad


def test_weights_are_cached_for_an_hour(ctx, monkeypatch):
    build(ctx, {"directory:tpi": (40, 40, 10, 0, None), "ch_bulk": (60, 60, 0, 0, None)})
    first = ss.cached_weights(ctx)
    monkeypatch.setattr(ss, "funnel", lambda c, days=30: pytest.fail("recomputed inside the hour"))
    assert ss.cached_weights(ctx) == first


def test_report_lines_and_daily_line(ctx):
    assert ss.report_line(ctx) is None                 # nothing to say before any person replies
    build(ctx, {"directory:tpi": (40, 40, 8, 0, None), "ch_bulk": (60, 60, 1, 5, None)})
    lines = ss.report_lines(ctx)
    assert lines[1].startswith("ALL: ") and any(x.startswith("dir:tpi:") and "x" in x for x in lines)
    assert ss.report_line(ctx).startswith("🧭 Replies by source: tpi 8 of 40")


def test_report_cli_runs(ctx, monkeypatch, capsys):
    import leadbot.context as c
    monkeypatch.setattr(c, "build_context", lambda: ctx)
    ss.main(["--report", "--days", "7"])
    assert "found -> checked" in capsys.readouterr().out


def test_diagnostics_allowlist():
    cmds = core.parse_request("leadbot finder.source_score --report --days 30\n")
    assert cmds and cmds[0].kind == "module"
    for bad in ("leadbot finder.source_score --apply", "leadbot finder.source_score --days 999"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad + "\n")


# ---------------------------------------------------------------- BLOCKB 16 Dec: only positive replies are a plus
def _with_base(ctx):
    """Enough positive replies overall for weights (ch_bulk), plus two silent / replying directories to compare."""
    build(ctx, {"ch_bulk": (100, 100, 6, 0, None)})
    a = [firm(ctx, f"Dir A Firm {i}", "directory:tpo") for i in range(40)]
    b = [firm(ctx, f"Dir B Firm {i}", "directory:tpi") for i in range(40)]
    for fid in a + b:
        send(ctx, fid)
    return a, b


def test_a_no_thanks_never_raises_a_source(ctx):
    """Live: Courtney Green's 'No thanks' put directories at x1.379, Payinless's put SIC 68310 at x1.356."""
    a, b = _with_base(ctx)
    reply(ctx, a[0], "stop", "lettings@courtneygreen.test", "Re: Repairs contractor", "No thanks")
    f = ss.funnel(ctx)
    w = ss.weights(f)
    assert f["dir:tpo"]["human"] == 1 and f["dir:tpo"]["optout"] == 1 and f["dir:tpo"]["positive"] == 0
    assert w["dir:tpo"] <= w["dir:tpi"] < 1.0                     # no better than silence (old: above 1.0)
    reply(ctx, b[0], "question", "ops@dirb.test", "Re: Repairs contractor", "Do you cover Kent?")
    assert ss.weights(ss.funnel(ctx))["dir:tpi"] == w["dir:tpi"]   # a question is neutral


def test_opt_outs_count_against_a_source_that_also_has_positive_replies(ctx):
    a, b = _with_base(ctx)
    for fids in (a, b):
        reply(ctx, fids[0], "job")
        reply(ctx, fids[1], "interested")
    for fid in a[2:5]:
        reply(ctx, fid, "stop", snippet="Please remove us from your list")
    w = ss.weights(ss.funnel(ctx))
    assert w["dir:tpo"] < w["dir:tpi"]                            # same positives, 3 opt-outs: lower


@pytest.mark.parametrize("cat,frm,subject,snippet", [
    ("job", "bookings@defoelettings.test", "Valuation confirmed - Wednesday 16 December at 17:00",
     "Your valuation has been booked for Wednesday 16 December at 17:00 at your property."),
    ("call", "noreply@agentmail.test", "Re: Repairs contractor", "Call us on 020 0000 0000"),
    ("other", "office@firm.test", "Thank you for your enquiry", "We will be in touch shortly."),
    ("interested", "lettings@firm.test", "Your enquiry", "This is an automated message, please do not reply."),
    ("job", "team@mail.reapit.com", "Re: enquiry", "New job"),
    ("stop", "website@yasmeenresidential.test", "Yasmeen Residential: Get In Touch",
     "WPForms @media(prefers-color-scheme: light){.header-wrapper{display:none}} Name: Ray ..."),
    ("stop", "joe@ajestateltd.test", "The message was sent successfully.", "The message was sent successfully."),
])
def test_automated_mails_are_never_a_person(ctx, cat, frm, subject, snippet):
    """Defoe's system mailed 'Valuation confirmed' (stored as a person's reply): an auto-reply, never a plus."""
    a, _ = _with_base(ctx)
    reply(ctx, a[0], cat, frm, subject, snippet)
    f = ss.funnel(ctx)
    assert (f["dir:tpo"]["human"], f["dir:tpo"]["positive"], f["dir:tpo"]["acks"]) == (0, 0, 1)


def test_a_real_positive_reply_still_counts(ctx):
    a, b = _with_base(ctx)
    reply(ctx, a[0], "job", "jane@firm.test", "Re: Repairs contractor", "We have a leak at flat 3, can you quote?")
    reply(ctx, a[1], "approved", "ops@firm.test", "Re: Repairs contractor",
          "You have been added to our approved contractor list.")
    f = ss.funnel(ctx)
    assert f["dir:tpo"]["positive"] == 2 and f["dir:tpo"]["acks"] == 0
    w = ss.weights(f)
    assert w["dir:tpo"] > 1.0 > w["dir:tpi"]


@pytest.mark.parametrize("frm,subject,snippet", [
    ("info@payinless.test", "RE: You have a new message on your website", "Hi Ray, No Thanks All the best!"),
    ("bradley@courtneygreen.test", "FW: Repairs contractor for Courtney Green", "No thanks. Kind regards Bradley"),
    ("rochelle@lathamsmith.test", "Re: New Message (sent by contact form at Latham Smith)", "No thanks"),
])
def test_a_person_saying_no_thanks_is_a_person_and_an_opt_out(ctx, frm, subject, snippet):
    """Live replies 16 Dec: real people answering our form, quoted subject of their own site's notification."""
    a, _ = _with_base(ctx)
    reply(ctx, a[0], "stop", frm, subject, snippet)
    f = ss.funnel(ctx)["dir:tpo"]
    assert (f["human"], f["optout"], f["positive"], f["acks"]) == (1, 1, 0, 0)


def test_weights_cached_by_the_old_rule_are_not_used(ctx):
    """Live: directories x1.379 / sic:68310 x1.356 sat in kv for up to an hour - computed afresh after release."""
    import json
    ctx.db.kv_set("source_reply_weights", json.dumps({"at": ctx.now().isoformat(), "w": {"source:directories": 1.379}}))
    assert ss.cached_weights(ctx) == {}
