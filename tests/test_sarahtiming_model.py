"""SARAH-TIMING 18 Dec (robot calls #310 #312 #314, 20:16-20:25 UTC: the voice-agent restarted itself in place and
read voice.model claude-opus-5-5): time to first words ~2 s (Haiku ~0.7 s) and 15 replies 'The team will confirm that
for you.' - the model thought before writing and the thinking ate the 160-token phone reply: 'Cheers, we'd like', or
'Right.' and nothing. Now: each answer's stop reason and thinking are recorded; once a reply is cut at max_tokens after
thinking, voice.model_backup (Haiku) answers the rest of the call, and a turn the model left empty is answered by it
at once; robot calls can try a model on their own (voice.loopback.sarah_model). Fake API data only."""
import json
from types import SimpleNamespace as NS

from leadbot.llm import LLM
from leadbot.voice import loopback, session


class Resp:
    def __init__(self, status, lines=(), body=b""):
        self.status_code, self._lines, self._body = status, list(lines), body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        return iter(self._lines)

    def read(self):
        return self._body


class Client:
    """httpx stand-in: answers each stream() call from `answers` in turn; keeps the request bodies."""

    def __init__(self, answers):
        self.answers, self.bodies = list(answers), []

    def stream(self, method, url, headers=None, json=None):
        self.bodies.append(dict(json or {}))
        return self.answers.pop(0)


def sse(*events):
    return [f"data: {json.dumps(e)}" for e in events]


def thinking_then_cut(text="Cheers, we'd like"):
    """Opus with its thinking on: a thinking block, a few words, then max_tokens."""
    return Resp(200, sse({"type": "message_start", "message": {"usage": {"input_tokens": 900}}},
                         {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
                         {"type": "content_block_delta", "index": 0,
                          "delta": {"type": "thinking_delta", "thinking": "They asked what we do. " * 20}},
                         {"type": "content_block_start", "index": 1, "content_block": {"type": "text"}},
                         {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text}},
                         {"type": "message_delta", "delta": {"stop_reason": "max_tokens"},
                          "usage": {"output_tokens": 160}}))


def plain(text):
    return Resp(200, sse({"type": "message_start", "message": {"usage": {"input_tokens": 900}}},
                         {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                         {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                          "usage": {"output_tokens": 12}}))


def llm(model, answers):
    return LLM("anthropic", "test-key-not-real", model, client=Client(answers))


def test_the_stream_records_thinking_and_why_it_stopped():
    m = llm("claude-opus-5-5", [thinking_then_cut()])
    st = {}
    assert "".join(m.stream("sys", "user", stats=st)) == "Cheers, we'd like"
    assert st["thinking"] == 1 and st["thinking_chars"] > 100 and st["stop"] == "max_tokens"
    assert st["text_chars"] == len("Cheers, we'd like")


def test_a_refused_thinking_off_keeps_the_apis_reason():
    refused = Resp(400, body=b'{"error": {"message": "thinking.type.disabled is not supported for this model"}}')
    m = llm("claude-sonnet-5-5", [refused, plain("Sure.")])                    # a model not known to refuse it
    assert "".join(m.stream("sys", "user", stats={})) == "Sure."
    assert m.thinking_off_ok is False and "not supported" in m.thinking_off_why
    assert "thinking" in m.client.bodies[0] and "thinking" not in m.client.bodies[1]


def test_robot_310_a_reply_cut_by_thinking_hands_the_rest_of_the_call_to_the_backup():
    main = llm("claude-opus-5-5", [thinking_then_cut(), plain("This one is never asked.")])
    backup = llm("claude-haiku-5-5", [plain("We do repairs and maintenance across London.")])
    vm = session.VoiceModel(main, backup=backup)
    assert "".join(vm("sys", "What's this about?")) == "Cheers, we'd like"     # the cut reply (as it came)
    assert vm.switched and "max_tokens" in vm.switched
    assert "".join(vm("sys", "Okay, go on.")) == "We do repairs and maintenance across London."
    assert vm.stats[1].get("backup") == 1 and len(main.client.answers) == 1    # the main model was not asked again


def test_an_empty_answer_is_given_by_the_backup_at_once():
    empty = Resp(200, sse({"type": "message_start", "message": {"usage": {"input_tokens": 900}}},
                          {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 0}}))
    vm = session.VoiceModel(llm("claude-opus-5-5", [empty]), backup=llm("claude-haiku-5-5", [plain("Got it.")]))
    assert "".join(vm("sys", "Hello?")) == "Got it."
    assert vm.switched is None                            # one empty turn: the call's model stays


def test_without_a_backup_nothing_changes():
    vm = session.VoiceModel(llm("claude-opus-5-5", [thinking_then_cut()]))
    assert "".join(vm("sys", "x")) == "Cheers, we'd like" and vm.switched is None


def test_the_metrics_show_thinking_cut_replies_and_backup_turns():
    s = NS(llm=NS(stats=[{"ttft_ms": 2100, "thinking": 1, "stop": "max_tokens"}, {"ttft_ms": 600, "backup": 1}]),
           ahead_counts={"started": 0}, ahead_miss={}, first_turn={}, call_id=-1)
    m = session.CallSession.model_metrics(s)
    assert m["llm_thinking"] == 1 and m["llm_cut_max_tokens"] == 1 and m["llm_backup_turns"] == 1


def _ctx(voice):
    lim = NS(get=lambda *keys, default=None: _get(voice, keys, default))
    return NS(llm=None, limits=lim, settings=NS(llm_provider="anthropic", llm_key="k"), db=None)


def _get(voice, keys, default):
    v = {"voice": voice}
    for k in keys:
        if not isinstance(v, dict) or k not in v:
            return default
        v = v[k]
    return v


def test_robot_calls_can_try_a_model_of_their_own_and_real_calls_keep_theirs():
    ctx = _ctx({"model": "claude-haiku-5-5", "loopback": {"sarah_model": "claude-opus-5-5"}})
    robot = loopback.sarah_llm(ctx, 7)
    real = session.make_llm(ctx)
    assert robot.llm.model == "claude-opus-5-5" and robot.backup.model == "claude-haiku-5-5"
    assert real.llm.model == "claude-haiku-5-5" and real.backup is None        # Haiku needs no backup
    ctx2 = _ctx({"model": "claude-haiku-5-5", "loopback": {}})
    assert loopback.sarah_llm(ctx2, 8).llm.model == "claude-haiku-5-5"         # unset: exactly as real calls
    ctx3 = _ctx({"model": "claude-opus-5-5", "model_backup": "off"})
    assert session.make_llm(ctx3).backup is None                                # switched off


# ---------------------------------------------------------------- Opus 5.5: thinking always on (Anthropic's docs)
def test_opus_is_never_asked_for_no_thinking_and_a_phone_reply_gets_low_effort_and_room():
    m = llm("claude-opus-5-5", [plain("Lovely, who looks after repairs?")])
    assert m.always_thinks and m.thinking_off_ok is False
    vm = session.VoiceModel(m, backup=llm("claude-haiku-5-5", []))
    st = {}
    assert "".join(vm("sys", "Yes, go on.", stats=st)) == "Lovely, who looks after repairs?"
    body = m.client.bodies[0]
    assert "thinking" not in body and body["output_config"] == {"effort": "low"} and body["max_tokens"] == 1024
    assert st["max_tokens"] == 1024 and st["stop"] == "end_turn" and st.get("ttft_ms") is not None


def test_haiku_keeps_no_thinking_and_the_short_reply_cap():
    h = llm("claude-haiku-5-5", [plain("Sure.")])
    assert not h.always_thinks
    "".join(session.VoiceModel(h)("sys", "x"))
    body = h.client.bodies[0]
    assert body["thinking"] == {"type": "disabled"} and "output_config" not in body and body["max_tokens"] == 160


def test_a_reply_cut_at_max_tokens_with_no_text_switches_the_call_to_the_backup():
    cut = Resp(200, sse({"type": "message_start", "message": {"usage": {"input_tokens": 900}}},
                        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"},
                         "usage": {"output_tokens": 1024}}))
    vm = session.VoiceModel(llm("claude-opus-5-5", [cut]),
                            backup=llm("claude-haiku-5-5", [plain("Got it."), plain("Who looks after it?")]))
    assert "".join(vm("sys", "Hello?")) == "Got it."                          # the backup answers this turn ...
    assert vm.switched and "".join(vm("sys", "Me.")) == "Who looks after it?"   # ... and the rest of the call


def test_the_limits_set_effort_and_room():
    ctx = _ctx({"model": "claude-opus-5-5", "model_effort": "medium", "model_max_tokens": 2048})
    vm = session.make_llm(ctx)
    assert vm.effort == "medium" and vm.think_max_tokens == 2048
    bad = session.make_llm(_ctx({"model": "claude-opus-5-5", "model_effort": "silly", "model_max_tokens": 5}))
    assert bad.effort == "low" and bad.think_max_tokens == 160
