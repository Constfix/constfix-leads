"""INV3 15 Dec: 1,460 paid checker:fact answers in 9 h failed as 'no JSON in answer' (max_tokens=200 cut the JSON off
before its closing brace). llm.json now prefills '{' (Anthropic), strips ```json fences, takes the first balanced
object and says why when it can't; the fact prompt allows 500 tokens and quotes of at most 45 words (the start of a
longer sentence, still verified word for word against the site)."""
import json

import httpx
import pytest

from leadbot.checker import check as C
from leadbot.checker.site import Site, SitePage
from leadbot.llm import LLM, LLMError, first_json_object

LONG = ("Since 1998 Acme Block Management has looked after more than 140 residential blocks and 3,200 leasehold flats "
        "across Hackney, Islington, Haringey, Camden, Tower Hamlets and Westminster, working closely with residents' "
        "management companies, right to manage companies and freeholders to keep every building safe, compliant and "
        "well maintained all year round.")


def _client(answers, seen):
    """Anthropic-shaped fake: answers is a list of (status, text, stop_reason) returned in order."""
    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        status, text, stop = answers.pop(0)
        if status != 200:
            return httpx.Response(status, json={"error": {"type": "invalid_request_error"}})
        return httpx.Response(200, json={"content": [{"type": "text", "text": text}], "stop_reason": stop,
                                         "usage": {"input_tokens": 1000, "output_tokens": 40}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _llm(answers, seen):
    return LLM("anthropic", "k", "claude-haiku-5-5", client=_client(answers, seen))


def test_first_json_object():
    assert first_json_object('```json\n{"a": "x } y", "b": {"c": 1}}\n```') == '{"a": "x } y", "b": {"c": 1}}'
    assert first_json_object('Here you go: {"a": 1} and {"b": 2}') == '{"a": 1}'
    assert first_json_object('{"a": "he said \\"}\\" ok"} tail') == '{"a": "he said \\"}\\" ok"}'
    assert first_json_object('{"fact": "Acme manages 40 blocks", "quote": "We manage') is None   # cut off
    assert first_json_object("no json here") is None


def test_prefill_is_sent_and_joined_back():
    seen = []
    llm = _llm([(200, '"fact": "Acme manages 40 blocks"}', "end_turn")], seen)
    assert llm.json("sys", "user", max_tokens=500) == {"fact": "Acme manages 40 blocks"}
    assert seen[0]["messages"][-1] == {"role": "assistant", "content": "{"} and seen[0]["max_tokens"] == 500


def test_truncated_answer_is_a_clean_error_with_the_reason():
    seen = []
    llm = _llm([(200, '"fact": "Acme Block Management manages 140 blocks", "quote": "Since 1998 Acme', "max_tokens")],
               seen)
    with pytest.raises(LLMError) as e:
        llm.json("sys", "user", max_tokens=200)
    msg = str(e.value)
    assert msg.startswith("no JSON in answer (stop=max_tokens,") and "max_tokens=200" in msg
    assert "head='{\"fact\": \"Acme Block Management" in msg and len(msg) < 220


def test_fenced_answer_parses_without_prefill():
    seen = []
    llm = _llm([(400, "", None), (200, '```json\n{"segment": "core", "firm_type": "block manager"}\n```', "end_turn")],
               seen)
    assert llm.json("sys", "user") == {"segment": "core", "firm_type": "block manager"}
    assert seen[0]["messages"][-1]["role"] == "assistant" and len(seen[1]["messages"]) == 1   # retried without
    assert llm.prefill_ok is False
    seen.clear()
    llm.client = _client([(200, 'Sure! {"a": 1}', "end_turn")], seen)
    assert llm.json("sys", "user") == {"a": 1} and len(seen[0]["messages"]) == 1               # never prefilled again


def test_bad_json_is_an_llm_error_not_a_crash():
    seen = []
    llm = _llm([(200, '"a": tru}', "end_turn")], seen)
    with pytest.raises(LLMError, match=r"^bad JSON in answer \(JSONDecodeError; stop=end_turn"):
        llm.json("sys", "user")


def test_trim_quote_and_prefix_verification():
    page = SitePage(url="https://acmeblocks.co.uk/about", kind="about", text=f"About us. {LONG} Call us today.",
                    blocks=[LONG], body=LONG)
    site = Site(domain="acmeblocks.co.uk", pages=[page])
    q = C.trim_quote(LONG + " ...")
    assert len(q.split()) == C.QUOTE_MAX_WORDS and LONG.startswith(q)
    assert C._verify_quote(site, LONG, None) == page.url                 # whole long sentence: trimmed, still found
    assert C._verify_quote(site, " ".join(LONG.split()[:30]) + "…", None) == page.url   # the AI's own prefix
    assert C._verify_quote(site, "Since 1998 Acme Block Management has looked after 900 blocks", None) is None


def test_fact_uses_500_tokens_and_returns_the_trimmed_quote(ctx):
    page = SitePage(url="https://acmeblocks.co.uk/about", kind="about", text=f"About us. {LONG}", blocks=[LONG],
                    body=LONG)
    site = Site(domain="acmeblocks.co.uk", pages=[page])
    calls = []

    class FakeLLM:
        available = True

        def json(self, system, user, max_tokens=600, purpose=""):
            calls.append((max_tokens, system))
            return {"fact": "Acme Block Management looks after more than 140 residential blocks", "quote": LONG,
                    "url": page.url}

    ctx.llm = FakeLLM()
    out = C._fact(ctx, "Acme Block Management Ltd", site, ["Hackney"])
    assert out is not None and out[2] == page.url
    assert len(out[1].split()) == C.QUOTE_MAX_WORDS and LONG.startswith(out[1])
    assert calls[0][0] == 500 and "at most 45 words" in calls[0][1]


def test_fact_error_event_says_why(ctx):
    page = SitePage(url="https://acmeblocks.co.uk/about", kind="about", text="Nothing useful here at all today.",
                    blocks=["x"], body="x")
    site = Site(domain="acmeblocks.co.uk", pages=[page])

    class Cut:
        available = True

        def json(self, *a, **k):
            raise LLMError("no JSON in answer (stop=max_tokens, 812 chars, max_tokens=200, head='{\"fact\"')")

    ctx.llm = Cut()
    C._fact(ctx, "Acme Block Management Ltd", site, [])
    d = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='fact_llm_error' ORDER BY id DESC LIMIT 1"))
    assert d["error"] == "LLMError" and d["msg"].startswith("no JSON in answer (stop=max_tokens")


# ---------------------------------------------------------------- BLOCKB 16 Dec: empty answers at the token limit
def _raw_client(replies, seen):
    """replies: list of (status, json body) returned in order."""
    def handler(request):
        seen.append(json.loads(request.content))
        status, body = replies.pop(0)
        return httpx.Response(status, json=body)
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok(content, stop="end_turn", out=30):
    return 200, {"content": content, "stop_reason": stop, "usage": {"input_tokens": 1200, "output_tokens": out}}


def test_short_json_calls_ask_for_no_thinking():
    """Live 16 Dec: 246 segment answers in 24 h came back 'stop=max_tokens, 0 chars, max_tokens=250' - all 250 output
    tokens went on thinking, no text (paid, then asked again with 1,024). The request now asks for no thinking."""
    seen = []
    llm = LLM("anthropic", "k", "claude-haiku-5-5",
              client=_raw_client([_ok([{"type": "text", "text": '"segment": "core"}'}])], seen))
    assert llm.json("sys", "user", max_tokens=250) == {"segment": "core"}
    assert seen[0]["thinking"] == {"type": "disabled"}                    # old code: no such setting sent


def test_thinking_blocks_never_count_as_the_answer_and_are_named_in_the_error():
    seen = []
    llm = LLM("anthropic", "k", "claude-haiku-5-5", client=_raw_client(
        [_ok([{"type": "thinking", "thinking": 'maybe {"segment": "core"}', "signature": "x"}], "max_tokens", 250)],
        seen))
    llm.prefill_ok = False
    with pytest.raises(LLMError) as e:
        llm.json("sys", "user", max_tokens=250)
    assert "0 chars" in str(e.value) and "blocks=thinking" in str(e.value)


def test_a_refused_thinking_setting_is_dropped_for_good(ctx):
    """An API that refuses the setting: the prefill goes first (newer models refuse a prefilled turn), then the
    setting; from then on neither is sent, and the refusal is noted once (event llm_thinking_refused)."""
    seen = []
    refused = (400, {"type": "error", "error": {"type": "invalid_request_error",
                                                "message": "thinking.type: 'disabled' is not supported"}})
    llm = LLM("anthropic", "k", "claude-haiku-5-5", db=ctx.db, client=_raw_client(
        [refused, refused, _ok([{"type": "text", "text": '{"a": 1}'}]), _ok([{"type": "text", "text": '{"b": 2}'}])],
        seen))
    assert llm.json("sys", "user") == {"a": 1}
    assert "thinking" in seen[0] and seen[0]["messages"][-1]["role"] == "assistant"
    assert "thinking" in seen[1] and seen[1]["messages"][-1]["role"] == "user"
    assert "thinking" not in seen[2] and llm.thinking_off_ok is False and llm.prefill_ok is False
    assert llm.json("sys", "user") == {"b": 2} and "thinking" not in seen[3] and len(seen) == 4
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='llm_thinking_refused'"))
    assert ev["then"] == 200 and "not supported" in ev["api"]


def test_a_refused_prefill_keeps_the_no_thinking_setting():
    seen = []
    no_prefill = (400, {"type": "error", "error": {"type": "invalid_request_error",
                                                   "message": "This model does not support assistant message prefill"}})
    llm = LLM("anthropic", "k", "claude-haiku-5-5", client=_raw_client(
        [no_prefill, _ok([{"type": "text", "text": '{"a": 1}'}])], seen))
    assert llm.json("sys", "user") == {"a": 1}
    assert seen[1]["thinking"] == {"type": "disabled"} and llm.thinking_off_ok is True and llm.prefill_ok is False


def _thinker(seen):
    """Like the live model on 16 Dec: refuses a prefilled turn and, unless asked not to, thinks until max_tokens
    runs out with no text block (billed); asked for no thinking, it answers the JSON in ~30 tokens."""
    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if body["messages"][-1]["role"] == "assistant":
            return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error",
                                                                        "message": "prefill not supported"}})
        if body.get("thinking") != {"type": "disabled"}:
            return httpx.Response(200, json={
                "content": [{"type": "thinking", "thinking": "The firm looks after blocks... " * 40, "signature": "s"}],
                "stop_reason": "max_tokens", "usage": {"input_tokens": 1150, "output_tokens": body["max_tokens"]}})
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": '{"segment": "core", "firm_type": "block manager", '
                                                 '"repair_contractor": false}'}],
            "stop_reason": "end_turn", "usage": {"input_tokens": 1150, "output_tokens": 28}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_segment_ai_answers_on_the_first_paid_call(ctx):
    """Old code: 250 paid tokens of thinking, no text -> a 1,024-token retry that thinks again -> segment_llm_error
    and the firm retried later. Now one paid call answers, at well under the old cost."""
    seen = []
    ctx.llm = LLM("anthropic", "k", "claude-haiku-5-5", db=ctx.db, client=_thinker(seen))
    site = Site(domain="acme.test", domains={"acme.test"}, strong="acme block management")
    seg, ftype, _ = C._llm_segment(ctx, "Acme Ltd", site, 0, "acme.test", firm_id=7)
    assert (seg, ftype) == ("core", "block manager")
    paid = ctx.db.all("SELECT units, cost_usd FROM spend WHERE note='checker:segment'")
    assert len(paid) == 1 and paid[0]["cost_usd"] < (1150 + 250 * 5) / 1_000_000
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type IN ('segment_llm_retry', 'segment_llm_error')") == 0


def test_quote_ai_answers_on_the_first_paid_call(ctx):
    """Live 15 Dec 12:00-22:25 UTC (until quotes were switched off): 1,568 checker:fact calls, every one billed at
    the full output limit (avg 199-200 tokens) and failed 'LLMError' - the same thinking-eats-the-budget cause. With
    no thinking the quote call answers at once (if quotes are switched back on)."""
    page = SitePage(url="https://acmeblocks.co.uk/about", kind="about", text=LONG, blocks=[LONG], body=LONG)
    site = Site(domain="acmeblocks.co.uk", pages=[page])
    answer = json.dumps({"fact": "Acme Block Management looks after more than 140 residential blocks",
                         "quote": LONG, "url": page.url})

    def handler(request):
        body = json.loads(request.content)
        if body["messages"][-1]["role"] == "assistant":
            return httpx.Response(400, json={"type": "error", "error": {"message": "prefill not supported"}})
        if body.get("thinking") != {"type": "disabled"}:
            return httpx.Response(200, json={"content": [{"type": "thinking", "thinking": "..." * 50, "signature": "s"}],
                                             "stop_reason": "max_tokens",
                                             "usage": {"input_tokens": 2000, "output_tokens": body["max_tokens"]}})
        return httpx.Response(200, json={"content": [{"type": "text", "text": answer}], "stop_reason": "end_turn",
                                         "usage": {"input_tokens": 2000, "output_tokens": 90}})
    ctx.llm = LLM("anthropic", "k", "claude-haiku-5-5", db=ctx.db,
                  client=httpx.Client(transport=httpx.MockTransport(handler)))
    out = C._fact(ctx, "Acme Block Management Ltd", site, ["Hackney"])
    assert out is not None and out[2] == page.url
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='fact_llm_error'") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE note='checker:fact'") == 1


def test_another_400_never_switches_the_no_thinking_setting_off():
    """Review A6: a 400 that is not about thinking (one oversized prompt) fails that call only; the next call still
    asks for no thinking."""
    seen = []
    big = (400, {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long"}})
    llm = LLM("anthropic", "k", "claude-haiku-5-5", client=_raw_client(
        [big, big, _ok([{"type": "text", "text": '{"a": 1}'}])], seen))
    with pytest.raises(LLMError):
        llm.json("sys", "user")
    assert llm.thinking_off_ok is True and len(seen) == 2          # old code: a third try without it, off for good
    assert llm.json("sys", "user") == {"a": 1} and seen[-1]["thinking"] == {"type": "disabled"}
