"""Telegram Mini App initData check (https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app).

secret = HMAC_SHA256(key="WebAppData", msg=bot_token); hash = HMAC_SHA256(key=secret, msg=data_check_string),
where data_check_string is every received field except 'hash', sorted by key, as 'key=value' joined by newlines.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE_S = 24 * 3600


class AuthError(Exception):
    pass


def _secret(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()


def sign(fields: dict[str, str], bot_token: str) -> str:
    """Build a signed initData string (used by the tests; Telegram does this for real)."""
    from urllib.parse import urlencode
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    h = hmac.new(_secret(bot_token), check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": h})


def validate(init_data: str, bot_token: str | None, owner_id: str | int | None, *, now: float | None = None,
             max_age_s: int = MAX_AGE_S) -> dict:
    """The Telegram user dict if initData is genuine, fresh and from the bot's owner; else AuthError."""
    if not bot_token:
        raise AuthError("bot not set up")
    if not owner_id:
        raise AuthError("bot has no owner yet")
    if not init_data or len(init_data) > 8192:
        raise AuthError("open this from the Telegram bot")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise AuthError("bad initData") from None
    data = dict(pairs)
    if len(data) != len(pairs):
        raise AuthError("bad initData")
    got = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    want = hmac.new(_secret(bot_token), check.encode(), hashlib.sha256).hexdigest()
    if not got or not hmac.compare_digest(want, got):
        raise AuthError("bad signature")
    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        raise AuthError("bad auth_date") from None
    t = time.time() if now is None else now
    if auth_date <= 0 or t - auth_date > max_age_s or auth_date - t > 300:
        raise AuthError("expired: close and reopen the dashboard")
    try:
        user = json.loads(data.get("user") or "{}")
    except ValueError:
        raise AuthError("bad user") from None
    if str(user.get("id", "")) != str(owner_id):
        raise AuthError("not the owner")
    return user
