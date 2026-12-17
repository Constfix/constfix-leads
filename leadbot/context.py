"""Context passed to every module: settings, db, limits, tunables, fetcher, llm, budget, notifier, clock."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from .budget import Budget
from .config import Settings, load_settings
from .db import DB
from .http import PoliteFetcher
from .limits import Limits, Tunables
from .llm import LLM

UK = ZoneInfo("Europe/London")


class Notifier:
    """Telegram (or test) notifier. The core's telegram_bot replaces `send` at runtime."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []

    def send(self, text: str, **kw) -> None:      # kw: buttons=[[("label", "callback_data")]]
        self.sent.append((text, kw))

    def alert(self, text: str, **kw) -> None:     # instant alerts (interested replies, complaints, stops)
        self.send("⚠️ " + text if not text.startswith("⚠️") else text, **kw)

    def send_file(self, path: str, caption: str = "") -> bool:   # a file to RAY's own chat (never to anyone else)
        self.sent.append((f"[file] {path}", {"file": path, "caption": caption}))
        return True

    def send_audio(self, path: str, caption: str = "") -> bool:  # VOICE-DESIGN: a sound file to RAY's own chat
        self.sent.append((f"[audio] {path}", {"audio": path, "caption": caption}))
        return True


@dataclass
class Context:
    settings: Settings
    db: DB
    limits: Limits
    tunables: Tunables
    fetcher: PoliteFetcher
    llm: LLM
    budget: Budget
    notifier: Notifier
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UK))   # UK local time; tests override

    @property
    def dry_run(self) -> bool:
        return self.settings.dry_run

    @property
    def paused(self) -> bool:
        return self.db.kv_get("paused") == "1"

    @property
    def forms_paused(self) -> bool:
        return self.db.kv_get("forms_paused") == "1"

    @property
    def emails_paused(self) -> bool:
        """IMP5: Ray's 'Pause cold emails' switch in the app's Settings (forms carry on)."""
        return self.db.kv_get("emails_paused") == "1"


def build_context(settings: Settings | None = None, notifier: Notifier | None = None) -> Context:
    s = settings or load_settings()
    db = DB(s.db_path)
    limits = Limits(s.limits_path)
    from . import appsettings, notify          # IMP5: Ray's Settings page overrides (whitelisted, audited)
    appsettings.ensure(db)
    notify.ensure(db)                            # the app's Messages (full text of every chat notification)
    limits.attach_overlay(lambda: appsettings.rows(db), appsettings.apply)
    tun = Tunables(db, s.tunable_path)
    llm = LLM(s.llm_provider, s.llm_key, s.llm_model, db=db,
              monthly_cap_usd=float(limits.get("llm", "monthly_cap_usd", default=5)))
    llm.cap_fn = lambda: float(limits.get("llm", "monthly_cap_usd", default=5))   # a change in Settings applies at once
    return Context(
        settings=s, db=db, limits=limits, tunables=tun,
        fetcher=PoliteFetcher(s.cache_dir),
        llm=llm,
        budget=Budget(db, limits),
        notifier=notifier or Notifier(),
    )
