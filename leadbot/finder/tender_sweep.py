"""Alias for `python -m leadbot.finder.tenders sweep` (agent 10). Read-only unless --queue.

    docker compose exec -T leadbot python -m leadbot.finder.tender_sweep [--days 30] [--top 15] [--queue]
"""
from __future__ import annotations


def main(argv=None) -> str:
    from .tenders import main as tenders_main
    return tenders_main(["sweep", *(argv if argv is not None else __import__("sys").argv[1:])])


if __name__ == "__main__":
    main()
