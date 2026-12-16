"""BLOCKB F5 (live 16 Dec 14:38 UTC): 113 'ConnectError' / 'ConnectTimeout' rejects had used all 3 quick retries
within ~10 h of a burst from 15 Dec 23:06; the 7-day second chance was days away. A network error gets ONE more
try at least 24 h after its last check - never a refusal (403 / 401 / challenge / robots / 429)."""
import pytest

from leadbot.checker.check import requeue_retryable
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures


def _firm(gctx, name, reason, hours_ago, tries=3):
    fid = mk(gctx, name, f"{name.lower().replace(' ', '')}.co.uk", status="rejected", reject_reason=reason)
    gctx.db.execute("UPDATE firms SET checked_at=datetime('now', ?) WHERE id=?", (f"-{hours_ago} hours", fid))
    gctx.db.kv_set(f"check_retry:{fid}", str(tries))
    return fid


@pytest.mark.parametrize("err", ["ConnectError", "ConnectTimeout", "ReadTimeout", "RemoteProtocolError"])
def test_a_network_error_gets_one_late_try_after_a_day(gctx, err):
    fid = _firm(gctx, f"Late {err} Estates", f"site unreachable or blocks bots ({err})", 25)
    out = requeue_retryable(gctx)
    assert out["late"] == 1 and out["requeued"] == 1                          # old code: gave_up
    assert gctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "found"
    gctx.db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now','-30 hours') WHERE id=?", (fid,))
    out = requeue_retryable(gctx)
    assert out["requeued"] == 0 and out["gave_up"] == 1                       # only once


def test_not_before_a_day_and_never_a_refusal(gctx):
    early = _firm(gctx, "Early Estates", "site unreachable or blocks bots (ConnectError)", 20)
    refused = [_firm(gctx, f"Refused {i} Estates", f"site unreachable or blocks bots ({r})", 30)
               for i, r in enumerate(["blocked", "blocked HTTP 403", "blocked HTTP 401", "robots.txt disallows",
                                      "blocked HTTP 429"])]
    out = requeue_retryable(gctx)
    assert out["requeued"] == 0 and "late" not in out
    st = {r["id"]: r["status"] for r in gctx.db.all("SELECT id, status FROM firms")}
    assert all(st[f] == "rejected" for f in [early, *refused])


def test_quick_retries_unchanged(gctx):
    fid = _firm(gctx, "Quick Estates", "site unreachable or blocks bots (ConnectError)", 7, tries=1)
    out = requeue_retryable(gctx)
    assert out == {"requeued": 1, "gave_up": 0, "unstuck": 0}
    assert gctx.db.kv_get(f"check_retry:{fid}") == "2" and gctx.db.kv_get(f"check_retry_late:{fid}") is None
