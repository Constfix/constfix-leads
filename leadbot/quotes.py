"""Win-rate tracking for Ray's quotes (IMP2d, 16 Dec; Ray delegated, coordinator approved).

Ray logs his own quotes and outcomes in Telegram, so he learns his real winning price per kind of job:
  /quote <firm or site> <amount> [job type]   e.g.  /quote acmeblocks.co.uk £1,250 leak repair
  /won <firm or site>                         the latest open quote for that firm -> won
  /lost <firm or site> [reason]               -> lost (the words after the firm are the reason)
  /quotes                                     win rate and average won vs lost amount, by job type (90 days)
A quote links to the bot's firm record when the site or name matches; otherwise the firm text is kept as Ray typed it.
Nothing here ever contacts a lead: it only stores Ray's own notes and answers him in his chat.
"""
from __future__ import annotations

import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER REFERENCES firms(id),
  firm_text TEXT NOT NULL,
  amount REAL NOT NULL,
  job_type TEXT,
  quoted_at TEXT NOT NULL DEFAULT (datetime('now')),
  outcome TEXT,            -- NULL (open) | won | lost
  outcome_at TEXT,
  reason TEXT
);
CREATE INDEX IF NOT EXISTS quotes_open ON quotes(outcome, quoted_at);
"""
AMOUNT = re.compile(r"^£?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(k)?$", re.I)
DOMAINISH = re.compile(r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/.*)?$", re.I)


def ensure_table(db) -> None:
    db.executescript(SCHEMA)


def _amount(tok: str) -> float | None:
    m = AMOUNT.match(tok.strip())
    if not m:
        return None
    v = float(m.group(1).replace(",", "") + (f".{m.group(2)}" if m.group(2) else ""))
    return v * 1000 if m.group(3) else v


def parse_quote(arg: str) -> tuple[str, float, str | None] | None:
    """'<firm words> <amount> [job type]' -> (firm, amount, job type); None when there is no firm or amount."""
    toks = (arg or "").split()
    for i, t in enumerate(toks):
        a = _amount(t)
        if a is not None and i > 0 and a > 0:
            job = " ".join(toks[i + 1:]).strip(" -,.") or None
            return " ".join(toks[:i]), a, (job[:60] if job else None)
    return None


def match_firm(db, text: str) -> tuple[int | None, str | None]:
    """(firm id, firm name) for a site or a name; (None, None) when the bot doesn't know the firm."""
    from .db import norm_domain
    t = (text or "").strip()
    if not t:
        return None, None
    if DOMAINISH.match(t):
        dom = norm_domain(t)
        r = db.one("SELECT id, name FROM firms WHERE domain=? ORDER BY (status IN ('contacted','replied','approved')) "
                   "DESC, id DESC LIMIT 1", (dom,)) if dom else None
        return (r["id"], r["name"]) if r else (None, None)
    pat = "%" + t.lower().replace("%", "").replace("_", "") + "%"
    r = db.one("SELECT id, name FROM firms WHERE lower(name) LIKE ? ORDER BY (status IN ('contacted','replied','approved')) "
               "DESC, length(name), id DESC LIMIT 1", (pat,)) if len(t) >= 3 else None
    return (r["id"], r["name"]) if r else (None, None)


def _money(v: float) -> str:
    return f"£{v:,.0f}" if abs(v - round(v)) < 0.005 else f"£{v:,.2f}"


def log_quote(db, arg: str) -> str:
    ensure_table(db)
    p = parse_quote(arg)
    if not p:
        return "Send it like: /quote acmeblocks.co.uk £1,250 leak repair  (firm or site, amount, then the job type)"
    firm_text, amount, job = p
    fid, fname = match_firm(db, firm_text)
    db.execute("INSERT INTO quotes(firm_id, firm_text, amount, job_type) VALUES (?, ?, ?, ?)",
               (fid, firm_text[:80], amount, job))
    link = f" · linked to {fname}" if fname else " · not a firm the bot knows (kept as you typed it)"
    return f"📝 Quote logged: {_money(amount)} for {firm_text}" + (f" ({job})" if job else "") + link + \
        "\nWhen you hear back: /won " + firm_text + "  or  /lost " + firm_text + " too expensive"


def _open_match(db, arg: str):
    """The latest open quote whose firm (as typed, its site or its name) starts the text; (row, rest of the text)."""
    low = (arg or "").strip().lower()
    best, best_len = None, -1
    for q in db.all("SELECT q.*, f.name AS fname, f.domain AS fdomain FROM quotes q LEFT JOIN firms f ON f.id=q.firm_id "
                    "WHERE q.outcome IS NULL ORDER BY q.id DESC"):
        for key in (q["firm_text"], q["fdomain"], q["fname"]):
            k = (key or "").strip().lower()
            if k and (low == k or low.startswith(k + " ")) and len(k) > best_len:
                best, best_len = q, len(k)
    if best is None:
        fid, _ = match_firm(db, low.split(" ")[0]) if low else (None, None)
        if fid:
            best = db.one("SELECT * FROM quotes WHERE outcome IS NULL AND firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
            best_len = len(low.split(" ")[0])
    return best, (arg or "").strip()[best_len:].strip(" -,.") if best is not None else ""


def set_outcome(db, arg: str, outcome: str) -> str:
    ensure_table(db)
    if not (arg or "").strip():
        return f"Send it like: /{outcome} acmeblocks.co.uk" + (" too expensive" if outcome == "lost" else "")
    q, rest = _open_match(db, arg)
    if q is None:
        return f"No open quote for '{arg.strip()[:60]}'. Log it first: /quote <firm or site> <amount> [job type]"
    reason = (rest[:120] or None) if outcome == "lost" else None
    db.execute("UPDATE quotes SET outcome=?, outcome_at=datetime('now'), reason=? WHERE id=?", (outcome, reason, q["id"]))
    word = "🏆 Won" if outcome == "won" else "❌ Lost"
    return f"{word}: {_money(q['amount'])} for {q['firm_text']}" + (f" ({q['job_type']})" if q["job_type"] else "") + \
        (f" · reason: {reason}" if reason else "") + "\n" + (summary_line(db, 90) or "")


def stats(db, days: int = 90) -> dict:
    ensure_table(db)
    rows = db.all("SELECT amount, job_type, outcome FROM quotes WHERE quoted_at >= datetime('now', ?)", (f"-{int(days)} days",))
    out = {"sent": len(rows), "won": 0, "lost": 0, "open": 0, "won_amt": [], "lost_amt": [], "by_job": {}}
    for r in rows:
        o = r["outcome"] or "open"
        out[o] += 1
        if o in ("won", "lost"):
            out[f"{o}_amt"].append(float(r["amount"]))
        j = out["by_job"].setdefault((r["job_type"] or "other").lower(), {"sent": 0, "won": 0, "lost": 0,
                                                                         "won_amt": [], "lost_amt": []})
        j["sent"] += 1
        if o in ("won", "lost"):
            j[o] += 1
            j[f"{o}_amt"].append(float(r["amount"]))
    return out


def _avg(xs: list[float]) -> str:
    return _money(sum(xs) / len(xs)) if xs else "-"


def _rate(won: int, lost: int) -> str:
    return f"{round(100 * won / (won + lost))}%" if (won + lost) else "-"


def summary_line(db, days: int = 7) -> str | None:
    """'💷 Quotes (7 days): 6 sent · 2 won · 1 lost · 3 open · win rate 67% · avg won £850 vs lost £1,400', or None."""
    s = stats(db, days)
    if not s["sent"]:
        return None
    return (f"💷 Quotes ({days} days): {s['sent']} sent · {s['won']} won · {s['lost']} lost · {s['open']} open · "
            f"win rate {_rate(s['won'], s['lost'])} · avg won {_avg(s['won_amt'])} vs lost {_avg(s['lost_amt'])}")


def report(db, days: int = 90) -> str:
    s = stats(db, days)
    if not s["sent"]:
        return ("No quotes logged yet. Log one: /quote <firm or site> <amount> [job type], then /won or /lost when you "
                "hear back. I'll show your win rate and the prices that win, by kind of job.")
    lines = [summary_line(db, days) or ""]
    for job, j in sorted(s["by_job"].items(), key=lambda kv: -kv[1]["sent"])[:8]:
        lines.append(f"  {job}: {j['sent']} sent · won {j['won']}/{j['won'] + j['lost']} ({_rate(j['won'], j['lost'])}) · "
                     f"avg won {_avg(j['won_amt'])} vs lost {_avg(j['lost_amt'])}")
    reasons = db.all("SELECT reason, COUNT(*) n FROM quotes WHERE outcome='lost' AND reason IS NOT NULL AND "
                     "quoted_at >= datetime('now', ?) GROUP BY lower(reason) ORDER BY n DESC LIMIT 3", (f"-{int(days)} days",))
    if reasons:
        lines.append("  Lost because: " + " · ".join(f"{r['reason']} ({r['n']})" for r in reasons))
    return "\n".join(lines)
