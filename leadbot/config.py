"""Settings from environment variables (.env on the server). Secrets never live in code or logs."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


@dataclass
class Mailbox:
    address: str
    smtp_host: str
    smtp_port: int
    imap_host: str
    imap_port: int
    username: str
    password: str          # never logged
    kind: str              # "outreach" or "sales"

    def __repr__(self) -> str:  # keep secrets out of logs
        return f"Mailbox({self.address}, kind={self.kind})"


@dataclass
class Settings:
    data_dir: Path
    limits_path: Path
    tunable_path: Path
    seed_dir: Path
    dry_run: bool
    telegram_token: str | None
    telegram_owner_id: int | None
    companies_house_key: str | None
    brave_key: str | None
    places_key: str | None
    millionverifier_key: str | None
    hunter_key: str | None
    llm_provider: str | None        # "anthropic" or "openai"
    llm_key: str | None
    llm_model: str | None
    sales_mailbox: Mailbox | None
    outreach_mailboxes: list[Mailbox] = field(default_factory=list)
    allow_privacy_tickbox: bool | None = None   # Ray's one-time decision; None = ask (queue)
    test_inboxes: list[str] = field(default_factory=list)
    seed_inboxes: list[Mailbox] = field(default_factory=list)   # our own test inboxes for spam-placement checks
    # Fixflo job-ad leads (agent 5, 16 Dec; finder/portal_users.py): free official API keys; empty = off
    reed_key: str | None = None
    adzuna_app_id: str | None = None
    adzuna_app_key: str | None = None
    # B4 16 Dec: Mojeek Search API key (finder/mojeek.py). Empty = off; it also needs limits finder.mojeek.plan
    # 'business' (the plan whose terms allow keeping results). Ray has not signed up: the bot never signs up.
    mojeek_key: str | None = None

    def __repr__(self) -> str:
        return f"Settings(data_dir={self.data_dir}, dry_run={self.dry_run})"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "leadbot.sqlite3"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"


def _mailbox_from_env(prefix: str, kind: str) -> Mailbox | None:
    addr = _env(f"{prefix}_ADDRESS")
    pw = _env(f"{prefix}_PASSWORD")
    if not addr or not pw:
        return None
    return Mailbox(
        address=addr,
        smtp_host=_env(f"{prefix}_SMTP_HOST", "smtp.gmail.com"),
        smtp_port=int(_env(f"{prefix}_SMTP_PORT", "587")),
        imap_host=_env(f"{prefix}_IMAP_HOST", "imap.gmail.com"),
        imap_port=int(_env(f"{prefix}_IMAP_PORT", "993")),
        username=_env(f"{prefix}_USERNAME", addr),
        password=pw,
        kind=kind,
    )


def secrets_path(data_dir: Path) -> Path:
    return data_dir / "secrets.env"


def load_secrets_file(data_dir: Path) -> None:
    """Keys Ray saved on the settings page (data/secrets.env) override empty environment values."""
    p = secrets_path(data_dir)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            k = k.strip()
            if v != "":
                os.environ[k] = v      # Ray's latest saved choice wins


def load_settings() -> Settings:
    data_dir = Path(_env("LEADBOT_DATA_DIR", str(ROOT / "data" / "run")))
    data_dir.mkdir(parents=True, exist_ok=True)
    load_secrets_file(data_dir)
    outreach = []
    # OUTREACH_1_ADDRESS ... OUTREACH_20_ADDRESS (Infraforge SMTP/IMAP mailboxes)
    for i in range(1, 21):
        mb = _mailbox_from_env(f"OUTREACH_{i}", "outreach")
        if mb:
            outreach.append(mb)
    # SEED_1_ADDRESS ... SEED_5_ADDRESS: our own test inboxes (IMAP) used to see if mail lands in Inbox or Spam.
    seeds = []
    for i in range(1, 6):
        mb = _mailbox_from_env(f"SEED_{i}", "seed")
        if mb:
            seeds.append(mb)
    tick = _env("ALLOW_PRIVACY_TICKBOX")
    owner = _env("TELEGRAM_OWNER_ID")
    return Settings(
        data_dir=data_dir,
        limits_path=Path(_env("LEADBOT_LIMITS", str(ROOT / "config" / "limits.yaml"))),
        tunable_path=Path(_env("LEADBOT_TUNABLE", str(ROOT / "config" / "tunable.yaml"))),
        seed_dir=Path(_env("LEADBOT_SEED_DIR", str(ROOT / "data" / "seed"))),
        dry_run=_env("DRY_RUN", "1") != "0",     # safe default: dry run until explicitly turned off
        telegram_token=_env("TELEGRAM_TOKEN"),
        telegram_owner_id=int(owner) if owner else None,
        companies_house_key=_env("COMPANIES_HOUSE_KEY"),
        brave_key=_env("BRAVE_KEY"),
        places_key=_env("GOOGLE_PLACES_KEY"),
        millionverifier_key=_env("MILLIONVERIFIER_KEY"),
        hunter_key=_env("HUNTER_KEY"),
        llm_provider=_env("LLM_PROVIDER"),
        llm_key=_env("LLM_KEY"),
        llm_model=_env("LLM_MODEL"),
        sales_mailbox=_mailbox_from_env("SALES", "sales"),
        outreach_mailboxes=outreach,
        allow_privacy_tickbox=None if tick is None else tick.lower() in ("1", "yes", "true"),
        test_inboxes=[m.address for m in seeds] or
                     [x.strip() for x in (_env("TEST_INBOXES", "") or "").split(",") if x.strip()],
        seed_inboxes=seeds,
        reed_key=_env("REED_API_KEY"),
        adzuna_app_id=_env("ADZUNA_APP_ID"),
        adzuna_app_key=_env("ADZUNA_APP_KEY"),
        mojeek_key=_env("MOJEEK_KEY"),
    )
