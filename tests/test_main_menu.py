from bot.wizard import (confirmation_keyboard, main_menu_keyboard,
                        search_summary, settings_keyboard,
                        tag_search_sources, tag_search_tags,
                        tag_search_source_keyboard, tag_search_tags_keyboard,
                        tag_search_review_keyboard, format_video_result)
from parsers.base import Video


def test_main_menu_exposes_seven_modes_and_seven_personal_settings():
    keyboard = main_menu_keyboard(
        {"format": "vertical", "disabled_sources": ["civitai"]},
        sources=["aibooru", "civitai"],
    )
    buttons = [button for row in keyboard.inline_keyboard for button in row]

    callbacks = {button.callback_data for button in buttons}
    texts = [button.text for button in buttons]

    assert {
        "mode:new", "mode:top_day", "mode:top_week", "mode:top_month",
        "mode:hottest", "mode:most_liked", "mode:trending",
    } <= callbacks
    assert {
        "settings:sources", "settings:tags", "settings:categories",
        "settings:format", "settings:min_likes", "settings:previous_results",
        "settings:hide_content",
    } <= callbacks
    assert "tag-search:start" in callbacks
    assert any(button.text == "\u0418\u0441\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0435\u0433\u0438" for button in buttons)
    assert any(button.text == "\u041f\u043e\u0438\u0441\u043a \u043f\u043e \u0442\u0435\u0433\u0430\u043c" for button in buttons)
    assert any("\u0424\u043e\u0440\u043c\u0430\u0442: \u0412\u0435\u0440\u0442\u0438\u043a\u0430\u043b\u044c\u043d\u044b\u0439" in text for text in texts)
    assert any("\u0423\u0436\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u0441\u043a\u0440\u044b\u0432\u0430\u0442\u044c" == text for text in texts)
    assert [button.text for button in buttons[:7]] == [
        "\u041d\u043e\u0432\u043e\u0435", "\u0422\u043e\u043f \u0437\u0430 \u0434\u0435\u043d\u044c",
        "\u0422\u043e\u043f \u0437\u0430 \u043d\u0435\u0434\u0435\u043b\u044e",
        "\u0422\u043e\u043f \u0437\u0430 \u043c\u0435\u0441\u044f\u0446", "\u0413\u043e\u0440\u044f\u0447\u0435\u0435",
        "\u0411\u043e\u043b\u044c\u0448\u0435 \u043b\u0430\u0439\u043a\u043e\u0432", "\u0412 \u0442\u0440\u0435\u043d\u0434\u0435",
    ]


def test_main_menu_shows_previous_results_when_user_enables_them():
    keyboard = main_menu_keyboard({"show_previous_results": True}, sources=[])
    buttons = [button for row in keyboard.inline_keyboard for button in row]
    previous_results = next(button for button in buttons
                            if button.callback_data == "settings:previous_results")

    assert previous_results.text == "\u0423\u0436\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0442\u044c"


def test_main_menu_shows_hide_content_state_with_checkbox_icons():
    off_keyboard = main_menu_keyboard({}, sources=[])
    on_keyboard = main_menu_keyboard({"hide_content": True}, sources=[])
    off_buttons = [button for row in off_keyboard.inline_keyboard for button in row]
    on_buttons = [button for row in on_keyboard.inline_keyboard for button in row]
    off_button = next(button for button in off_buttons
                      if button.callback_data == "settings:hide_content")
    on_button = next(button for button in on_buttons
                     if button.callback_data == "settings:hide_content")

    assert off_button.text == "Скрывать контент: ⬜"
    assert on_button.text == "Скрывать контент: ✅"


def test_all_search_menus_translate_controls_but_preserve_source_taxonomy_values():
    from bot.wizard import (filters_keyboard, tag_search_source_keyboard,
                            tags_keyboard)

    source_menu = tag_search_source_keyboard(["ourdream"])
    tag_menu = tag_search_tags_keyboard(["AdultTag"], ["AdultTag"])
    tag_review = tag_search_review_keyboard()
    category_menu = settings_keyboard("categories", ["Fantasy"], {})
    legacy_tags_menu = tags_keyboard(["AdultTag"], ["AdultTag"])
    filters_menu = filters_keyboard({"sources": [], "min_likes": 0, "date_preset": "7d"})
    confirm_menu = confirmation_keyboard()
    texts = [button.text for keyboard in (
        source_menu, tag_menu, tag_review, category_menu, legacy_tags_menu,
        filters_menu, confirm_menu,
    ) for row in keyboard.inline_keyboard for button in row]

    assert "\u0413\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e" in texts
    assert "\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u0442\u0435\u0433\u0438" in texts
    assert "\u041a \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0430\u043c" in texts
    assert "\u041d\u0430\u0447\u0430\u0442\u044c \u043f\u043e\u0438\u0441\u043a" in texts
    assert "\u041f\u043e\u043b\u043d\u0430\u044f \u0432\u044b\u0433\u0440\u0443\u0437\u043a\u0430" in texts
    assert "\u041d\u0430\u0437\u0430\u0434 \u043a \u0442\u0435\u0433\u0430\u043c" in texts
    assert "\u0413\u043e\u0442\u043e\u0432\u043e" in texts
    assert "\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u043f\u043e\u0438\u0441\u043a" in texts
    assert "\u041e\u0442\u043c\u0435\u043d\u0430" in texts
    assert any("AdultTag" in text for text in texts)
    assert "ourdream" in texts
    assert any("Fantasy" in text for text in texts)


def test_civitai_default_off_is_visible_in_source_count_and_tag_wizard():
    keyboard = main_menu_keyboard({}, sources=["aibooru", "civitai"])
    sources_button = next(button for row in keyboard.inline_keyboard for button in row
                          if button.callback_data == "settings:sources")
    parsers = {
        "aibooru": type("Parser", (), {"capabilities": {"tags": "server"}})(),
        "civitai": type("Parser", (), {"capabilities": {"tags": "server"}})(),
    }

    assert sources_button.text == "\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438 (1/2)"
    assert tag_search_sources(parsers, {}) == ["aibooru"]
    assert tag_search_sources(parsers, {"enabled_sources": ["civitai"]}) == [
        "aibooru", "civitai"]


def test_tag_settings_show_all_source_top_values_and_categories_keep_top_30():
    tags = [f"tag-{number}" for number in range(40)]
    categories = [f"category-{number}" for number in range(40)]
    prefs = {"disabled_tags": ["tag-20"], "disabled_categories": []}

    tag_keyboard = settings_keyboard("tags", tags, prefs, page=2)
    category_keyboard = settings_keyboard("categories", categories, prefs, page=0)
    tag_buttons = [button for row in tag_keyboard.inline_keyboard for button in row]
    category_buttons = [button for row in category_keyboard.inline_keyboard for button in row]

    assert sum(button.callback_data.startswith("item-toggle:tags:") for button in tag_buttons) == 20
    assert any(row[0].text == "⬜" and row[1].text == "tag-20"
               for row in tag_keyboard.inline_keyboard[:10])
    last_tag_page = settings_keyboard("tags", tags, prefs, page=3)
    assert any(button.text == "tag-30" for row in last_tag_page.inline_keyboard
               for button in row)
    assert any(button.callback_data == "items:page:tags:1" for button in tag_buttons)
    assert sum(button.callback_data.startswith("item-search:categories:") for button in category_buttons) == 10


def test_tag_settings_use_persisted_bot_tag_union(monkeypatch):
    import bot.wizard as wizard

    monkeypatch.setattr(wizard, "load_catalog", lambda: {
        "tags": ["all-site-tag", "popular"], "bot_tags": ["popular"],
    })
    monkeypatch.setattr(wizard, "_load_source_catalog", lambda: {})

    assert wizard._setting_values("tags") == ["popular"]


def test_new_search_shows_settings_summary_and_explicit_confirmation():
    filters = {
        "order": "top_week",
        "sources": ["aibooru", "civitai"],
        "tags": ["MILF"],
        "categories": ["Anime"],
        "format": "horizontal",
        "min_likes": 50,
        "limit": 30,
    }
    summary = search_summary(filters)
    keyboard = confirmation_keyboard()

    assert "\u0422\u043e\u043f \u0437\u0430 \u043d\u0435\u0434\u0435\u043b\u044e" in summary
    assert "aibooru, civitai" in summary
    assert "MILF" in summary and "Anime" in summary
    assert "\u0413\u043e\u0440\u0438\u0437\u043e\u043d\u0442\u0430\u043b\u044c\u043d\u044b\u0439" in summary and "50" in summary and "30" in summary
    assert keyboard.inline_keyboard[0][0].callback_data == "search:confirm"


def test_full_export_is_available_from_both_search_confirmation_screens():
    keyboards = [confirmation_keyboard(), tag_search_review_keyboard()]
    for keyboard in keyboards:
        callbacks = [button.callback_data for row in keyboard.inline_keyboard
                     for button in row]
        assert callbacks.count("search:full-export") == 1


def test_search_summary_discloses_sources_using_their_default_sort():
    from unittest.mock import patch

    class Parser:
        capabilities = {"order": False}

    with patch("bot.wizard.PARSERS", {"ourdream": Parser()}):
        summary = search_summary({"order": "top_week", "sources": ["ourdream"]})

    assert "\u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442\u0441\u044f \u043f\u043e\u0440\u044f\u0434\u043e\u043a \u0441\u0430\u0439\u0442\u0430: OurDream" in summary


def test_search_summary_discloses_fapify_period_sort_approximation():
    from unittest.mock import patch

    class Parser:
        capabilities = {
            "approximate_orders": {
                "top_week": "Most Favorited (no period filter)",
            }
        }

    with patch("bot.wizard.PARSERS", {"fapify": Parser()}):
        summary = search_summary({"order": "top_week", "sources": ["fapify"]})

    assert "\u0422\u043e\u043f \u0437\u0430 \u043d\u0435\u0434\u0435\u043b\u044e" in summary
    assert "Fapify" in summary
    assert "Most Favorited (no period filter)" in summary


def test_search_summary_discloses_pornalchemy_period_sort_approximation():
    from unittest.mock import patch

    class Parser:
        capabilities = {
            "approximate_orders": {
                "top_week": "Top Rated (all-time template usage; no week window)",
            }
        }

    with patch("bot.wizard.PARSERS", {"pornalchemy": Parser()}):
        summary = search_summary({"order": "top_week", "sources": ["pornalchemy"]})

    assert "\u0422\u043e\u043f \u0437\u0430 \u043d\u0435\u0434\u0435\u043b\u044e" in summary
    assert "Pornalchemy" in summary
    assert "Top Rated (all-time template usage; no week window)" in summary


def test_tag_search_source_list_excludes_sources_without_tag_search_or_disabled_sources():
    parsers = {
        "aibooru": type("Parser", (), {"capabilities": {"tags": "server"}})(),
        "madeporn": type("Parser", (), {"capabilities": {"tags": False}})(),
        "fapify": type("Parser", (), {"capabilities": {"tags": "client"}})(),
    }
    sources = tag_search_sources(parsers, {"disabled_sources": ["fapify"]})
    keyboard = tag_search_source_keyboard(sources)

    assert sources == ["aibooru"]
    assert [button.callback_data for row in keyboard.inline_keyboard for button in row
            if button.callback_data.startswith("tag-search:source:")] == ["tag-search:source:0"]


def test_tag_search_uses_source_catalog_and_paginates_selected_tags():
    source_catalog = {"aibooru": {"tags": [[f"tag-{n}", 30 - n, n] for n in range(25)]}}
    tags = tag_search_tags("aibooru", source_catalog, ["fallback"],
                           {"disabled_tags": ["tag-3"]})
    keyboard = tag_search_tags_keyboard(tags, ["tag-14"], page=1)
    buttons = [button for row in keyboard.inline_keyboard for button in row]

    assert "tag-3" not in tags
    assert tags[0] == "tag-0"
    assert any(button.text == "✅ tag-14" for button in buttons)
    assert any(button.callback_data == "tag-search:page:2" for button in buttons)
    assert any(button.callback_data == "tag-search:review" for button in buttons)


def test_video_message_lists_all_tags_and_categories():
    video = Video(site="aibooru", file_url="https://cdn.test/v.mp4",
                  page_url="https://test/v", title="Video", likes=7,
                  tags=["MILF", "Asian"], categories=["Anime"])

    message = format_video_result(video)

    assert "\u0422\u0435\u0433\u0438: MILF, Asian" in message
    assert "\u041a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0438: Anime" in message
    assert "https://cdn.test/v.mp4" in message


def test_tag_search_review_has_back_and_explicit_start_buttons():
    keyboard = tag_search_review_keyboard()
    callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]

    assert callbacks == ["search:full-export", "tag-search:confirm", "tag-search:back"]


def test_video_message_marks_missing_tags_and_category():
    video = Video(site="x", page_url="https://test/video", preview_url="https://test/p.jpg")

    message = format_video_result(video)

    assert "\u0422\u0435\u0433\u0438: —" in message
    assert "\u041a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0438: —" in message
    assert "https://test/p.jpg" in message
