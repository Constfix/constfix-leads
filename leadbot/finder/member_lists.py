"""Small trade-body member lists read once at research time (agent 5, 15 Dec; docs/IDEAS_CHANNELS.md §1).

Some associations publish one short page of members with each member's own website and nothing to crawl
repeatedly. Those websites are kept here and added to the finder once (source 'member_list:<list>'), so the checker
verifies each firm and the normal forms lane contacts it through its OWN site. Only members in London or within
about an hour are listed; the association's site is not fetched again.

ARCO (Associated Retirement Community Operators), arcouk.org/members, read 15 Dec 2026 (23 members; robots.txt
allows the page; crawl-delay 10). The 7 below run retirement communities in London or within about an hour.
"""
from __future__ import annotations

from .store import Store

LISTS: dict[str, dict] = {
    "arco": {
        "firm_type": "retirement community operator (ARCO member)", "segment": "operators",
        "url": "https://www.arcouk.org/members",
        "members": [
            ("Auriens Group", "https://www.auriens.com/"),
            ("Riverstone Living", "https://www.riverstoneliving.com/"),
            ("LifeCare Residences", "https://www.lifecareresidences.co.uk"),
            ("Jewish Care", "https://www.jewishcare.org"),
            ("Tonic Housing Association Limited", "http://tonichousing.org.uk"),
            ("LMS Retirement Living Limited", "https://www.castleviewwindsor.co.uk/"),
            ("Augustinian Care - St George's Park", "http://stgeorgespark.co.uk"),
        ],
    },
}


def run(ctx) -> dict:
    """Add each listed member once (kv member_seed:<list>:<website>). Store.add skips known domains, known names
    and suppressed (client / partner / do-not-contact) names."""
    out = {"added": 0, "skipped": 0}
    if ctx.paused:
        return out
    store = Store(ctx)
    for key, cfg in LISTS.items():
        for name, site in cfg["members"]:
            flag = f"member_seed:{key}:{site}"
            if ctx.db.kv_get(flag):
                continue
            fid = store.add(name=name, website=site, source=f"member_list:{key}", keyword=cfg["url"],
                            segment=cfg["segment"], firm_type=cfg["firm_type"])
            ctx.db.kv_set(flag, ctx.now().date().isoformat())
            out["added" if fid else "skipped"] += 1
    if out["added"] or out["skipped"]:
        ctx.db.log_event("member_lists", source="finder", data=out)
    return out
