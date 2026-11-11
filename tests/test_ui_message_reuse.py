import asyncio
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageReplyMarkup

import bot.wizard as wizard


class FakeMessage:
    def __init__(self, chat_id, message_id):
        self.chat = SimpleNamespace(id=chat_id)
        self.message_id = message_id
        self.text = "Menu"
        self.edits = []
        self.markup_edits = []
        self.sends = []
        self.markup_error = None

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        return self

    async def edit_reply_markup(self, reply_markup):
        self.markup_edits.append(reply_markup)
        if self.markup_error:
            raise self.markup_error
        return self

    async def answer(self, text, **kwargs):
        self.sends.append((text, kwargs))
        return FakeMessage(self.chat.id, self.message_id + 1)


def test_search_start_replaces_clicked_confirmation_even_after_other_bot_message(monkeypatch):
    current = FakeMessage(606, 30)
    wizard.LAST_BOT_MESSAGE_IDS[606] = 35
    events = []
    class State:
        async def get_data(self):
            return {"tags": ["chosen"], "filters": {"sources": ["civitai_red"]}}
        async def set_state(self, value):
            events.append(value)
    async def answer():
        pass
    async def search(*args, **kwargs):
        assert current.edits
        assert current.edits[-1][1].get("reply_markup", "missing") is None
        events.append("search")
    monkeypatch.setattr(wizard, "run_search", search)
    cb = SimpleNamespace(message=current, from_user=SimpleNamespace(id=606), answer=answer)
    asyncio.run(wizard.confirm_search(cb, State()))
    assert current.sends == []
    assert len(current.edits) == 1
    assert events[-1] == "search"


@pytest.mark.parametrize("export_id", ["accepted-export", None])
def test_full_export_removes_controls_only_when_job_is_accepted(monkeypatch, export_id):
    current = FakeMessage(707, 40)
    class State:
        async def get_data(self):
            return {"filters": {"sources": ["civitai_red"], "tags": ["chosen"]}}
    async def start(*args, **kwargs):
        return export_id
    monkeypatch.setattr(wizard, "start_full_export", start)
    monkeypatch.setattr(wizard, "USER_PREFERENCES", SimpleNamespace(load=lambda uid: {"show_previous_results": True}))
    cb = SimpleNamespace(message=current, from_user=SimpleNamespace(id=707))
    asyncio.run(wizard.start_full_export_from_confirmation(cb, State()))
    assert current.sends == []
    if export_id:
        assert len(current.edits) == 1
        assert current.edits[0][1]["reply_markup"] is None
        assert "Полная выгрузка запущена" in current.edits[0][0]
        assert "chosen" in current.edits[0][0]
    else:
        assert current.edits == []


def test_control_flow_edits_latest_bot_message_then_sends_from_stale_button():
    wizard.LAST_BOT_MESSAGE_IDS.clear()
    current = FakeMessage(101, 7)
    wizard.LAST_BOT_MESSAGE_IDS[101] = 7

    result = asyncio.run(wizard.show_control_message(current, "Settings", reply_markup="buttons"))

    assert result is current
    assert current.edits == [("Settings", {"reply_markup": "buttons"})]
    assert current.sends == []

    wizard.LAST_BOT_MESSAGE_IDS[101] = 9
    result = asyncio.run(wizard.show_control_message(current, "Main menu", reply_markup="buttons"))

    assert result.message_id == 8
    assert current.sends == [("Main menu", {"reply_markup": "buttons"})]
    assert wizard.LAST_BOT_MESSAGE_IDS[101] == 8


def test_result_message_makes_older_controls_stale():
    wizard.LAST_BOT_MESSAGE_IDS.clear()
    current = FakeMessage(202, 11)
    wizard.LAST_BOT_MESSAGE_IDS[202] = 11

    asyncio.run(wizard.send_search_message(current, "Video result"))

    assert wizard.LAST_BOT_MESSAGE_IDS[202] == 12
    asyncio.run(wizard.show_control_message(current, "Settings"))
    assert current.edits == []
    assert len(current.sends) == 2


def test_toggle_updates_keyboard_on_callback_message_even_when_stale():
    wizard.LAST_BOT_MESSAGE_IDS.clear()
    current = FakeMessage(303, 12)
    wizard.LAST_BOT_MESSAGE_IDS[303] = 14
    keyboard = object()

    result = asyncio.run(wizard.update_control_markup(current, keyboard))

    assert result is current
    assert current.markup_edits == [keyboard]
    assert current.sends == []
    assert wizard.LAST_BOT_MESSAGE_IDS[303] == 14


def test_toggle_does_not_send_duplicate_when_telegram_rejects_edit():
    wizard.LAST_BOT_MESSAGE_IDS.clear()
    current = FakeMessage(404, 20)
    wizard.LAST_BOT_MESSAGE_IDS[404] = 20
    current.markup_error = TelegramBadRequest(
        method=EditMessageReplyMarkup(chat_id=404, message_id=20),
        message="message is not modified",
    )

    result = asyncio.run(wizard.update_control_markup(current, object()))

    assert result is current
    assert len(current.markup_edits) == 1
    assert current.sends == []


def test_toggle_propagates_unexpected_edit_error_without_sending_duplicate():
    wizard.LAST_BOT_MESSAGE_IDS.clear()
    current = FakeMessage(505, 21)
    wizard.LAST_BOT_MESSAGE_IDS[505] = 21
    current.markup_error = TelegramBadRequest(
        method=EditMessageReplyMarkup(chat_id=505, message_id=21),
        message="message to edit not found",
    )

    with pytest.raises(TelegramBadRequest):
        asyncio.run(wizard.update_control_markup(current, object()))

    assert current.sends == []
