"""INV4 (15 Dec investigation): bot vs 8-10 Dec Edge batch acknowledgement rates by website platform. Read-only."""
import hashlib
import json

from leadbot.tools import cohort_platforms as C


def _cache(dirp, url, html):
    (dirp / (hashlib.sha256(url.encode()).hexdigest() + ".json")).write_text(
        json.dumps({"url": url, "final_url": url, "status": 200, "text": html, "blocked": False, "error": None}))


def test_classify_platforms():
    assert C.classify_html('<script src="https://assets.homeflow.co.uk/x.js">').group == "property platform"
    assert C.classify_html('<link href="/wp-content/themes/x/style.css"><form class="wpcf7-form">').platform == "WordPress"
    s = C.classify_html('<link href="/wp-content/x.css"><div class="elementor-form"></div>'
                        '<script src="https://www.google.com/recaptcha/api.js?render=abc"></script>')
    assert s.form_tool == "Elementor" and "reCAPTCHA v3 (invisible)" in s.antispam
    assert C.classify_html('<img src="https://static.wixstatic.com/a.png">').group == "hosted builder"
    assert C.classify_html("<html><body>hello</body></html>").group == "other site"
    assert C.classify_html("").group == "no cached page"
    # a property platform plugin inside WordPress counts as the platform, not plain WordPress
    assert C.classify_html('<link href="/wp-content/plugins/propertyhive/x.css">').group == "property platform"
    assert "CleanTalk" in C.classify_html('<input name="ct_checkjs"><link href="/wp-content/a.css">').antispam


def test_cached_html_reads_only_the_cache(tmp_path):
    _cache(tmp_path, "https://acme.co.uk/", "<p>wp-content</p>")
    html = C.cached_html(tmp_path, C.candidate_urls("acme.co.uk"))
    assert "wp-content" in html
    assert C.cached_html(tmp_path, C.candidate_urls("nobody.co.uk")) == ""


def test_edge_cohort_uses_submitted_rows_and_responders(tmp_path):
    seed = tmp_path / "forms_used.csv"
    seed.write_text("Firm,Website,Segment,Route,Status,Date\n"
                    "A,https://www.a.co.uk,,form,Sent,8 Dec\n"
                    "B,b.co.uk,,form,Probably sent (not confirmed),9 Dec\n"
                    "C,c.co.uk,,form,Skipped (no usable form),9 Dec\n"
                    "D,d.co.uk,,form,Captcha - left for Ray,10 Dec\n")
    rows = C.edge_cohort(seed, {"ack_subject": ["a.co.uk"], "any_response": ["a.co.uk", "d.co.uk"]})
    assert [r["domain"] for r in rows] == ["a.co.uk", "b.co.uk", "d.co.uk"]       # skipped rows never went
    assert [(r["ack"], r["any"]) for r in rows] == [(True, True), (False, False), (False, True)]


def test_bot_cohort_and_comparison(ctx, tmp_path):
    db = ctx.db

    def firm(dom):
        return db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                         (dom, dom, f"https://{dom}/", "test", "contacted"))

    def sent(fid, proof):
        return db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level) "
                         "VALUES (?,?,?,?,?,datetime('now','-2 hours'),?)", (fid, "form", "first", "hi", "sent", proof))
    f1, f2, f3 = firm("hf.co.uk"), firm("wp1.co.uk"), firm("wp2.co.uk")
    sent(f1, "email")                               # acked (proof upgraded by email)
    sent(f2, "server")
    m3 = sent(f3, "page")
    db.execute("INSERT INTO replies(firm_id, message_id, mailbox, category, received_at) VALUES "
               "(?,?,?,?,datetime('now','-1 hours'))", (f3, m3, "sales@x", "interested"))   # a person, not an ack
    bot = C.bot_cohort(db, 2)
    assert [(b["domain"], b["ack"], b["any"]) for b in bot] == [
        ("hf.co.uk", True, True), ("wp1.co.uk", False, False), ("wp2.co.uk", False, True)]
    cache = tmp_path / "cache"
    cache.mkdir()
    _cache(cache, "https://hf.co.uk/", '<script src="//homeflow.co.uk/a.js">')
    for d in ("wp1.co.uk", "wp2.co.uk"):
        _cache(cache, f"https://{d}/", '<link href="/wp-content/x.css"><form class="wpcf7-form">')
    C.attach_sites(bot, db, cache)
    edge = ([{"domain": f"p{i}.co.uk", "ack": i < 9, "any": i < 9, "site": C.Site("Homeflow", "property platform")}
             for i in range(10)] +
            [{"domain": f"w{i}.co.uk", "ack": i < 1, "any": i < 1, "site": C.Site("WordPress", "WordPress")}
             for i in range(20)])
    res = C.compare(edge, bot)
    rows = {r["group"]: r for r in res["rows"]}
    assert rows["property platform"]["rate_used"] == 0.9 and rows["WordPress"]["rate_used"] == 0.05
    assert abs(res["bot_expected"] - (0.9 + 2 * 0.05)) < 1e-9 and res["bot_observed"] == 1
    out = C.render(res, edge, bot, True)
    assert "in line with the Edge batch" in out and "Homeflow" in out and "#" in out


def test_poisson():
    assert abs(C.poisson_le(6, 8.9) - 0.218) < 0.005
    assert C.poisson_le(0, 0) == 1.0


def test_responders_seed_file_is_domains_only():
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "data" / "seed" / C.RESPONDERS_FILE
    d = json.loads(p.read_text())
    assert set(d) == {"any_response", "ack_subject"} and len(d["ack_subject"]) >= 50
    assert all("@" not in x and "." in x for v in d.values() for x in v)      # business domains, no addresses


def test_diagnostics_allowlist():
    from deploy.updater import core
    cmds = core.parse_request("leadbot tools.cohort_platforms --days 2 --list\n")
    assert len(cmds) == 1 and cmds[0].kind == "module"
    for bad in ("leadbot tools.cohort_platforms --db /tmp/x\n", "leadbot tools.cohort_platforms --days 99\n"):
        try:
            core.parse_request(bad)
            assert False, bad
        except core.RequestRejected:
            pass
