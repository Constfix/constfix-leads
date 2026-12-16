"""REVIEW1 S1-r (release 10): firms verified BEFORE release 10 keep their old notes, so a 'no sales approaches' notice
on a contact page next to a footer form elsewhere (or on an about page of an email-lane firm) left them contactable
until something re-checked them. A one-off sweep replays the crawl over the CACHED pages only (no web request); a
notice on a home / contact / about page sets the sticky no_sales:<id> marker, and the hourly sweep_no_contact moves
the firm to 'none' (reversible, nothing deleted). Read-only count: checker.recheck --no-sales-cache."""
import json

from leadbot.checker.check import NO_SALES_KV, firm_stop
from leadbot.checker.recheck import (NO_SALES_CACHE_KEY, no_sales_cache_main, no_sales_from_cache, sweep_no_contact,
                                     undo_no_sales_cache)
from tests.test_checker import add_firm, web  # noqa: F401  (fixture: offline web + a real PoliteFetcher cache)

FOOTER = "<form action='/send'><input name='name'><textarea name='message'></textarea><button>Send</button></form>"
BODY = "<p>Sanford has run its 14 shared houses and six flats on Sanford Walk since 1974.</p>"
OLD_NOTES = json.dumps({"has_form": True, "form_kind": "general", "usable": True})     # written before release 10


def site(web, domain, home, contact=None, about=None, extra=None):
    links = "<a href='/contact-us'>Contact</a>" + ("<a href='/about-us'>About us</a>" if about else "") + \
        "".join(f"<a href='{p}'>{p.strip('/')}</a>" for p in (extra or {}))
    pages = {"/": f"<html><head><title>{domain}</title></head><body>{links}{home}</body></html>"}
    if contact is not None:
        pages["/contact-us"] = f"<html><body>{contact}</body></html>"
    if about is not None:
        pages["/about-us"] = f"<html><body>{about}</body></html>"
    pages.update({p: f"<html><body>{t}</body></html>" for p, t in (extra or {}).items()})
    web["sites"][domain] = pages


def cache(ctx, domain, paths):
    """What the old checker read (its fetcher's cache)."""
    for p in paths:
        assert ctx.fetcher.get(f"https://{domain}{p}").ok


def old_firm(ctx, name, domain, channel="form", status="verified"):
    return add_firm(ctx, name, domain, status=status, channel=channel, segment="core", form_notes=OLD_NOTES,
                    form_url=f"https://{domain}/" if channel == "form" else None, is_corporate=1)


def chan(ctx, fid):
    return ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,))


def test_a_contact_page_notice_next_to_a_footer_form_stops_an_old_firm_without_a_web_request(ctx, web):
    site(web, "sanford.coop", BODY + FOOTER, "<p>Please note: no sales approaches.</p>")
    cache(ctx, "sanford.coop", ["/", "/contact-us"])
    fid = old_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    row = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert firm_stop(ctx.db, row) is None and sweep_no_contact(ctx) == []    # old code: still contactable
    calls = len(web["calls"])
    out = no_sales_from_cache(ctx)
    assert len(web["calls"]) == calls                                          # cached pages only
    assert out["marked"] == 1 and out["firms"] == [(fid, "Sanford Housing Co-operative",
                                                     "https://sanford.coop/contact-us")]
    assert ctx.db.kv_get(f"{NO_SALES_KV}{fid}") == "https://sanford.coop/contact-us"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='no_sales_marked' AND firm_id=?", (fid,)) == 1
    assert "no sales approaches" in firm_stop(ctx.db, ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)))
    assert [x["id"] for x in sweep_no_contact(ctx)] == [fid] and chan(ctx, fid) == "none"
    assert ctx.db.kv_get(NO_SALES_CACHE_KEY).startswith("done") and ctx.db.kv_get(NO_SALES_CACHE_KEY).endswith(
        "1 marked")
    # reversible: the marker is cleared (kept as ''), the channel goes back
    assert undo_no_sales_cache(ctx, fid) and chan(ctx, fid) == "form"
    assert ctx.db.kv_get(f"{NO_SALES_KV}{fid}") == "" and firm_stop(ctx.db, ctx.db.one(
        "SELECT * FROM firms WHERE id=?", (fid,))) is None
    assert not undo_no_sales_cache(ctx, fid)


def test_an_about_page_notice_stops_an_email_lane_firm(ctx, web):
    site(web, "vistahive.co.uk", BODY, "<p>Email office@vistahive.co.uk</p>",
         about="<p>We do not accept unsolicited sales calls or emails.</p>")
    cache(ctx, "vistahive.co.uk", ["/", "/contact-us", "/about-us"])
    fid = old_firm(ctx, "Vista Hive Lettings", "vistahive.co.uk", channel="email", status="contacted")
    assert no_sales_from_cache(ctx)["marked"] == 1
    sweep_no_contact(ctx)
    assert chan(ctx, fid) == "none"


def test_no_notice_a_legal_page_only_or_nothing_cached_marks_nothing(ctx, web):
    site(web, "cleanestates.co.uk", BODY + FOOTER, "<p>Call us any time.</p>")
    cache(ctx, "cleanestates.co.uk", ["/", "/contact-us"])
    site(web, "remanco.co.uk", BODY, "<p>Write to us.</p>",
         extra={"/privacy-policy": "<p>We never send unsolicited email.</p>"})
    cache(ctx, "remanco.co.uk", ["/", "/contact-us", "/privacy-policy"])
    site(web, "porchlight.org.uk", BODY, "<p>Please note: no sales approaches.</p>")        # never read: not cached
    a = old_firm(ctx, "Clean Estates", "cleanestates.co.uk")
    b = old_firm(ctx, "Remanco Ltd", "remanco.co.uk", channel="email")
    c = old_firm(ctx, "Porchlight Ltd", "porchlight.org.uk", channel="email")
    calls = len(web["calls"])
    out = no_sales_from_cache(ctx)
    assert out["marked"] == 0 and out["no_cache"] == 1 and out["looked"] == 3 and len(web["calls"]) == calls
    sweep_no_contact(ctx)
    assert [chan(ctx, i) for i in (a, b, c)] == ["form", "email", "email"]


def test_read_only_count_writes_nothing_and_the_sweep_resumes_until_done(ctx, web, capsys):
    for d in ("one.co.uk", "two.co.uk"):
        site(web, d, BODY + FOOTER, "<p>No marketing emails please.</p>")
        cache(ctx, d, ["/", "/contact-us"])
    a, b = old_firm(ctx, "One Lets", "one.co.uk"), old_firm(ctx, "Two Lets", "two.co.uk")
    kv = ctx.db.scalar("SELECT COUNT(*) FROM kv")
    assert no_sales_cache_main([], ctx) == 0
    printed = capsys.readouterr().out
    assert "notice on a home / contact / about page: 2" in printed and "#%d One Lets" % a in printed
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv") == kv and not ctx.db.scalar(
        "SELECT COUNT(*) FROM events WHERE type='no_sales_marked'")
    first = no_sales_from_cache(ctx, limit=1)                                  # a run out of time after one firm
    assert first["marked"] == 1 and first["left"] == 1 and not ctx.db.kv_get(NO_SALES_CACHE_KEY)
    second = no_sales_from_cache(ctx)
    assert second["marked"] == 1 and ctx.db.kv_get(NO_SALES_CACHE_KEY).endswith("2 marked")
    assert no_sales_from_cache(ctx) == {"looked": 0, "marked": 0, "no_cache": 0, "left": 0, "firms": []}   # one-off
    assert ctx.db.kv_get(f"{NO_SALES_KV}{a}") and ctx.db.kv_get(f"{NO_SALES_KV}{b}")


def test_the_hourly_job_runs_it_before_the_no_contact_sweep(ctx, web, monkeypatch):
    site(web, "sanford.coop", BODY + FOOTER, "<p>Please note: no sales approaches.</p>")
    cache(ctx, "sanford.coop", ["/", "/contact-us"])
    fid = old_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    from leadbot import main as M
    from leadbot.checker import recheck
    monkeypatch.setattr(recheck, "hourly", lambda c: {})
    monkeypatch.setattr("leadbot.finder.second_chance.second_chance", lambda c: None)
    M.job_recheck(ctx)
    assert chan(ctx, fid) == "none"
