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
