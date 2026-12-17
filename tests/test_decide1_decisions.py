"""DECIDE1 17 Dec: Ray answers the open decisions from Telegram (/decisions, or the morning digest's 'Answer
decisions' button). A tap only RECORDS the answer (kv + event 'decision_answered'): no setting, switch or tunable
changes - the lead applies answers in a release. Yes / No close a decision; Later keeps it open. Fake notifier only."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from leadbot import decisions as D
from leadbot import morning
from leadbot.telegram_bot import HELP, TelegramBot

UK = ZoneInfo("Europe/London")
NOW = datetime(2026, 12, 17, 9, 30, tzinfo=UK)


class _Post:
    def post(self, *a, **k):
        class R:
            status_code = 200

            def json(self):
                return {"ok": True}
        return R()


class FakeN:
    def __init__(self, db):
        self.db, self.sent, self.edits = db, [], []
        self.client, self.base = _Post(), "https://api.telegram.org/botX"

    @property
    def owner(self):
        v = self.db.kv_get("telegram_owner_id")
        return int(v) if v else None

    def send(self, text, **kw):
        self.sent.append((text, kw))
        return True

    def alert(self, text, **kw):
        self.sent.append((text, kw))

    def edit(self, chat_id, message_id, text):
        self.edits.append((chat_id, message_id, text))
        return True


def make(ctx):
    ctx.now = lambda: NOW
    n = FakeN(ctx.db)
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", "111")
    return TelegramBot(ctx, n, claim_code="x"), n


def tap(user, data, mid=55):
    return {"update_id": 2, "callback_query": {"id": "q1", "from": {"id": user}, "data": data,
                                               "message": {"message_id": mid, "chat": {"id": user}}}}


def msg(user, text):
    return {"update_id": 1, "message": {"text": text, "from": {"id": user}, "chat": {"id": user}}}


def snapshot(ctx):
    """Everything a tap must NOT change: kv (but decision:*), the tunables (live copy + table), fixflags."""
    from leadbot.checker import fixflags
    kv = {r["key"]: r["value"] for r in ctx.db.all("SELECT key, value FROM kv") if not r["key"].startswith("decision:")}
    tun = [tuple(r) for r in ctx.db.all("SELECT * FROM tunables")]
    return kv, json.dumps(ctx.tunables._data, sort_keys=True, default=str), tun, dict(fixflags.ON)


def test_seven_decisions_with_stable_ids_ico_included():
    ids = [d for d, _ in morning.OPEN_DECISIONS]
    assert len(ids) == len(set(ids)) == 9 and ids[-1] == "ico_searches"
    assert {"schools", "block_secretaries"} <= set(ids)          # SOURCES 17 Dec
    assert "400 Companies House searches" in dict(morning.OPEN_DECISIONS)["ico_searches"]
    for did in ids:                                    # button data fits Telegram's 64 bytes
        for _label, data in D.buttons_for(did)[0]:
            assert len(data.encode()) <= 64 and D.parse(data)[0] == did


def test_decisions_command_lists_each_open_decision_with_three_buttons(ctx):
    bot, n = make(ctx)
    bot.handle_update(msg(111, "/decisions"))
    items = [(t, kw) for t, kw in n.sent if t.startswith("🧭 ") and kw.get("buttons")]
    assert len(items) == len(morning.OPEN_DECISIONS)
    t, kw = items[0]
    assert t.startswith("🧭 1. Surveyors")
    assert [lbl for lbl, _ in kw["buttons"][0]] == ["✅ Yes", "❌ No", "⏸ Later"]
    assert any(f"{len(morning.OPEN_DECISIONS)} decisions waiting for you" in t for t, _ in n.sent)
    assert "/decisions" in HELP


def test_yes_is_recorded_edited_in_place_and_changes_nothing_else(ctx):
    bot, n = make(ctx)
    before = snapshot(ctx)
    bot.handle_update(tap(111, "dec:surveyors:y"))
    got = D.answer_of(ctx, "surveyors")
    assert got["answer"] == "yes" and got["at"].startswith("2026-12-17T09:30")
    ev = ctx.db.one("SELECT data FROM events WHERE type='decision_answered' ORDER BY id DESC")
    assert json.loads(ev["data"]) == {"id": "surveyors", "answer": "yes", "at": got["at"]}
    (chat, mid, text), = n.edits
    assert (chat, mid) == (111, 55) and "Your answer: ✅ Yes." in text
    assert "Noted - Claude will apply it in the next update." in text
    assert snapshot(ctx) == before                      # no setting / switch / tunable touched
    assert "surveyors" not in [d for d, _ in D.open_decisions(ctx)]


def test_later_keeps_it_open_and_no_closes_it(ctx):
    bot, n = make(ctx)
    bot.handle_update(tap(111, "dec:email_pace:l"))
    bot.handle_update(tap(111, "dec:prs_members:n"))
    still = [d for d, _ in D.open_decisions(ctx)]
    assert "email_pace" in still and "prs_members" not in still and len(still) == len(morning.OPEN_DECISIONS) - 1
    assert "I'll ask again" in n.edits[0][2] and "Noted - Claude will apply it" in n.edits[1][2]
    n.sent.clear()
    bot.handle_update(msg(111, "/decisions"))
    assert sum(1 for t, kw in n.sent if kw.get("buttons")) == len(morning.OPEN_DECISIONS) - 1


def test_only_ray_and_only_known_decisions(ctx):
    bot, n = make(ctx)
    bot.handle_update(tap(999, "dec:surveyors:y"))           # someone else: ignored
    assert D.answer_of(ctx, "surveyors") is None and not n.edits
    bot.handle_update(tap(111, "dec:retired_one:y"))          # a retired id: recorded nowhere
    assert ctx.db.kv_get("decision:retired_one") is None
    assert n.edits[-1][2] == "That decision isn't open any more."
    bot.handle_update(tap(111, "dec:surveyors:x"))           # an unknown answer
    assert D.answer_of(ctx, "surveyors") is None


def test_edit_refused_falls_back_to_a_new_message(ctx):
    bot, n = make(ctx)
    n.edit = lambda *a: False
    bot.handle_update(tap(111, "dec:quote_forms:n"))
    assert any("Your answer: ❌ No." in t for t, _ in n.sent)


def test_digest_lists_only_open_decisions_and_carries_the_button(ctx):
    bot, n = make(ctx)
    D.record(ctx, "surveyors", "no")
    text = morning.render(ctx)
    assert "Surveyors:" not in text and "ICO searches" in text and "/decisions" in text
    ctx.now = lambda: datetime(2026, 12, 17, 5, 30, tzinfo=UK)        # 09:30 Tbilisi (config: 09:00 Asia/Tbilisi)
    assert morning.run(ctx)
    t, kw = n.sent[-1]
    assert kw["buttons"] == [[D.LIST_BUTTON]] and kw["quick"] == [D.LIST_BUTTON] and kw["kind"] == "morning"


def test_digest_button_opens_the_list(ctx):
    bot, n = make(ctx)
    bot.handle_update(tap(111, "dec_list"))
    assert sum(1 for t, kw in n.sent if kw.get("buttons")) == len(morning.OPEN_DECISIONS)


def test_edit_payload_drops_the_buttons(ctx):
    from leadbot.telegram_bot import TelegramNotifier
    calls = []

    class C:
        def post(self, url, json=None, **k):
            calls.append((url, json))
            return _Post().post()
    tn = TelegramNotifier("T0KEN", ctx.db, client=C())
    assert tn.edit(111, 55, "x")
    url, payload = calls[0]
    assert url.endswith("/editMessageText") and payload["reply_markup"] == {"inline_keyboard": []}
    assert tn.edit(None, 55, "x") is False
