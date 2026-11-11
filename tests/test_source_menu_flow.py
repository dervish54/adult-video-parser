import asyncio
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.source_menus.base import MenuContext
import pytest


@pytest.fixture(autouse=True)
def pinned_fixture(monkeypatch):
    from bot.source_menus import civitai_red
    monkeypatch.setattr(civitai_red, "load_pinned_tags", lambda: [
        {"name": "makeup", "id": 2193}, {"name": "kneeling", "id": 3571}])


class Message:
    message_id = 42
    def __init__(self):
        self.edits = []
    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
    async def answer(self, *args, **kwargs):
        raise AssertionError("A toggle must not create a new message")


def test_transport_edits_same_message_and_confirmation_records_exact_filters():
    from bot.source_menus.router import handle_callback
    async def scenario():
        storage = MemoryStorage()
        state = FSMContext(storage, StorageKey(bot_id=1, chat_id=1, user_id=1))
        message = Message()
        replies = []
        async def answer(*args, **kwargs):
            replies.append((args, kwargs))
        await state.update_data(source_menu_site="civitai_red", source_menu_revision="home",
                                source_menu_message_id=42)
        catalog = {"tags": [["makeup", 2212, 0], ["kneeling", 1490, 1]],
                   "tag_ids": {"makeup": 2193, "kneeling": 3571}}
        async def invoke(action, revision=None):
            data = await state.get_data()
            context = MenuContext("civitai_red", 11, {"supported_orders": ["new", "top_week"]},
                                  {}, data, catalog)
            cb = SimpleNamespace(message=message, data=f"source-menu:civitai_red:{revision or data['source_menu_revision']}:{action}", answer=answer)
            await handle_callback(cb, state, context, confirmation_state="confirm", menu_state="menu",
                                  format_summary=lambda f: str(f["tags"]))
        await invoke("tags")
        await invoke("tag:on:0")
        await invoke("tag:pick:1")
        data = await state.get_data()
        assert data["filters"]["sources"] == ["civitai_red"]
        assert data["filters"]["tags"] == ["kneeling"]
        assert await state.get_state() == "confirm"
        assert len(message.edits) == 3
        buttons = [b for row in message.edits[-1][1]["reply_markup"].inline_keyboard for b in row]
        assert {"search:confirm", "search:full-export", "search:cancel"} <= {b.callback_data for b in buttons}
        before = await state.get_data()
        await invoke("tag:pick:0", revision="old")
        assert await state.get_data() == before
        assert len(message.edits) == 3
        assert replies[-1][1]["show_alert"] is True
    asyncio.run(scenario())


def test_two_users_have_independent_selection_and_old_message_is_rejected():
    from bot.source_menus.router import handle_callback
    async def scenario():
        storage = MemoryStorage()
        first = FSMContext(storage, StorageKey(bot_id=1, chat_id=1, user_id=1))
        second = FSMContext(storage, StorageKey(bot_id=1, chat_id=2, user_id=2))
        for state in (first, second):
            await state.update_data(source_menu_site="civitai_red", source_menu_revision="home",
                                    source_menu_message_id=42)
        async def answer(*args, **kwargs):
            pass
        for state in (first, second):
            context = MenuContext("civitai_red", 11, {"supported_orders": ["new"]},
                                  {}, await state.get_data(), {"tags": [["a", 1, 0]],
                                  "tag_ids": {"makeup": 2193, "kneeling": 3571}})
            cb = SimpleNamespace(message=Message(), data="source-menu:civitai_red:home:tags", answer=answer)
            await handle_callback(cb, state, context, confirmation_state="confirm", menu_state="menu", format_summary=str)
        data = await first.get_data()
        context = MenuContext("civitai_red", 11, {}, {}, data)
        message = Message()
        cb = SimpleNamespace(message=message, data=f"source-menu:civitai_red:{data['source_menu_revision']}:tag:on:0", answer=answer)
        await handle_callback(cb, first, context, confirmation_state="confirm", menu_state="menu", format_summary=str)
        assert (await first.get_data())["source_menu_selected"] == ["a"]
        assert (await second.get_data())["source_menu_selected"] == []
        message.message_id = 99
        data = await first.get_data()
        await handle_callback(cb, first, MenuContext("civitai_red", 11, {}, {}, data),
                              confirmation_state="confirm", menu_state="menu", format_summary=str)
        assert len(message.edits) == 1
    asyncio.run(scenario())
