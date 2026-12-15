"""Contact-form message versions: replies per version, and retiring a clearly weaker version (agent 8).

The writer rotates the versions of each angle evenly (writer.pick_variant). Here we count, per version (messages.variant
on form messages), how many were sent and how many firms wrote back for real (same rules as leadbot/reply_rates.py:
auto-replies, newsletters, out-of-office and bounces don't count; a reply is credited to the LAST form the bot sent that
firm before the reply).

A version is retired only when the evidence is solid:
  - it has at least MIN_SENDS sends, and so has the best version of the same angle;
  - its reply rate is under half the best one's;
  - the gap is worth at least MIN_GAP replies at its own volume (so 0 vs 1 reply never retires anything);
  - at least MIN_ACTIVE versions of the angle stay in use.
Retired versions are kept in kv 'form_variants_retired' (JSON list) and logged as 'variant_retired' events.
Nothing here sends anything. Daily job 'variants' (after the 18:00 report) + lines for the report / dashboard.
"""
from __future__ import annotations

import json

from .reply_rates import NOT_REAL, _norm, is_site_notice

KV = "form_variants_retired"
MIN_SENDS = 150
MIN_GAP = 3.0
MIN_ACTIVE = 2


def retired(ctx) -> set[str]:
    try:
        return set(json.loads(ctx.db.kv_get(KV) or "[]"))
    except (ValueError, TypeError):
        return set()


def active(ctx, labels: list[str]) -> list[str]:
    """The labels still in use, never fewer than MIN_ACTIVE (if too many were retired, the oldest retirements return)."""
    gone = retired(ctx)
    keep = [v for v in labels if v not in gone]
    if len(keep) >= min(MIN_ACTIVE, len(labels)):
        return keep
    return labels[:]


def stats(ctx, labels: list[str] | None = None) -> dict[str, dict]:
    """{label: {'sent': messages, 'firms': firms, 'replied': firms that wrote back after this version}}."""
    db = ctx.db
    rows = db.all("SELECT m.id, m.firm_id, m.variant, m.sent_at, f.name FROM messages m LEFT JOIN firms f "
                  "ON f.id=m.firm_id WHERE m.channel='form' AND m.status='sent' AND m.sent_at IS NOT NULL "
                  "AND m.variant IS NOT NULL ORDER BY m.sent_at")
    out: dict[str, dict] = {}
    by_firm: dict[int, list[tuple[str, str]]] = {}
    names: dict[str, set] = {}
    for r in rows:
        v = r["variant"]
        if labels is not None and v not in labels:
            v = None                                   # still a send the reply may follow (e.g. a rotation)
        if v:
            s = out.setdefault(v, {"sent": 0, "firms": set(), "replied": set()})
            s["sent"] += 1
            s["firms"].add(r["firm_id"])
        by_firm.setdefault(r["firm_id"], []).append((r["sent_at"], v or ""))
        n = _norm(r["name"] or "")
        if len(n) >= 6:
            names.setdefault(n, set()).add(r["firm_id"])
    q = ",".join("?" * len(NOT_REAL))
    for r in db.all("SELECT r.firm_id, r.subject, r.snippet, r.received_at, m.firm_id AS mfirm FROM replies r "
                    "LEFT JOIN messages m ON m.id=r.message_id WHERE r.category IS NOT NULL "
                    f"AND r.category NOT IN ({q})", NOT_REAL):
        firm = r["firm_id"] or r["mfirm"]
        if firm is None and is_site_notice(r["subject"] or ""):
            text = " " + _norm(f"{r['subject'] or ''} {r['snippet'] or ''}") + " "
            hits = {f for n, ids in names.items() if f" {n} " in text for f in ids}
            firm = hits.pop() if len(hits) == 1 else None
        sends = by_firm.get(firm) or []
        before = [s for s in sends if s[0] <= (r["received_at"] or "~")]
        if not before:
            continue
        v = before[-1][1]
        if v and v in out:
            out[v]["replied"].add(firm)
    return {v: {"sent": s["sent"], "firms": len(s["firms"]), "replied": len(s["replied"] & s["firms"])}
            for v, s in out.items()}


def _rate(s: dict) -> float:
    return s["replied"] / s["firms"] if s.get("firms") else 0.0


def review(ctx, groups: dict[str, list[str]] | None = None, *, apply: bool = True) -> list[dict]:
    """Retire clearly weaker versions. groups: angle -> labels (default: writer.FORM_VARIANTS). -> decisions."""
    if groups is None:
        from .outreach_mail.writer import FORM_VARIANTS
        groups = {a: list(g) for a, g in FORM_VARIANTS.items()}
    all_labels = [v for g in groups.values() for v in g]
    st = stats(ctx, all_labels)
    gone = retired(ctx)
    decisions = []
    for angle, labels in groups.items():
        live = [v for v in labels if v not in gone]
        judged = [v for v in live if st.get(v, {}).get("sent", 0) >= MIN_SENDS]
        if len(judged) < 2:
            continue
        best = max(judged, key=lambda v: (_rate(st[v]), st[v]["firms"]))
        best_rate = _rate(st[best])
        for v in sorted(judged, key=lambda v: _rate(st[v])):
            if v == best or len(live) <= MIN_ACTIVE:
                continue
            s = st[v]
            gap = best_rate * s["firms"] - s["replied"]
            if _rate(s) < 0.5 * best_rate and gap >= MIN_GAP:
                live.remove(v)
                gone.add(v)
                d = {"angle": angle, "variant": v, "sent": s["sent"], "firms": s["firms"], "replied": s["replied"],
                     "best": best, "best_firms": st[best]["firms"], "best_replied": st[best]["replied"]}
                decisions.append(d)
                if apply:
                    ctx.db.log_event("variant_retired", source="writer", data=d)
    if decisions and apply:
        ctx.db.kv_set(KV, json.dumps(sorted(gone)))
    return decisions


def lines(ctx, groups: dict[str, list[str]] | None = None) -> list[str]:
    """Plain lines per angle: 'Approved list · £120 call-out: 3 of 152 firms replied (2.0%)'."""
    from .outreach_mail.writer import FORM_VARIANTS, VARIANT_NAMES
    groups = groups or {a: list(g) for a, g in FORM_VARIANTS.items()}
    st = stats(ctx, [v for g in groups.values() for v in g])
    gone = retired(ctx)
    out = []
    for labels in groups.values():
        for v in labels:
            s = st.get(v)
            if not s:
                continue
            pct = f" ({100 * s['replied'] / s['firms']:.1f}%)" if s["firms"] else ""
            tag = " · retired" if v in gone else (" · judging" if s["sent"] < MIN_SENDS else "")
            out.append(f"{VARIANT_NAMES.get(v, v)}: {s['replied']} of {s['firms']} firms replied{pct}{tag}")
    return out


def job(ctx) -> None:
    for d in review(ctx):
        try:
            from .outreach_mail.writer import VARIANT_NAMES
            ctx.notifier.send(f"✍️ Stopped using a weaker form message: {VARIANT_NAMES.get(d['variant'], d['variant'])} "
                              f"({d['replied']} of {d['firms']} firms replied, vs {d['best_replied']} of "
                              f"{d['best_firms']} for the best one).")
        except Exception:
            pass
