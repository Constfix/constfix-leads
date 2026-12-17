"""LIVE 17 Dec (voicefix2): why the voice-agent crash-looped and two releases rolled back.

1) voice-agent: the default transport 'pipecat_asterisk:AsteriskWebSocketServerTransport' does not exist. The PyPI
   package pipecat-asterisk exports AsteriskWebsocketTransport - one transport per Asterisk connection, built from the
   server's WebSocket, with no server of its own. The agent now tries that name first and serves Asterisk's WebSocket
   itself (path /asterisk, subprotocol 'media', token / amd from the query), and copes with Pipecat 1.x names
   (PipelineWorker / WorkerRunner, VADProcessor, PipelineParams without allow_interruptions).
2) updater: release 0151 changed nothing in the bot's image, so compose kept the old container, whose restart count
   (3 - Ray saved keys in the app; the bot exits on purpose to load them) failed the health check; 0210, re-tried after
   a reboot mid-switch, found its image already running and got no new 'started' event. The bot container is now
   always re-created on a switch, and the rollback image is the deployed release's own image.
Nothing here needs Pipecat, Asterisk or Docker."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from leadbot.voice import agent

ROOT = Path(__file__).resolve().parents[1]


def _load_updater():
    spec = importlib.util.spec_from_file_location("upd_vf2", ROOT / "deploy" / "updater" / "updater.py")
    sys.path.insert(0, str(ROOT / "deploy" / "updater"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 1) the transport name and our server
def test_the_real_package_class_is_tried_first(monkeypatch):
    mod = types.ModuleType("pipecat_asterisk")

    class AsteriskWebsocketTransport:
        def __init__(self, websocket=None):
            self.ws = websocket
    mod.AsteriskWebsocketTransport = AsteriskWebsocketTransport
    monkeypatch.setitem(sys.modules, "pipecat_asterisk", mod)
    assert agent.TRANSPORT_CANDIDATES[0] == "pipecat_asterisk:AsteriskWebsocketTransport"
    path, cls = agent.resolve_transport(None)
    assert cls is AsteriskWebsocketTransport and path == "pipecat_asterisk:AsteriskWebsocketTransport"


def test_call_params_from_asterisks_query_are_short_and_plain():
    assert agent.call_params({"token": "abc_123-XY", "amd": "machine"}) == {"token": "abc_123-XY", "amd": "MACHINE"}
    assert agent.call_params({}) == {"token": None, "amd": None}
    got = agent.call_params({"token": "a b<script>;+447700900123" * 5, "amd": "HUMAN!!"})
    assert len(got["token"]) <= 64 and "<" not in got["token"] and got["amd"] == "HUMAN"


def test_the_media_subprotocol_is_answered_only_when_asked():
    assert agent.pick_subprotocol("media") == "media"
    assert agent.pick_subprotocol("foo, media") == "media"
    assert agent.pick_subprotocol(None) is None and agent.pick_subprotocol("chat") is None


def test_path_and_subprotocol_match_asterisks_config():
    conf = (ROOT / "deploy/voice/asterisk/websocket_client.conf").read_text()
    assert f"uri=ws://127.0.0.1:18765{agent.ASTERISK_PATH}" in conf
    assert f"protocols={agent.ASTERISK_SUBPROTOCOL}" in conf
    assert "c(slin16)" in (ROOT / "deploy/voice/asterisk/extensions.conf").read_text() and agent.AUDIO_RATE == 16000
    dockerfile = (ROOT / "deploy/voice/Dockerfile.agent").read_text()
    for pkg in ("pipecat-asterisk", "fastapi", "uvicorn"):
        assert pkg in dockerfile


def test_a_transport_with_its_own_server_is_still_served_by_it():
    import asyncio
    seen = {}

    class ServerStyle:
        @classmethod
        async def serve(cls, on_call, host, port, **kw):
            seen.update(host=host, port=port, kw=kw)
    asyncio.run(agent.serve_asterisk(ServerStyle, lambda *a: None, "127.0.0.1", 18765, vad_analyzer="v"))
    assert seen == {"host": "127.0.0.1", "port": 18765, "kw": {"vad_analyzer": "v"}}


def test_our_server_builds_one_transport_per_connection():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    calls = []

    class PerConnection:
        def __init__(self, websocket=None):
            self.websocket = websocket

    async def on_call(transport, params):
        calls.append((type(transport).__name__, params))
        await transport.websocket.close()
    client = TestClient(agent.asterisk_app(PerConnection, on_call))
    with client.websocket_connect("/asterisk?token=tok1&amd=HUMAN", subprotocols=["media"]) as ws:
        assert ws.accepted_subprotocol == "media"
    assert calls == [("PerConnection", {"token": "tok1", "amd": "HUMAN"})]


# ---------------------------------------------------------------- Pipecat 1.x names
def test_params_drop_names_this_pipecat_no_longer_takes():
    class NewParams:                                   # Pipecat 1.x: no allow_interruptions
        def __init__(self, audio_in_sample_rate=0, audio_out_sample_rate=0):
            self.kw = (audio_in_sample_rate, audio_out_sample_rate)

    class OldParams:
        def __init__(self, allow_interruptions=False, audio_in_sample_rate=0, audio_out_sample_rate=0):
            self.kw = (allow_interruptions, audio_in_sample_rate, audio_out_sample_rate)
    cfg = {}
    assert agent.task_params(cfg, NewParams).kw == (16000, 16000)
    assert agent.task_params(cfg, OldParams).kw[1:] == (16000, 16000)

    class Loose:
        def __init__(self, **kw):
            self.kw = kw
    assert "audio_in_sample_rate" in agent.task_params(cfg, Loose).kw


def test_runtime_prefers_the_new_worker_names_and_falls_back(monkeypatch):
    def mods(**names):
        for full, attrs in names.items():
            m = types.ModuleType(full)
            for a in attrs:
                setattr(m, a, type(a, (), {}))
            monkeypatch.setitem(sys.modules, full, m)
    for name in ("pipecat", "pipecat.pipeline", "pipecat.workers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    mods(**{"pipecat.pipeline.task": ("PipelineTask", "PipelineParams"),
            "pipecat.pipeline.runner": ("PipelineRunner",)})
    monkeypatch.delitem(sys.modules, "pipecat.pipeline.worker", raising=False)
    monkeypatch.delitem(sys.modules, "pipecat.workers.runner", raising=False)
    w, r, p = agent.pipeline_runtime()
    assert (w.__name__, r.__name__, p.__name__) == ("PipelineTask", "PipelineRunner", "PipelineParams")
    mods(**{"pipecat.pipeline.worker": ("PipelineWorker", "PipelineParams"),
            "pipecat.workers.runner": ("WorkerRunner",)})
    w, r, p = agent.pipeline_runtime()
    assert (w.__name__, r.__name__) == ("PipelineWorker", "WorkerRunner")

    class NoSigint:
        def __init__(self):
            pass

    class Sigint:
        def __init__(self, handle_sigint=True):
            self.h = handle_sigint
    assert isinstance(agent.make_runner(NoSigint), NoSigint) and agent.make_runner(Sigint).h is False


def test_selftest_names_the_installed_transport_and_server_packages():
    joined = " ".join(agent.selftest())
    for name in ("pipecat_asterisk:AsteriskWebsocketTransport", "fastapi:FastAPI", "uvicorn:Server",
                 "pipecat.pipeline.worker:PipelineWorker", "pipecat.processors.audio.vad_processor:VADProcessor"):
        assert name in joined


# ---------------------------------------------------------------- 2) the updater
class Runner:
    def __init__(self, inspect_ok=True):
        self.calls, self.inspect_ok = [], inspect_ok

    def run(self, argv, **kw):
        self.calls.append(argv)

        class P:
            returncode = 0 if (self.inspect_ok or argv[:3] != ["docker", "image", "inspect"]) else 1
            stdout = b""
        return P()

    def out(self, argv, **kw):
        self.calls.append(argv)
        return ""


def _updater(tmp_path, runner):
    upd = _load_updater()
    app = tmp_path / "app"
    (app / "data-run").mkdir(parents=True)
    cfg = dict(upd.DEFAULTS, UPDATER_APP_DIR=str(app), UPDATER_STATE_DIR=str(tmp_path / "state"),
               UPDATER_SRC_DIR=str(tmp_path / "src"), UPDATER_DIAG_DIR=str(tmp_path / "diag"), UPDATER_PROFILES="")
    return upd.Updater(cfg, runner=runner, sleep=lambda s: None)


def test_a_switch_always_recreates_the_bot_container_first(tmp_path):
    r = Runner()
    u = _updater(tmp_path, r)
    u.up()
    ups = [c for c in r.calls if "up" in c]
    assert ups[0][-6:] == ["up", "-d", "--no-build", "--no-deps", "--force-recreate", "leadbot"]
    assert ups[1][-3:] == ["up", "-d", "--no-build"] and len(ups) == 2


def test_rollback_is_the_deployed_releases_own_image(tmp_path):
    u = _updater(tmp_path, Runner())
    u.st["deployed"] = "release-20261217-0124"
    assert u.rollback_source() == f"{u.image}:release-20261217-0124"
    u2 = _updater(tmp_path / "b", Runner(inspect_ok=False))       # that image is gone -> :latest, as before
    u2.st["deployed"] = "release-20261217-0124"
    assert u2.rollback_source() == f"{u2.image}:latest"
    u3 = _updater(tmp_path / "c", Runner())
    u3.st["deployed"] = None
    assert u3.rollback_source() == f"{u3.image}:latest"


# ---------------------------------------------------------------- VF3 17 Dec (live: agent up; Asterisk side + timing)
def test_asterisk_dials_the_agent_with_a_per_call_connection_and_comma_separated_params():
    conf = (ROOT / "deploy/voice/asterisk/websocket_client.conf").read_text()
    assert "connection_type=per_call_config" in conf          # chan_websocket supports only per-call connections
    dial = next(ln for ln in (ROOT / "deploy/voice/asterisk/extensions.conf").read_text().splitlines()
                if "Dial(WebSocket/" in ln and not ln.lstrip().startswith(";"))
    assert "v(token=${CALL_TOKEN},amd=${AMDSTATUS},amdwhy=${AMDCAUSE})" in dial and "&" not in dial   # '&' splits Dial
    assert agent.call_params({"token": "tok1", "amd": "HUMAN"}) == {"token": "tok1", "amd": "HUMAN"}


def test_media_start_is_recognised_and_signalled_once():
    class F:
        def __init__(self, message):
            self.message = message
    assert agent.is_media_start(F({"event": "MEDIA_START", "format": "slin16", "ptime": 20}))
    assert not agent.is_media_start(F({"event": "STATUS"})) and not agent.is_media_start(F("MEDIA_START"))
    assert not agent.is_media_start(object())
    b = agent.TurnBridge.__new__(agent.TurnBridge)            # only the media flag / callback are exercised
    b.media_on, hits = False, []
    b.on_media = lambda: hits.append(1)
    b.media_started()
    b.media_started()
    assert b.media_on and hits == [1]


def test_workers_are_added_before_run_on_new_pipecat_and_passed_to_run_on_old():
    import asyncio
    seen = []

    class New:
        async def add_workers(self, *w):
            seen.append(("add", w))

        async def run(self, worker=None):
            seen.append(("run", worker))

    class Old:
        async def run(self, worker):
            seen.append(("old", worker))
    asyncio.run(agent.run_worker(New(), "w"))
    asyncio.run(agent.run_worker(Old(), "w"))
    assert seen == [("add", ("w",)), ("run", None), ("old", "w")]
