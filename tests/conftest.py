import os, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DRY_RUN", "1")
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            monkeypatch.delenv(k, raising=False)
    from leadbot.context import build_context
    c = build_context()
    from leadbot.importer import import_seed
    import_seed(c.db, c.settings.seed_dir)
    return c
