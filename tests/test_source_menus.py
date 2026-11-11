import pytest

from bot import wizard


EXPECTED = {
    "ourdream": ["site_default"], "goloveai": ["site_default"],
    "fapify": ["new", "most_liked", "trending"],
    "pornalchemy": ["new"], "spicygen": ["new", "most_liked", "trending"],
    "seduced": ["new", "top_week", "top_month", "hottest", "most_liked"],
    "madeporn": ["new", "top_day", "top_week", "top_month"],
    "stuffer": ["new", "top_day", "hottest", "most_liked"],
    "createporn": ["new", "top_week", "top_month", "hottest"],
    "civitai": ["new", "top_day", "top_week", "top_month"],
    "civitaiarchive": ["new", "top_week", "top_month"],
    "civitai_red": ["new", "top_day", "top_week", "top_month"],
    "aibooru": ["new", "top_day", "top_week", "top_month"],
}


@pytest.mark.parametrize("site,orders", EXPECTED.items())
def test_source_menu_retains_exact_available_sort_actions(site, orders):
    index = list(wizard.PARSERS).index(site)
    keyboard = wizard._focus_modes_keyboard("sources", index)
    callbacks = [b.callback_data for row in keyboard.inline_keyboard for b in row
                 if b.callback_data.startswith("focus-mode:")]
    assert callbacks == [f"focus-mode:sources:{index}:{order}" for order in orders]
    assert keyboard.inline_keyboard[-1][0].text == "Отмена"


def test_source_screen_is_owned_by_a_separate_module_for_each_source():
    from bot.source_menus.registry import SOURCE_MENUS
    assert set(SOURCE_MENUS) == set(EXPECTED)
    for site, module in SOURCE_MENUS.items():
        assert module.__name__ == f"bot.source_menus.{site}"


def test_changing_one_source_screen_does_not_change_other_source(monkeypatch):
    from bot.source_menus.registry import SOURCE_MENUS
    before = wizard._focus_modes_keyboard("sources", 0).model_dump()
    monkeypatch.setattr(SOURCE_MENUS["civitai_red"], "build_home",
                        lambda context: None)
    assert wizard._focus_modes_keyboard("sources", 0).model_dump() == before
