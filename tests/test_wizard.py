import datetime

from bot.wizard import (ALL_SOURCES, PARSERS, parse_tag_message,
                        default_filters, format_video_result)
from parsers.base import Video


def test_comma_input_splits_and_validates():
    cat = {"tags": ["bbw", "milf"]}
    included, excluded, mode, rejected = parse_tag_message("bbw, unknowntag, MILF", cat)
    assert included == ["bbw", "milf"] and excluded == [] and mode == "or" and rejected == ["unknowntag"]


def test_filter_defaults_all_sources_on():
    expected_sources = [
        "ourdream", "goloveai", "fapify", "pornalchemy", "spicygen",
        "seduced", "madeporn", "stuffer", "createporn", "civitai", "civitaiarchive",
        "civitai_red", "aibooru",
    ]
    f = default_filters()
    assert f["sources"] == expected_sources
    assert ALL_SOURCES == expected_sources
    assert list(PARSERS) == expected_sources
    assert f["min_likes"] == 0


def test_unverified_promptchan_is_not_registered_as_a_video_source():
    from bot.wizard import PARSERS

    assert "promptchan" not in PARSERS


def test_realfakegirls_without_video_evidence_is_not_registered_as_a_video_source():
    from bot.wizard import PARSERS

    assert "realfakegirls" not in PARSERS


def test_civitai_red_is_registered_as_a_distinct_source():
    from parsers.civitai_red import CivitaiRedParser
    from bot.wizard import PARSERS

    assert isinstance(PARSERS["civitai_red"], CivitaiRedParser)
    assert PARSERS["civitai_red"].site == "civitai_red"


def test_video_result_discloses_when_site_does_not_return_full_tag_metadata():
    text = format_video_result(Video(
        site="civitai_red", tag_metadata_available=False,
    ))

    assert "Теги: недоступны через API" in text
    assert "Категории: недоступны через API" in text


def test_stuffer_is_registered_after_video_and_nsfw_verification():
    from bot.wizard import PARSERS, UNVERIFIED_SOURCES

    assert PARSERS["stuffer"].site == "stuffer"
    assert "stuffer" not in UNVERIFIED_SOURCES


def test_seduced_is_registered_after_three_video_checks():
    parser = PARSERS["seduced"]
    assert parser.site == "seduced"
    assert ALL_SOURCES.index("spicygen") < ALL_SOURCES.index("seduced")
    assert ALL_SOURCES.index("seduced") < ALL_SOURCES.index("madeporn")


def test_unsupported_source_filter_is_reported_to_the_user(monkeypatch):
    import asyncio
    from bot import wizard
    from parsers.base import SearchResult

    class Parser:
        capabilities = {"cursor": True}

        async def search(self, tags, filters, cursor=""):
            return SearchResult([], skip_reason="category filter unavailable for New")

    class State:
        async def get_data(self):
            return {}

    class Message:
        answers = []

        async def answer(self, text):
            self.answers.append(text)

    monkeypatch.setattr(wizard, "PARSERS", {"test": Parser()})
    message = Message()
    asyncio.run(wizard.run_search(
        message, State(), [],
        {"sources": ["test"], "tags": [], "categories": [], "order": "new",
         "limit": 30, "format": "any"},
        {},
    ))
    assert len(message.answers) == 1
    assert "category filter unavailable for New" in message.answers[0]


def test_source_without_category_support_is_skipped_for_category_blacklist(monkeypatch):
    import asyncio
    from bot import wizard
    from parsers.base import SearchResult, Video

    class Parser:
        capabilities = {"categories": False}
        calls = 0

        async def search(self, tags, filters, cursor=""):
            self.calls += 1
            return SearchResult([Video(site="test", page_url="https://test/1", tags=["MILF"])])

    class State:
        async def get_data(self):
            return {}

    class Message:
        def __init__(self):
            self.answers = []

        async def answer(self, text):
            self.answers.append(text)

    parser = Parser()
    monkeypatch.setattr(wizard, "PARSERS", {"test": parser})
    message = Message()
    asyncio.run(wizard.run_search(
        message, State(), ["MILF"],
        {"sources": ["test"], "tags": ["MILF"], "categories": [],
         "excluded_tags": [], "excluded_categories": ["SFW"],
         "min_likes": 0, "order": "new", "limit": 30, "format": "any"},
        {},
    ))

    assert parser.calls == 0
    assert any("category filter unsupported" in answer for answer in message.answers)


def test_source_with_undeclared_category_support_is_skipped_for_active_category_filter(monkeypatch):
    import asyncio
    from bot import wizard
    from parsers.base import SearchResult, Video

    class Parser:
        capabilities = {"cursor": True}
        calls = 0

        async def search(self, tags, filters, cursor=""):
            self.calls += 1
            return SearchResult([Video(site="test", page_url="https://test/1", tags=["MILF"])])

    class State:
        async def get_data(self):
            return {}

    class Message:
        def __init__(self):
            self.answers = []

        async def answer(self, text):
            self.answers.append(text)

    parser = Parser()
    monkeypatch.setattr(wizard, "PARSERS", {"test": parser})
    message = Message()
    asyncio.run(wizard.run_search(
        message, State(), ["MILF"],
        {"sources": ["test"], "tags": ["MILF"], "categories": [],
         "excluded_tags": [], "excluded_categories": ["SFW"],
         "min_likes": 0, "order": "new", "limit": 30, "format": "any"},
        {},
    ))

    assert parser.calls == 0
    assert any("category filter unsupported" in answer for answer in message.answers)


def test_search_summary_discloses_stuffer_category_sort_approximation():
    from bot.wizard import search_summary

    summary = search_summary({
        "order": "top_week", "sources": ["stuffer"], "tags": [],
        "categories": ["SBBW"], "format": "any", "min_likes": 0, "limit": 30,
    })

    assert "Stuffer \u0422\u043e\u043f \u0437\u0430 \u043d\u0435\u0434\u0435\u043b\u044e \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442 «2 weeks»" in summary
    assert "Stuffer: \u0432\u044b\u0434\u0430\u0447\u0430 \u043f\u043e \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u044f\u043c \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442 Top Viewed" in summary


def test_search_summary_warns_when_stuffer_will_skip_new_category_search():
    from bot.wizard import search_summary

    summary = search_summary({
        "order": "new", "sources": ["stuffer"], "tags": [],
        "categories": ["Furry"], "format": "any", "min_likes": 0, "limit": 30,
    })

    assert "Stuffer \u0431\u0443\u0434\u0435\u0442 \u043f\u0440\u043e\u043f\u0443\u0449\u0435\u043d \u0434\u043b\u044f \u0440\u0435\u0436\u0438\u043c\u0430 «\u041d\u043e\u0432\u043e\u0435»: \u0444\u0438\u043b\u044c\u0442\u0440\u044b \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0439 \u043d\u0435\u043b\u044c\u0437\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c" in summary


def test_search_summary_discloses_sources_skipped_for_unverified_category_filters(monkeypatch):
    from bot import wizard

    class Parser:
        capabilities = {"categories": False}

    monkeypatch.setattr(wizard, "PARSERS", {"unsupported": Parser(), "supported": type(
        "SupportedParser", (), {"capabilities": {"categories": "client"}}
    )()})
    summary = wizard.search_summary({
        "order": "new", "sources": ["unsupported", "supported"],
        "tags": ["MILF"], "categories": [], "excluded_categories": ["SFW"],
        "format": "any", "min_likes": 0, "limit": 30,
    })

    assert "\u041f\u043e \u0444\u0438\u043b\u044c\u0442\u0440\u0443 \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0439 \u0431\u0443\u0434\u0443\u0442 \u043f\u0440\u043e\u043f\u0443\u0449\u0435\u043d\u044b \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438: unsupported" in summary


def test_filter_defaults_last_week():
    f = default_filters()
    today = datetime.date.today()
    assert f["date_from"] == (today - datetime.timedelta(days=7)).isoformat()
    assert f["date_to"] == today.isoformat()


def test_positive_category_or_can_use_verified_tag_match_without_category_support(
        monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from bot import wizard
    from parsers.base import SearchResult, Video
    from stores.shown_results import ShownResultsStore

    class Parser:
        capabilities = {"categories": False, "tags": "client", "cursor": False}
        calls = 0

        async def search(self, tags, filters, cursor=""):
            self.calls += 1
            return SearchResult([Video(
                site="test", file_url="https://test/video.mp4",
                page_url="https://test/1", tags=["Anal"],
                tag_metadata_available=True,
            )])

    class State:
        async def get_data(self):
            return {}

        async def update_data(self, **kwargs):
            pass

    class Bot:
        def __init__(self):
            self.methods = []

        async def __call__(self, method):
            self.methods.append(method)
            return SimpleNamespace(chat=SimpleNamespace(id=1001),
                                   message_id=len(self.methods))

    class Message:
        def __init__(self):
            self.chat = SimpleNamespace(id=1001)
            self.answers = []
            self.bot = Bot()

        async def answer(self, text, **kwargs):
            self.answers.append(text)

    parser = Parser()
    preferences = {1001: {"show_previous_results": False}}

    class Preferences:
        def load(self, user_id):
            return preferences.get(user_id, {"show_previous_results": False})

    monkeypatch.setattr(wizard, "PARSERS", {"test": parser})
    monkeypatch.setattr(wizard, "VALIDATE_LINKS", False)
    monkeypatch.setattr(wizard, "save_session", lambda *args, **kwargs: None)
    monkeypatch.setattr(wizard, "USER_PREFERENCES", Preferences())
    shown_results = ShownResultsStore(tmp_path / "shown-results")
    monkeypatch.setattr(wizard, "SHOWN_RESULTS", shown_results)
    filters = {
        "sources": ["test"], "tags": ["Anal"], "categories": ["Fantasy"],
        "excluded_tags": [], "excluded_categories": [], "min_likes": 0,
        "order": "new", "limit": 30, "format": "any",
    }
    message = Message()
    assert "Category filters will skip" not in wizard.search_summary(filters)
    asyncio.run(wizard.run_search(message, State(), filters["tags"], filters, {}))
    assert parser.calls == 1
    assert any("https://test/video.mp4" in method.rich_message["html"]
               for method in message.bot.methods)
    assert shown_results.load(1001) == {"https://test/1"}

    message.answers.clear()
    message.bot.methods.clear()
    asyncio.run(wizard.run_search(message, State(), filters["tags"], filters, {}))
    assert message.bot.methods == []

    preferences[1001]["show_previous_results"] = True
    message.answers.clear()
    message.bot.methods.clear()
    asyncio.run(wizard.run_search(message, State(), filters["tags"], filters, {}))
    assert any("https://test/video.mp4" in method.rich_message["html"]
               for method in message.bot.methods)


def test_normal_mode_confirmation_does_not_pass_tag_blacklist_as_server_query(monkeypatch):
    import asyncio
    from bot import wizard

    class Preferences:
        def load(self, user_id):
            return {"disabled_tags": ["Teen"]}

    class State:
        async def update_data(self, **kwargs):
            self.data = kwargs

        async def set_state(self, value):
            pass

    class Target:
        async def answer(self, text, **kwargs):
            self.text = text

    monkeypatch.setattr(wizard, "USER_PREFERENCES", Preferences())
    monkeypatch.setattr(wizard, "load_catalog", lambda: {"tags": ["MILF", "Teen"]})
    state, target = State(), Target()

    asyncio.run(wizard._ask_search_confirmation(target, state, 42, "new"))

    assert state.data["filters"]["tags"] == []
    assert state.data["filters"]["excluded_tags"] == ["Teen"]
    assert "excluded" not in state.data["filters"]


def test_search_message_retries_after_telegram_flood_delay(monkeypatch):
    import asyncio
    from aiogram.exceptions import TelegramRetryAfter
    from aiogram.methods import SendMessage
    from bot import wizard

    class Message:
        def __init__(self):
            self.calls = 0
            self.delivered = []

        async def answer(self, text, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise TelegramRetryAfter(SendMessage(chat_id=42, text=text),
                                         "rate limit", retry_after=2)
            self.delivered.append(text)

    delays = []

    async def wait(seconds):
        delays.append(seconds)

    monkeypatch.setattr(wizard.asyncio, "sleep", wait)
    message = Message()

    asyncio.run(wizard.send_search_message(message, "result"))

    assert message.delivered == ["result"]
    assert delays == [2]


def test_source_focus_order_survives_confirmation_and_dispatch(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from bot import wizard

    class Preferences:
        def __init__(self):
            self.values = {}

        def load(self, user_id):
            return self.values

    class State:
        def __init__(self):
            self.data = {}

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, value):
            self.current_state = value

        async def get_data(self):
            return self.data

    class Parser:
        capabilities = {"order": True, "supported_orders": ["top_day"]}

    class ConfirmationMessage:
        async def edit_text(self, text, **kwargs):
            assert kwargs["reply_markup"] is None

    class Callback:
        data = "focus-mode:sources:0:top_day"
        message = ConfirmationMessage()
        from_user = SimpleNamespace(id=42)

        async def answer(self):
            pass

    summaries = []
    dispatched = []

    async def capture_message(target, text, **kwargs):
        summaries.append(text)

    async def capture_search(message, state, tags, filters, cursors, more=False,
                            user_id=None):
        dispatched.append((tags, filters, cursors, more, user_id))

    preferences = Preferences()
    monkeypatch.setattr(wizard, "USER_PREFERENCES", preferences)
    monkeypatch.setattr(wizard, "PARSERS", {
        "ourdream": Parser(), "goloveai": Parser(),
    })
    monkeypatch.setattr(wizard, "_setting_values",
                        lambda kind: ["ourdream", "goloveai"])
    monkeypatch.setattr(wizard, "load_catalog", lambda: {"tags": [], "categories": []})
    monkeypatch.setattr(wizard, "show_control_message", capture_message)
    monkeypatch.setattr(wizard, "run_search", capture_search)

    state, callback = State(), Callback()
    asyncio.run(wizard.focused_mode_selected(callback, state))

    assert "Поиск: Топ за день" in summaries[0]
    assert "Источники: ourdream" in summaries[0]
    assert "goloveai" not in summaries[0]
    assert state.data["filters"]["order"] == "top_day"

    asyncio.run(wizard.confirm_search(callback, state))

    assert dispatched[0][1]["sources"] == ["ourdream"]
    assert dispatched[0][1]["order"] == "top_day"
    assert dispatched[0][4] == 42
    assert preferences.values == {}


def test_previous_results_menu_callback_toggles_the_requesting_users_preference(
        monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from bot import wizard
    from stores.preferences import UserPreferencesStore

    updated_keyboards = []
    answers = []

    async def capture_markup(message, reply_markup):
        updated_keyboards.append(reply_markup)

    class Callback:
        data = "settings:previous_results"
        message = object()
        from_user = SimpleNamespace(id=101)

        async def answer(self, text=None):
            answers.append(text)

    preferences = UserPreferencesStore(tmp_path)
    monkeypatch.setattr(wizard, "USER_PREFERENCES", preferences)
    monkeypatch.setattr(wizard, "PARSERS", {})
    monkeypatch.setattr(wizard, "update_control_markup", capture_markup)

    asyncio.run(wizard.open_settings(Callback(), object()))

    buttons = [button for row in updated_keyboards[0].inline_keyboard for button in row]
    previous_button = next(button for button in buttons
                           if button.callback_data == "settings:previous_results")
    assert preferences.load(101)["show_previous_results"] is True
    assert preferences.load(202)["show_previous_results"] is False
    assert previous_button.text == "\u0423\u0436\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0442\u044c"
    assert answers == ["\u0420\u0430\u043d\u0435\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0442\u044c"]


def test_hide_content_menu_callback_toggles_only_the_requesting_users_preference(
        monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from bot import wizard
    from stores.preferences import UserPreferencesStore

    updated_keyboards = []
    answers = []

    async def capture_markup(message, reply_markup):
        updated_keyboards.append(reply_markup)

    class Callback:
        data = "settings:hide_content"
        message = object()
        from_user = SimpleNamespace(id=101)

        async def answer(self, text=None):
            answers.append(text)

    preferences = UserPreferencesStore(tmp_path)
    monkeypatch.setattr(wizard, "USER_PREFERENCES", preferences)
    monkeypatch.setattr(wizard, "PARSERS", {})
    monkeypatch.setattr(wizard, "update_control_markup", capture_markup)

    asyncio.run(wizard.open_settings(Callback(), object()))

    buttons = [button for row in updated_keyboards[0].inline_keyboard for button in row]
    hide_button = next(button for button in buttons
                       if button.callback_data == "settings:hide_content")
    assert preferences.load(101)["hide_content"] is True
    assert preferences.load(202)["hide_content"] is False
    assert hide_button.text == "Скрывать контент: ✅"
    assert answers == ["Скрытие контента: включено"]


def test_previous_result_history_is_written_only_after_successful_send(
        monkeypatch, tmp_path):
    import asyncio
    import pytest
    from types import SimpleNamespace
    from bot import wizard
    from parsers.base import SearchResult, Video
    from stores.shown_results import ShownResultsStore

    class Parser:
        capabilities = {"cursor": True}

        async def search(self, tags, filters, cursor=""):
            return SearchResult([Video(
                site="test", page_url="https://test/video/1",
                file_url="https://cdn.test/video.mp4",
            )])

    class State:
        async def get_data(self):
            return {}

        async def update_data(self, **kwargs):
            pass

    class Bot:
        async def __call__(self, method):
            raise RuntimeError("Telegram send failed")

    class Message:
        chat = SimpleNamespace(id=1001)
        bot = Bot()

        async def answer(self, text, **kwargs):
            return SimpleNamespace(chat=self.chat, message_id=1)

    shown_results = ShownResultsStore(tmp_path / "shown-results")
    monkeypatch.setattr(wizard, "PARSERS", {"test": Parser()})
    monkeypatch.setattr(wizard, "SHOWN_RESULTS", shown_results)
    monkeypatch.setattr(wizard, "USER_PREFERENCES", SimpleNamespace(
        load=lambda user_id: {"show_previous_results": False}))
    monkeypatch.setattr(wizard, "VALIDATE_LINKS", False)
    monkeypatch.setattr(wizard, "save_session", lambda *args, **kwargs: None)

    with pytest.raises(RuntimeError, match="Telegram send failed"):
        asyncio.run(wizard.run_search(
            Message(), State(), [],
            {"sources": ["test"], "tags": [], "categories": [],
             "excluded_tags": [], "excluded_categories": [], "min_likes": 0,
             "order": "new", "limit": 30, "format": "any"},
            {}, user_id=1001,
        ))

    assert shown_results.load(1001) == set()


def _run_search_with_content_setting(monkeypatch, tmp_path, hide_content, bot):
    import asyncio
    from types import SimpleNamespace
    from bot import wizard
    from parsers.base import SearchResult
    from stores.preferences import UserPreferencesStore
    from stores.shown_results import ShownResultsStore

    video = Video(
        site="test", file_url="https://cdn.test/video.mp4",
        page_url="https://test/video/1", title="Test clip", likes=4,
        tags=["tag-a"], categories=["category-a"],
    )

    class Parser:
        capabilities = {"cursor": True}

        async def search(self, tags, filters, cursor=""):
            return SearchResult([video])

    class State:
        async def get_data(self):
            return {}

        async def update_data(self, **kwargs):
            pass

    class Message:
        chat = SimpleNamespace(id=1001)
        from_user = SimpleNamespace(id=1001)

        def __init__(self):
            self.bot = bot
            self.answers = []

        async def answer(self, text, **kwargs):
            self.answers.append((text, kwargs))
            return SimpleNamespace(chat=self.chat, message_id=len(self.answers) + 1)

    preferences = UserPreferencesStore(tmp_path / "users")
    preferences.save(1001, {"hide_content": hide_content})
    shown_results = ShownResultsStore(tmp_path / "shown-results")
    monkeypatch.setattr(wizard, "PARSERS", {"test": Parser()})
    monkeypatch.setattr(wizard, "USER_PREFERENCES", preferences)
    monkeypatch.setattr(wizard, "SHOWN_RESULTS", shown_results)
    monkeypatch.setattr(wizard, "VALIDATE_LINKS", False)
    monkeypatch.setattr(wizard, "save_session", lambda *args, **kwargs: None)

    message = Message()
    asyncio.run(wizard.run_search(
        message, State(), [],
        {"sources": ["test"], "tags": [], "categories": [],
         "excluded_tags": [], "excluded_categories": [], "min_likes": 0,
         "order": "new", "limit": 30, "format": "any"},
        {}, user_id=1001,
    ))
    return message, video, shown_results


def test_run_search_sends_rich_video_when_hide_content_is_enabled(
        monkeypatch, tmp_path):
    from types import SimpleNamespace

    class Bot:
        methods = []

        async def __call__(self, method):
            self.methods.append(method)
            return SimpleNamespace(chat=SimpleNamespace(id=1001), message_id=50)

    bot = Bot()
    message, video, shown_results = _run_search_with_content_setting(
        monkeypatch, tmp_path, True, bot)

    assert len(bot.methods) == 1
    assert bot.methods[0].__api_method__ == "sendRichMessage"
    rich_html = bot.methods[0].rich_message["html"]
    assert '<video src="https://cdn.test/video.mp4" tg-spoiler>' in rich_html
    assert "Источник: test" in rich_html
    assert "Теги: tag-a" in rich_html and "Категории: category-a" in rich_html
    assert "Test clip" in rich_html
    assert message.answers[-1][0].startswith("\u041f\u043e\u0438\u0441\u043a \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d")
    assert shown_results.load(1001) == {"https://test/video/1"}


def test_run_search_sends_unspoiled_rich_video_when_hide_content_is_disabled(
        monkeypatch, tmp_path):
    from types import SimpleNamespace

    class Bot:
        methods = []

        async def __call__(self, method):
            self.methods.append(method)
            return SimpleNamespace(chat=SimpleNamespace(id=1001), message_id=50)

    bot = Bot()
    message, video, shown_results = _run_search_with_content_setting(
        monkeypatch, tmp_path, False, bot)

    assert len(bot.methods) == 1
    assert bot.methods[0].__api_method__ == "sendRichMessage"
    rich_html = bot.methods[0].rich_message["html"]
    assert '<video src="https://cdn.test/video.mp4"></video>' in rich_html
    assert "tg-spoiler" not in rich_html
    assert "Источник: test" in rich_html
    assert "Теги: tag-a" in rich_html and "Категории: category-a" in rich_html
    assert video.title in rich_html
    assert shown_results.load(1001) == {"https://test/video/1"}


def test_rich_message_bad_request_falls_back_without_link_preview(
        monkeypatch, tmp_path):
    from aiogram.exceptions import TelegramBadRequest
    from types import SimpleNamespace

    class Bot:
        methods = []

        async def __call__(self, method):
            self.methods.append(method)
            raise TelegramBadRequest(method, "Bad Request: unsupported rich message")

    message, video, shown_results = _run_search_with_content_setting(
        monkeypatch, tmp_path, True, Bot())

    fallback_text, fallback_kwargs = message.answers[0]
    assert fallback_text == format_video_result(video)
    assert fallback_kwargs["link_preview_options"].is_disabled is True
    assert shown_results.load(1001) == {"https://test/video/1"}


def test_rich_message_sender_retries_after_telegram_rate_limit(
        monkeypatch, tmp_path):
    import bot.wizard as wizard
    from aiogram.exceptions import TelegramRetryAfter
    from types import SimpleNamespace

    class Bot:
        methods = []

        async def __call__(self, method):
            self.methods.append(method)
            if len(self.methods) == 1:
                raise TelegramRetryAfter(method, "Too Many Requests", 2)
            return SimpleNamespace(chat=SimpleNamespace(id=1001), message_id=51)

    delays = []

    async def capture_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(wizard.asyncio, "sleep", capture_sleep)
    bot = Bot()
    _run_search_with_content_setting(monkeypatch, tmp_path, True, bot)

    assert len(bot.methods) == 2
    assert delays == [2]


def test_uncertain_rich_delivery_is_not_retried_and_search_keeps_more_button(monkeypatch, tmp_path):
    from aiogram.exceptions import TelegramNetworkError
    class Bot:
        async def __call__(self, method):
            raise TelegramNetworkError(method, "Request timeout error")
    message, video, shown_results = _run_search_with_content_setting(monkeypatch, tmp_path, True, Bot())
    assert message.answers[0][0] == "Доставка 1 результатов не подтверждена."
    assert all(video.page_url not in text for text, _ in message.answers)
    assert message.answers[-1][0].startswith("Поиск завершён")
    buttons = [b.callback_data for row in message.answers[-1][1]["reply_markup"].inline_keyboard for b in row]
    assert "more" in buttons
    assert shown_results.load(1001) == set()


def test_slow_rich_request_has_a_bounded_wait_without_duplicate_send(monkeypatch, tmp_path):
    import asyncio
    import bot.wizard as wizard
    class Bot:
        async def __call__(self, method):
            await asyncio.sleep(0.03)
            return None
    monkeypatch.setattr(wizard, "RICH_RESULT_TIMEOUT_SECONDS", 0.001, raising=False)
    message, video, shown_results = _run_search_with_content_setting(monkeypatch, tmp_path, True, Bot())
    assert message.answers[0][0] == "Доставка 1 результатов не подтверждена."
    assert shown_results.load(1001) == set()


def test_confirm_acknowledges_button_before_fetching_source(monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    import bot.wizard as wizard
    from parsers.base import SearchResult
    from stores.preferences import UserPreferencesStore
    from stores.shown_results import ShownResultsStore
    acknowledged = []
    observed = []
    class Parser:
        capabilities = {"categories": True}
        async def search(self, tags, filters, cursor):
            observed.append(bool(acknowledged))
            return SearchResult([])
    class Message:
        chat = SimpleNamespace(id=1001)
        message_id = 20
        async def answer(self, text, **kwargs):
            return SimpleNamespace(chat=self.chat, message_id=21)
        async def edit_text(self, *args, **kwargs):
            pass
    class State:
        async def get_data(self):
            return {"filters": {"sources": ["test"]}, "tags": []}
        async def set_state(self, state):
            pass
        async def update_data(self, **kwargs):
            pass
    async def answer():
        acknowledged.append(True)
    monkeypatch.setattr(wizard, "PARSERS", {"test": Parser()})
    monkeypatch.setattr(wizard, "USER_PREFERENCES", UserPreferencesStore(tmp_path / "prefs"))
    monkeypatch.setattr(wizard, "SHOWN_RESULTS", ShownResultsStore(tmp_path / "shown"))
    monkeypatch.setattr(wizard, "VALIDATE_LINKS", False)
    cb = SimpleNamespace(message=Message(), from_user=SimpleNamespace(id=1001), answer=answer)
    asyncio.run(wizard.confirm_search(cb, State()))
    assert observed == [True]
    assert acknowledged == [True]


def test_full_export_callback_uses_the_confirmed_filter_snapshot(monkeypatch):
    import asyncio
    import bot.wizard as wizard

    filters = {
        "order": "top_week", "sources": ["ourdream"],
        "tags": ["selected-tag"], "categories": ["selected-category"],
        "excluded_tags": ["blocked-tag"], "format": "vertical",
    }
    captured = {}

    class State:
        async def get_data(self):
            return {"filters": filters, "tags": filters["tags"]}

    class Callback:
        data = "search:full-export"
        from_user = type("User", (), {"id": 42})()
        message = type("Message", (), {
            "chat": type("Chat", (), {"id": 42})(),
        })()

        async def answer(self, *args, **kwargs):
            pass

    class Preferences:
        def load(self, user_id):
            assert user_id == 42
            return {"show_previous_results": False, "hide_content": True}

    class History:
        def load(self, user_id):
            assert user_id == 42
            return {"https://old.example/video"}

    async def start(callback, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(wizard, "USER_PREFERENCES", Preferences())
    monkeypatch.setattr(wizard, "SHOWN_RESULTS", History())
    monkeypatch.setattr(wizard, "start_full_export", start)

    asyncio.run(wizard.start_full_export_from_confirmation(Callback(), State()))

    assert captured["filters"] == filters
    assert captured["filters"]["tags"] == ["selected-tag"]
    assert captured["filters"]["categories"] == ["selected-category"]
    assert captured["excluded_urls"] == {"https://old.example/video"}
    assert captured["preferences"]["hide_content"] is True
