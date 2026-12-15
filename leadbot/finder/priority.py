"""Which found firms the checker should look at first (Ray, 15 Dec: only no-CAPTCHA form leads count).

A priority in [0, 1) is stored in firms.score when a firm is found (Store.add). The checker overwrites
firms.score with its own score when it verifies the firm, so this value only matters while status='found'.
Higher first:
- Ray's own past form firms (source 'forms_used'): they rejoin the 2-week rotation, so check them early;
- homepage hints of a plain enquiry form (WordPress + Contact Form 7 / WPForms / Gravity / Elementor form);
- sources rich in small independent firms with their own websites (OpenStreetMap high-street agents,
  member directories, Companies House agents);
- the segment's current weight (core first);
- recently incorporated firms (small bonus).
A homepage that already loads a CAPTCHA goes to the back; estate-agency platform sites lower down.
"""
from __future__ import annotations

SOURCE_BASE = {"forms_used": 0.9, "osm": 0.45, "directory": 0.4, "ch_bulk": 0.35, "companies_house": 0.35, "brave": 0.3,
               "places": 0.3, "tender": 0.2, "seed_prospects": 0.5}
FORM_PLUGINS = ("cf7", "wpforms", "gravity", "elementor_form")

# One-line ORDER BY for the checker queue (same order as next_to_check).
CHECK_ORDER_SQL = ("ORDER BY CASE WHEN source='forms_used' THEN 0.9 ELSE COALESCE(score, 0) END DESC, id")


def found_priority(ctx, source: str | None, segment: str | None, hints: dict | None = None) -> float:
    base = SOURCE_BASE.get((source or "").split(":")[0], 0.3)
    h = hints or {}
    if any(h.get(k) for k in FORM_PLUGINS):
        base += 0.25
    elif h.get("wordpress"):
        base += 0.1
    if h.get("captcha"):
        base -= 0.3
    if h.get("agent_platform"):
        base -= 0.15                  # estate-agency platform sites: forms often CAPTCHA'd or portal-only
    if h.get("young"):
        base += 0.05                  # incorporated in the last 3 years: more open to a new contractor
    seg_w = 0.5
    if segment:
        seg_w = float((ctx.tunables.get("segments", segment, default={}) or {}).get("weight", 0.5))
    base += 0.2 * min(max(seg_w, 0.0), 1.0)
    return round(min(max(base, 0.0), 0.99), 3)


def next_to_check(ctx, n: int) -> list[int]:
    """Ids of found firms in check order."""
    return [r["id"] for r in ctx.db.all(f"SELECT id FROM firms WHERE status='found' {CHECK_ORDER_SQL} LIMIT ?", (n,))]
