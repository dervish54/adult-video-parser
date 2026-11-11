from stores.preferences import UserPreferencesStore, item_enabled


def test_preferences_are_isolated_per_telegram_user(tmp_path):
    store = UserPreferencesStore(tmp_path)
    store.save(101, {
        "disabled_sources": ["civitai"],
        "disabled_tags": ["anime"],
        "disabled_categories": ["hentai"],
        "format": "vertical",
        "min_likes": 25,
    })

    first = store.load(101)
    second = store.load(202)

    assert first["disabled_sources"] == ["civitai"]
    assert first["format"] == "vertical"
    assert first["min_likes"] == 25
    assert second == {
        "disabled_sources": [],
        "enabled_sources": [],
        "disabled_tags": [],
        "disabled_categories": [],
        "format": "any",
        "min_likes": 0,
        "show_previous_results": False,
        "hide_content": False,
    }


def test_hide_content_defaults_off_and_is_user_specific(tmp_path):
    store = UserPreferencesStore(tmp_path)
    assert store.load(101)["hide_content"] is False

    store.save(101, {"hide_content": True})
    assert store.load(101)["hide_content"] is True
    assert store.load(202)["hide_content"] is False

    legacy_file = tmp_path / "303.json"
    legacy_file.write_text('{"format": "any"}', encoding="utf-8")
    assert store.load(303)["hide_content"] is False

    store.save(404, {"hide_content": "true"})
    assert store.load(404)["hide_content"] is False


def test_previous_results_setting_is_persisted_per_user(tmp_path):
    store = UserPreferencesStore(tmp_path)
    store.save(101, {"show_previous_results": True})

    assert store.load(101)["show_previous_results"] is True
    assert store.load(202)["show_previous_results"] is False


def test_new_sources_tags_and_categories_are_enabled_by_default(tmp_path):
    prefs = UserPreferencesStore(tmp_path).load(101)

    assert item_enabled(prefs, "sources", "new-source") is True
    assert item_enabled(prefs, "sources", "civitai") is False
    assert item_enabled(prefs, "tags", "new-tag") is True
    assert item_enabled(prefs, "categories", "new-category") is True


def test_only_explicitly_disabled_items_are_excluded(tmp_path):
    store = UserPreferencesStore(tmp_path)
    store.save(101, {"disabled_sources": ["aibooru"], "disabled_tags": ["teen"]})
    prefs = store.load(101)

    assert item_enabled(prefs, "sources", "aibooru") is False
    assert item_enabled(prefs, "sources", "civitai") is False
    assert item_enabled(prefs, "tags", "teen") is False
    assert item_enabled(prefs, "tags", "milf") is True
    assert item_enabled(prefs, "categories", "anime") is True


def test_civitai_is_off_for_existing_users_until_they_explicitly_enable_it(tmp_path):
    store = UserPreferencesStore(tmp_path)
    store.save(101, {"disabled_sources": []})
    assert item_enabled(store.load(101), "sources", "civitai") is False
    assert item_enabled(store.load(202), "sources", "civitai") is False

    store.set_item_enabled(101, "sources", "civitai", True)
    assert item_enabled(UserPreferencesStore(tmp_path).load(101), "sources", "civitai") is True
    assert item_enabled(store.load(202), "sources", "civitai") is False

    store.set_item_enabled(101, "sources", "civitai", False)
    assert item_enabled(store.load(101), "sources", "civitai") is False


def test_preferences_toggle_values_case_insensitively_after_catalog_changes_case(tmp_path):
    store = UserPreferencesStore(tmp_path)
    store.save(101, {"disabled_tags": ["MILF"]})

    assert item_enabled(store.load(101), "tags", "milf") is False
    prefs = store.set_item_enabled(101, "tags", "milf", True)

    assert prefs["disabled_tags"] == []
    assert item_enabled(prefs, "tags", "milf") is True
