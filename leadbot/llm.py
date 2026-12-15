"""Small provider-agnostic LLM client (Anthropic or OpenAI), JSON answers, cost logged to `spend`."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

# Rough USD per 1M tokens (input, output) for cost tracking only. Unknown models fall back to these.
DEFAULT_PRICES = {"anthropic": (1.0, 5.0), "openai": (0.25, 2.0)}


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, provider: str | None, key: str | None, model: str | None, db=None,
                 client: httpx.Client | None = None, monthly_cap_usd: float | None = None):
        self.monthly_cap_usd = monthly_cap_usd
        self.provider = (provider or "").lower() or None
        self.key = key
        self.model = model or ("claude-haiku-5-5" if self.provider == "anthropic" else None)
        self.db = db
        self.client = client or httpx.Client(timeout=60.0)
        self.last_stop = None

    @property
    def available(self) -> bool:
        return bool(self.provider and self.key and self.model)

    def complete(self, system: str, user: str, max_tokens: int = 600, purpose: str = "") -> str:
        if not self.available:
            raise LLMError("LLM not configured (LLM_PROVIDER, LLM_KEY, LLM_MODEL)")
        if self.monthly_cap_usd is not None and self.db is not None:
            from datetime import datetime, timezone
            month = datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")
            spent = self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?", (month,), 0.0)
            if spent >= self.monthly_cap_usd:
                raise LLMError("monthly AI cap reached")
        if self.provider == "anthropic":
            r = self.client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": self.model, "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": user}]},
            )
            if r.status_code != 200:
                raise LLMError(f"anthropic {r.status_code}")
            d = r.json()
            text = "".join(b.get("text", "") for b in d.get("content", []))
            self.last_stop = d.get("stop_reason")          # 'max_tokens' = the answer was cut off (INV3)
            usage = d.get("usage", {})
            tin, tout = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        elif self.provider == "openai":
            r = self.client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.key}"},
                json={"model": self.model, "max_completion_tokens": max_tokens,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            )
            if r.status_code != 200:
                raise LLMError(f"openai {r.status_code}")
            d = r.json()
            text = d["choices"][0]["message"]["content"] or ""
            self.last_stop = d["choices"][0].get("finish_reason")
            usage = d.get("usage", {})
            tin, tout = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        else:
            raise LLMError(f"unknown provider {self.provider}")
        if self.db is not None:
            pin, pout = DEFAULT_PRICES.get(self.provider, (1.0, 5.0))
            cost = (tin * pin + tout * pout) / 1_000_000
            self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('llm', ?, ?, ?)",
                            (tin + tout, cost, purpose))
        return text

    def json(self, system: str, user: str, max_tokens: int = 600, purpose: str = "") -> Any:
        text = self.complete(system + "\nAnswer with one JSON object only, no other text.", user, max_tokens, purpose)
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:                     # INV3 15 Dec: say why (cut off at max_tokens? prose instead of JSON?)
            stop = getattr(self, "last_stop", None)
            raise LLMError(f"no JSON in answer (stop={stop}, {len(text)} chars, max_tokens={max_tokens})")
        return json.loads(m.group(0))
