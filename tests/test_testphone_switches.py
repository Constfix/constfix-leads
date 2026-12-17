"""TESTPHONE-SWITCHES 18 Dec (Ray's call #23): a 'robot' switch covers robot calls AND Ray's own test phone - never a
firm on a call list."""
from leadbot.voice import consent, loopback
from leadbot.voice.session import CallSession


def _obj(token, row):
    o = CallSession.__new__(CallSession)
    o.call = {"token": token}
    o.row = row
    return o


def test_rays_own_test_phone_gets_robot_switches(monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995 555 000 111")
    row = {"line": "test", "number": consent.norm_any_number("+995 555 000 111")}
    assert _obj("tok-real-1", row)._robot_or_test() is True


def test_a_firm_never_gets_robot_switches(monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995 555 000 111")
    firm = {"line": "main", "number": consent.norm_any_number("+44 20 7946 0000")}
    assert _obj("tok-real-2", firm)._robot_or_test() is False
    assert _obj("tok-real-3", None)._robot_or_test() is False


def test_robot_calls_still_get_them():
    assert _obj(loopback.TOKEN_PREFIX + "x1", None)._robot_or_test() is True
