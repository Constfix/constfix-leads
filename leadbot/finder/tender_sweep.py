"""One-off tender sweep on the server (agent 10). Read-only unless --queue.

    docker compose exec -T leadbot python -m leadbot.finder.tender_sweep [--days 30] [--top 15] [--queue]
"""
from __future__ import annotations

import argparse

from ..context import build_context
from .tenders import format_sweep, sweep


def main(argv=None) -> str:
    ap = argparse.ArgumentParser(description="Tender sweep: Contracts Finder + Find a Tender, ConstFix rules "
                                             "(read-only unless --queue)")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--queue", action="store_true", help="also put them in Ray's Telegram queue (never twice)")
    a = ap.parse_args(argv)
    ctx = build_context()
    text = format_sweep(sweep(ctx, a.days, a.top, a.queue), ctx.now().date())
    print(text)
    return text


if __name__ == "__main__":
    main()
