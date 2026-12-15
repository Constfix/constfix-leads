"""Weekly brain judged by no-CAPTCHA form yield (Ray, 15 Dec), zero weights never raised; checker order."""
from leadbot import brain
from leadbot.finder import keywords
from leadbot.finder.priority import CHECK_ORDER_SQL, found_priority, next_to_check
from leadbot.finder.store import Store


def add(ctx, source, keyword, n, form=0, captcha=0, status="verified", email=0):
    """n firms from source/keyword: `form` usable form firms, `captcha` CAPTCHA-form firms, `email` email-only."""
    for i in range(n):
        if i < form:
            ch, notes = "form", '{"captcha": false}'
        elif i < form + captcha:
            ch, notes = "form", '{"captcha": true}'
        elif i < form + captcha + email:
            ch, notes = "email", None
        else:
            ch, notes, = None, None
        st = status if ch else "rejected"
        ctx.db.execute("INSERT INTO firms(name, domain, source, keyword, status, channel, form_notes) "
                       "VALUES (?,?,?,?,?,?,?)", (f"{source}{keyword}{i}", f"{source}-{abs(hash(keyword))}-{i}.co.uk",
                                                  source, keyword, st, ch, notes))


def test_sources_by_form_yield_and_zero_stays_zero(ctx):
    ctx.tunables.set(["sources"], {"companies_house": 1.0, "brave": 1.0, "osm": 0.6, "directories": 0,
                                   "places": 1.0}, "test")
    add(ctx, "companies_house", "sic:68320 Croydon", 40, form=15, email=10)       # 37% form leads -> up
    add(ctx, "brave", "managing agent E8", 40, form=1, captcha=10, email=20)       # CAPTCHA/email only -> down
    add(ctx, "directory:tpi", "https://x/list", 40, form=20)                      # weight 0: stays 0
    add(ctx, "osm", "osm:51.35,-0.35", 10, form=8)                                 # too few found to judge
    st = brain.source_stats(ctx)
    assert st["companies_house"]["forms"] == 15 and st["brave"]["forms"] == 1
    changes = brain.adjust_sources(ctx, st)
    w = ctx.tunables.get("sources")
    assert w["companies_house"] > 1.0 and w["brave"] < 1.0
    assert w["directories"] == 0 and w["osm"] == 0.6 and w["places"] == 1.0
    assert any("no-CAPTCHA form leads" in c for c in changes)


def test_keywords_by_form_yield_zero_stays_zero(ctx):
    db = ctx.db
    for q, w in (("sic:68320 Croydon", 1.0), ("managing agent E8", 1.0), ("kitchen installer Croydon", 0.0),
                 ("sic:68310 Harrow", 1.0)):
        db.execute("INSERT INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)",
                   (q, "core", None, "brave" if " " in q and not q.startswith("sic") else "companies_house", w))
    add(ctx, "companies_house", "sic:68320 Croydon", 20, form=9)
    add(ctx, "brave", "managing agent E8", 20, captcha=8, email=8)              # nothing Ray can use
    add(ctx, "brave", "kitchen installer Croydon", 20, form=20)                 # off on purpose
    add(ctx, "companies_house", "sic:68310 Harrow", 5, form=5)                  # too few to judge
    keywords.refresh_stats(ctx)
    brain.adjust_keywords(ctx)
    wt = {r["query"]: r["weight"] for r in db.all("SELECT query, weight FROM keywords")}
    assert wt["sic:68320 Croydon"] > 1.0 and wt["managing agent E8"] < 1.0
    assert wt["kitchen installer Croydon"] == 0.0 and wt["sic:68310 Harrow"] == 1.0


def test_weekly_report_talks_form_leads(ctx):
    ctx.tunables.set(["segments", "sellers", "weight"], 0.0, "test")
    add(ctx, "companies_house", "sic:68320 Croydon", 30, form=12)
    text = brain.weekly(ctx)
    assert "no-CAPTCHA form leads" in text
    assert ctx.tunables.get("segments", "sellers", "weight") == 0.0
    assert "form leads" in brain.source_trial_report(ctx)


def test_check_priority(ctx):
    plain = found_priority(ctx, "companies_house", "core", {"wordpress": True, "cf7": True})
    bare = found_priority(ctx, "companies_house", "core", None)
    cap = found_priority(ctx, "companies_house", "core", {"captcha": True})
    assert plain > bare > cap
    assert found_priority(ctx, "osm", "core") > found_priority(ctx, "brave", "core")
    assert found_priority(ctx, "companies_house", "core") > found_priority(ctx, "companies_house", "operators")
    st = Store(ctx)
    a = st.add(name="Alder Lettings", website="https://alderlettings.co.uk", source="brave", segment="core")
    b = st.add(name="Birch Lettings", website="https://birchlettings.co.uk", source="companies_house", segment="core",
               hints={"wordpress": True, "cf7": True})
    c = st.add(name="Cedar Lettings", website="https://cedarlettings.co.uk", source="companies_house",
               segment="core", hints={"captcha": True})
    d = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                      ("Dove Lettings", "dovelettings.co.uk", "https://dovelettings.co.uk/", "forms_used", "found"))
    order = next_to_check(ctx, 10)
    assert order.index(d) < order.index(b) < order.index(a) < order.index(c)
    # the same order through the one-line SQL for main.py job_check
    rows = ctx.db.all(f"SELECT id FROM firms WHERE status='found' {CHECK_ORDER_SQL} LIMIT 30")
    assert [r["id"] for r in rows] == order
