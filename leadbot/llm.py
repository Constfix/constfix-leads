"""Small provider-agnostic LLM client (Anthropic or OpenAI), JSON answers, cost logged to `spend`."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

# Rough USD per 1M tokens (input, output) for cost tracking only. Unknown models fall back to these.
DEFAULT_PRICES = {"anthropic": (1.0, 5.0), "openai": (0.25, 2.0)}
# BRAIN 18 Dec (Ray 00:04 'change to the best model'): the bigger models are priced as they are, so the monthly AI cap
# and the robot day budget stay true (platform.claude.com pricing, 18 Dec 2026). Haiku keeps the conservative default.
# SARAH-TIMING 18 Dec (Anthropic, 'What's new in Claude Opus 5.5'): thinking can't be switched off on these models -
# thinking={'type': 'disabled'} gets a 400; adaptive thinking is always on, output_config.effort (low / medium / high /
# xhigh / max, default medium) sets its depth, and max_tokens caps thinking and text together. Never asked for no
# thinking (no wasted 400 round trip); a phone reply asks for low effort and leaves room (session.VoiceModel).
ALWAYS_THINKS = ("claude-opus-5-5",)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODEL_PRICES = {"claude-fable-5-2": (8.0, 40.0), "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}


def prices(provider: str | None, model: str | None) -> tuple[float, float]:
    """(input, output) USD per 1M tokens for this provider + model (cost tracking only)."""
    m = str(model or "")
    for k, v in MODEL_PRICES.items():
        if m == k or m.startswith(k):
            return v
    return DEFAULT_PRICES.get(provider or "", (1.0, 5.0))


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, provider: str | None, key: str | None, model: str | None, db=None,
                 client: httpx.Client | None = None, monthly_cap_usd: float | None = None):
        self.cap_fn = None            # IMP5: () -> the live cap (Ray's Settings page); set by build_context
        self.monthly_cap_usd = monthly_cap_usd
        self.provider = (provider or "").lower() or None
        self.key = key
        self.model = model or ("claude-haiku-5-5" if self.provider == "anthropic" else None)
        self.db = db
        self.client = client or httpx.Client(timeout=60.0)
        self.last_stop = None
        self.last_prefilled = False
        self.prefill_ok = True        # Anthropic assistant prefill '{' (switched off by itself if the API refuses it)
        # BLOCKB 16 Dec: live segment answers came back EMPTY at the token limit ('stop=max_tokens, 0 chars, max_tokens
        # =250': 14 of ~40 first calls after release 1521, 207 errors in the 24 h before it) and even good answers
        # used ~130-330 output tokens for a ~30-token JSON - the model thinks before answering and the thinking eats
        # the budget (no text block). Every call now asks for no thinking; an API that refuses the setting (HTTP 400
        # that stays after the prefill is dropped) is asked without it from then on (event llm_thinking_refused).
        self.thinking_off_ok = not self.always_thinks   # SARAH-TIMING: never 'disabled' to a model that refuses it
        self.thinking_off_why: str | None = None      # SARAH-TIMING: the API's reason when it can't be switched off
        self.last_blocks: list[str] = []
        self.prewarm_zero_ok = True       # LATENCY: max_tokens 0 cache pre-warm (else 1 token, if the API refuses 0)
        self.last_used: float | None = None   # LATENCY: monotonic time this client last finished a request
        self.last_stream: dict = {}

    @property
    def monthly_cap_usd(self) -> float | None:
        fn = self.__dict__.get("cap_fn")
        if fn is not None:
            try:
                return float(fn())
            except Exception:
                pass
        return self.__dict__.get("_cap")

    @monthly_cap_usd.setter
    def monthly_cap_usd(self, value: float | None) -> None:
        self.__dict__["_cap"] = value
        self.__dict__["cap_fn"] = None      # a fixed cap set in code wins over the live one

    @property
    def always_thinks(self) -> bool:
        """SARAH-TIMING: a model whose thinking can't be switched off (ALWAYS_THINKS)."""
        return any(str(self.model or "").startswith(m) for m in ALWAYS_THINKS)

    @property
    def available(self) -> bool:
        return bool(self.provider and self.key and self.model)

    def complete(self, system: str, user: str, max_tokens: int = 600, purpose: str = "",
                 prefill: str | None = None, spend_provider: str = "llm") -> str:
        """The model's answer. prefill (Anthropic only): the assistant turn starts with this text (e.g. '{'), and the
        returned text does NOT include it. If the API refuses a prefilled turn (HTTP 400), it's retried once without
        and prefill is switched off for this client."""
        if not self.available:
            raise LLMError("LLM not configured (LLM_PROVIDER, LLM_KEY, LLM_MODEL)")
        # CONV1: a caller with its own budget line (e.g. 'anthropic_lines', the AI opening line) checks its own cap
        if spend_provider == "llm" and self.monthly_cap_usd is not None and self.db is not None:
            from datetime import datetime, timezone
            month = datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")
            spent = self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?", (month,), 0.0)
            if spent >= self.monthly_cap_usd:
                raise LLMError("monthly AI cap reached")
        self.last_prefilled = False
        self.last_blocks = []
        if self.provider == "anthropic":
            use_prefill = bool(prefill) and self.prefill_ok
            msgs = [{"role": "user", "content": user}] + (
                [{"role": "assistant", "content": prefill}] if use_prefill else [])
            body = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": msgs}
            if self.thinking_off_ok:
                body["thinking"] = {"type": "disabled"}
            headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
            url = "https://api.anthropic.com/v1/messages"
            r = self.client.post(url, headers=headers, json=body)
            if r.status_code == 400 and use_prefill:      # a model that doesn't take a prefilled turn: never again
                self.prefill_ok, use_prefill = False, False
                body["messages"] = msgs[:1]
                r = self.client.post(url, headers=headers, json=body)
            if r.status_code == 400 and "thinking" in body and "thinking" in (r.text or "").lower():
                # still refused, and the API names the no-thinking setting: never again (review A6: any other 400 -
                # one oversized prompt - must not switch it off for the life of the process)
                self.thinking_off_ok = False
                body.pop("thinking")
                why = " ".join((r.text or "").split())[:200]
                r = self.client.post(url, headers=headers, json=body)
                self._note("llm_thinking_refused", {"model": self.model, "api": why, "then": r.status_code})
            if r.status_code != 200:
                raise LLMError(f"anthropic {r.status_code}")
            self.last_prefilled = use_prefill
            d = r.json()
            self.last_blocks = [str(b.get("type")) for b in d.get("content", [])]
            text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type", "text") == "text")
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
            pin, pout = prices(self.provider, self.model)
            cost = (tin * pin + tout * pout) / 1_000_000
            self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                            (spend_provider or "llm", tin + tout, cost, purpose))
        return text

    def _cap_check(self, spend_provider: str) -> None:
        if spend_provider == "llm" and self.monthly_cap_usd is not None and self.db is not None:
            from datetime import datetime, timezone
            month = datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")
            if self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?", (month,), 0.0) \
                    >= self.monthly_cap_usd:
                raise LLMError("monthly AI cap reached")

    @staticmethod
    def system_blocks(system, cache_system: bool):
        """The Anthropic `system` field. LATENCY 17 Dec: `system` may be a list of parts (a long part shared by every
        call, then the call's own tail): each part is its own cached block (a breakpoint each), so a new call reads
        the shared part from the cache and writes only its tail. A plain string: one block, as before."""
        parts = [p for p in (system if isinstance(system, (list, tuple)) else [system]) if p]
        if not cache_system:
            return "".join(parts)
        if len(parts) > 4:                               # the API takes at most 4 cache breakpoints
            parts = parts[:3] + ["".join(parts[3:])]
        return [{"type": "text", "text": p, "cache_control": {"type": "ephemeral"}} for p in parts]

    def prewarm(self, system, purpose: str = "", spend_provider: str = "llm", effort: str | None = None) -> dict | None:
        """LATENCY 17 Dec: Anthropic's cache pre-warm - the call's system prompt is read and cached (max_tokens 0: no
        answer written) while the phone rings, and the connection is open before the caller's first words. Returns
        the usage ({'cache_read', 'cache_write', 'input', 'ms'}) or None (not Anthropic / refused). Never raises."""
        if not self.available or self.provider != "anthropic":
            return None
        import time as _t
        try:
            self._cap_check(spend_provider)
            body = {"model": self.model, "max_tokens": 0 if self.prewarm_zero_ok else 1,
                    "system": self.system_blocks(system, True), "messages": [{"role": "user", "content": "warmup"}]}
            if self.thinking_off_ok:                     # the same thinking setting as the calls it warms
                body["thinking"] = {"type": "disabled"}
            elif effort in EFFORTS and self.always_thinks:
                body["output_config"] = {"effort": effort}
            headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
            t0 = _t.monotonic()
            r = self.client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
            if r.status_code == 400 and body["max_tokens"] == 0:     # a model / API without max_tokens 0: one token
                self.prewarm_zero_ok = False
                body["max_tokens"] = 1
                r = self.client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
            self.last_used = _t.monotonic()
            if r.status_code != 200:
                self._note("llm_prewarm_failed", {"status": r.status_code})
                return None
            u = (r.json() or {}).get("usage") or {}
            out = {"cache_read": int(u.get("cache_read_input_tokens") or 0),
                   "cache_write": int(u.get("cache_creation_input_tokens") or 0),
                   "input": int(u.get("input_tokens") or 0), "ms": round((_t.monotonic() - t0) * 1000)}
            if self.db is not None:
                tin = out["input"] + round(1.25 * out["cache_write"] + 0.1 * out["cache_read"])
                tout = int(u.get("output_tokens") or 0)
                pin, pout = prices(self.provider, self.model)
                self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                                (spend_provider or "llm", tin + tout, (tin * pin + tout * pout) / 1_000_000,
                                 purpose or "prewarm"))
            return out
        except Exception as e:                           # noqa: BLE001 - a warm-up never stops anything
            self._note("llm_prewarm_failed", {"error": type(e).__name__})
            return None

    def stream(self, system, user: str, max_tokens: int = 160, purpose: str = "",
               spend_provider: str = "llm", cache_system: bool = False, stats: dict | None = None,
               effort: str | None = None):
        """The model's answer as it is written: yields text pieces (B4 16 Dec, phone calls: the first sentence is
        spoken while the rest is still being written). Same cap check and spend record as complete() - the spend is
        written when the stream ends or is closed early (a caller who interrupts).
        LATENCY 17 Dec: `system` may be a list of parts (system_blocks); `stats` (a dict) gets this answer's timings:
        ttft_ms (request sent -> first words), idle_s (how long this client had been idle: a long idle means a new
        connection), cache_read / cache_write tokens."""
        import time as _t
        if not self.available:
            raise LLMError("LLM not configured (LLM_PROVIDER, LLM_KEY, LLM_MODEL)")
        self._cap_check(spend_provider)
        tin = tout = 0
        chars = 0
        st = stats if stats is not None else {}
        t0 = _t.monotonic()
        last = getattr(self, "last_used", None)
        st["idle_s"] = round(t0 - last, 1) if last is not None else None
        self.last_stream = st
        try:
            if self.provider == "anthropic":
                # STT-LATENCY 17 Dec: a phone call sends the same long system prompt every turn - cached by the API
                # after the first (faster first token, cheaper); a prompt under the model's minimum is simply not cached
                sys_block = self.system_blocks(system, cache_system)
                body = {"model": self.model, "max_tokens": max_tokens, "system": sys_block, "stream": True,
                        "messages": [{"role": "user", "content": user}]}
                if self.thinking_off_ok:
                    body["thinking"] = {"type": "disabled"}
                elif effort in EFFORTS and self.always_thinks:     # SARAH-TIMING: how much it thinks first
                    body["output_config"] = {"effort": effort}
                st["max_tokens"] = max_tokens
                headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01",
                           "content-type": "application/json"}
                for attempt in (0, 1):
                    with self.client.stream("POST", "https://api.anthropic.com/v1/messages", headers=headers,
                                            json=body) as r:
                        st.setdefault("headers_ms", round((_t.monotonic() - t0) * 1000))
                        if r.status_code == 400 and attempt == 0 and "thinking" in body:
                            text = r.read().decode("utf-8", "replace")
                            if "thinking" in text.lower():
                                self.thinking_off_ok = False
                                # SARAH-TIMING 18 Dec: why (the API's own words, cut short) - with thinking left on
                                # a 160-token phone reply can be eaten by the model's thinking (robot #310 #312)
                                self.thinking_off_why = " ".join(text.split())[:200]
                                self._note("llm_thinking_not_off", {"model": self.model,
                                                                    "why": self.thinking_off_why})
                                body.pop("thinking")
                                continue
                        if r.status_code != 200:
                            raise LLMError(f"anthropic {r.status_code}")
                        for line in r.iter_lines():
                            if not line.startswith("data:"):
                                continue
                            try:
                                ev = json.loads(line[5:].strip())
                            except ValueError:
                                continue
                            kind = ev.get("type")
                            if kind == "content_block_start" and str((ev.get("content_block") or {}).get(
                                    "type") or "").endswith("thinking"):
                                st["thinking"] = st.get("thinking", 0) + 1      # SARAH-TIMING: thinking blocks
                            elif kind == "content_block_delta" and (ev.get("delta") or {}).get("type") == \
                                    "thinking_delta":
                                st["thinking_chars"] = st.get("thinking_chars", 0) + len(
                                    (ev.get("delta") or {}).get("thinking") or "")
                            if kind == "message_start":
                                u = (ev.get("message") or {}).get("usage") or {}
                                # cache writes cost 1.25x, cache reads 0.1x of an input token (spend in input units)
                                tin = int(u.get("input_tokens", 0) or 0) + round(
                                    1.25 * (u.get("cache_creation_input_tokens") or 0)
                                    + 0.1 * (u.get("cache_read_input_tokens") or 0))
                                st["cache_read"] = int(u.get("cache_read_input_tokens") or 0)
                                st["cache_write"] = int(u.get("cache_creation_input_tokens") or 0)
                            elif kind == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                                piece = ev["delta"].get("text", "")
                                if piece and "ttft_ms" not in st:
                                    st["ttft_ms"] = round((_t.monotonic() - t0) * 1000)
                                chars += len(piece)
                                yield piece
                            elif kind == "message_delta":
                                tout = (ev.get("usage") or {}).get("output_tokens", tout)
                                self.last_stop = (ev.get("delta") or {}).get("stop_reason")
                                st["stop"] = self.last_stop             # SARAH-TIMING: per answer
                    break
            elif self.provider == "openai":
                body = {"model": self.model, "max_completion_tokens": max_tokens, "stream": True,
                        "stream_options": {"include_usage": True},
                        "messages": [{"role": "system", "content": self.system_blocks(system, False)},
                                     {"role": "user", "content": user}]}
                with self.client.stream("POST", "https://api.openai.com/v1/chat/completions",
                                        headers={"Authorization": f"Bearer {self.key}"}, json=body) as r:
                    if r.status_code != 200:
                        raise LLMError(f"openai {r.status_code}")
                    for line in r.iter_lines():
                        if not line.startswith("data:") or line.strip() == "data: [DONE]":
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        for ch in ev.get("choices") or []:
                            piece = (ch.get("delta") or {}).get("content") or ""
                            if piece:
                                if "ttft_ms" not in st:
                                    st["ttft_ms"] = round((_t.monotonic() - t0) * 1000)
                                chars += len(piece)
                                yield piece
                        if ev.get("usage"):
                            tin = ev["usage"].get("prompt_tokens", tin)
                            tout = ev["usage"].get("completion_tokens", tout)
            else:
                raise LLMError(f"unknown provider {self.provider}")
        finally:
            self.last_used = _t.monotonic()
            st["text_chars"] = chars                     # SARAH-TIMING: words actually written
            if self.db is not None and (tin or chars):
                pin, pout = prices(self.provider, self.model)
                tout = tout or chars // 4                # closed early: the words written so far
                self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                                (spend_provider or "llm", tin + tout, (tin * pin + tout * pout) / 1_000_000, purpose))

    def _note(self, kind: str, data: dict) -> None:
        if self.db is not None:
            try:
                self.db.log_event(kind, None, "llm", data)
            except Exception:                 # noqa: BLE001 - a note never stops the answer
                pass

    def json(self, system: str, user: str, max_tokens: int = 600, purpose: str = "") -> Any:
        """One JSON object from the model. INV3 15 Dec (1,460 paid fact calls failed with 'no JSON in answer'):
        Anthropic answers are prefilled with '{', ```json fences are stripped, the FIRST balanced {...} is taken
        (braces inside strings ignored), and a failure says why: stop reason (max_tokens = cut off), length, and the
        first 80 characters of the answer."""
        text = self.complete(system + "\nAnswer with one JSON object only, no other text.", user, max_tokens, purpose,
                             prefill="{")
        if getattr(self, "last_prefilled", False):
            text = "{" + text
        obj = first_json_object(text)
        if obj is None:
            raise LLMError(f"no JSON in answer ({_why(self, text, max_tokens)})")
        try:
            return json.loads(obj)
        except ValueError as e:
            raise LLMError(f"bad JSON in answer ({type(e).__name__}; {_why(self, text, max_tokens)})") from None


WEB_SEARCH_USD = 10 / 1000          # Anthropic web search: $10 per 1,000 searches, plus the tokens


def web_search(llm: "LLM", system: str, user: str, *, spend_provider: str, max_uses: int = 1,
               max_tokens: int = 400, purpose: str = "") -> dict:
    """BLOCKB 16 Dec: one Anthropic Messages call with the server web search tool (at most max_uses searches).
    -> {"text": the model's answer, "results": [{"url", "title"}] in the order the search returned them,
        "searches": searches run, "cost_usd": cost}. The result URLs come from the search tool's own result blocks,
    never from the model's text. Cost goes to `spend` under spend_provider (its own budget line: not 'llm', so the
    AI cap and the paid-data budget are not touched). Anthropic only; raises LLMError on any failure."""
    if not llm.available or llm.provider != "anthropic":
        raise LLMError("web search needs the Anthropic provider (LLM_PROVIDER=anthropic, LLM_KEY, LLM_MODEL)")
    body = {"model": llm.model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": int(max_uses)}]}
    if llm.thinking_off_ok:
        body["thinking"] = {"type": "disabled"}
    headers = {"x-api-key": llm.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    url = "https://api.anthropic.com/v1/messages"
    r = llm.client.post(url, headers=headers, json=body)
    if r.status_code == 400 and "thinking" in body and "thinking" in (r.text or "").lower():
        body.pop("thinking")
        r = llm.client.post(url, headers=headers, json=body)
    if r.status_code != 200:
        raise LLMError(f"anthropic web search {r.status_code}")
    d = r.json()
    results, text = [], []
    for b in d.get("content", []) or []:
        t = b.get("type")
        if t == "web_search_tool_result" and isinstance(b.get("content"), list):
            results += [{"url": str(x.get("url") or ""), "title": str(x.get("title") or "")}
                        for x in b["content"] if isinstance(x, dict) and x.get("type") == "web_search_result"]
        elif t == "text":
            text.append(b.get("text", ""))
    usage = d.get("usage", {}) or {}
    tin, tout = usage.get("input_tokens", 0) or 0, usage.get("output_tokens", 0) or 0
    searches = int(((usage.get("server_tool_use") or {}).get("web_search_requests")) or 0)
    pin, pout = prices("anthropic", getattr(llm, "model", None))
    cost = (tin * pin + tout * pout) / 1_000_000 + searches * WEB_SEARCH_USD
    if llm.db is not None:
        llm.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                       (spend_provider, max(1, searches), cost, purpose))
    return {"text": "".join(text), "results": results, "searches": searches, "cost_usd": cost}


def _why(llm, text: str, max_tokens: int) -> str:
    head = " ".join((text or "").split())[:80]
    blocks = [b for b in (getattr(llm, "last_blocks", None) or []) if b != "text"]
    return (f"stop={getattr(llm, 'last_stop', None)}, {len(text or '')} chars, max_tokens={max_tokens}, head={head!r}"
            + (f", blocks={','.join(blocks)}" if blocks else ""))


def first_json_object(text: str) -> str | None:
    """The first complete {...} in the text, after stripping ```json fences; braces inside JSON strings don't count.
    None when there is no '{' or the object never closes (an answer cut off at max_tokens)."""
    t = re.sub(r"```(?:json|JSON)?", "", text or "")
    start = t.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return t[start:i + 1]
        return None                   # the first object never closed: cut off (later '{' would be inside it)
    return None
