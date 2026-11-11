from bot.source_menus import civitai_red as menu
from bot.source_menus.base import MenuContext
import pytest


@pytest.fixture(autouse=True)
def pinned_fixture(monkeypatch):
    monkeypatch.setattr(menu, "load_pinned_tags", lambda: [
        {"name": "makeup", "id": 2193}, {"name": "kneeling", "id": 3571}])


def context(state=None):
    return MenuContext("civitai_red", 11,
                       {"supported_orders": ["new", "top_day", "top_week", "top_month"]},
                       {"format": "any", "min_likes": 0}, state or {},
                       {"tags": [[f"tag{i}", 1000-i, i] for i in range(120)],
                        "tag_ids": {"makeup": 2193, "kneeling": 3571}})


def opened_context():
    initial = menu.resolve_action("tags", context())
    return context(initial.updates)


def test_red_has_extra_tags_button_without_losing_sort_buttons():
    home = menu.build_home(context())
    texts = [b.text for row in home.keyboard.inline_keyboard for b in row]
    assert texts == ["Новое", "Топ за день", "Топ за неделю", "Топ за месяц", "Теги", "Отмена"]


def test_new_menu_starts_empty_has_ten_rows_and_two_pins_only_on_first_page():
    decision = menu.resolve_action("tags", context())
    assert decision.updates["source_menu_selected"] == []
    rows = decision.screen.keyboard.inline_keyboard
    tag_rows = [r for r in rows if r[0].callback_data.split(":")[-3] == "tag"]
    assert len(tag_rows) == 12
    assert all(len(row) == 2 for row in tag_rows)
    assert all(row[0].text == "⬜" for row in tag_rows)
    assert [rows[10][1].text, rows[11][1].text] == ["makeup", "kneeling"]
    last = menu.resolve_action("page:9", context(decision.updates))
    assert len([r for r in last.screen.keyboard.inline_keyboard if len(r) == 2 and "tag:" in r[0].callback_data]) == 10
    assert "10/10" in last.screen.text


def test_on_off_is_idempotent_and_name_picks_only_one_before_search():
    opened = opened_context()
    on = menu.resolve_action("tag:on:0", opened)
    assert on.screen.keyboard.inline_keyboard[0][0].text == "✅"
    assert on.screen.keyboard.inline_keyboard[0][0].callback_data.endswith("tag:off:0")
    state = {**opened.state, **on.updates}
    again = menu.resolve_action("tag:on:0", context(state))
    assert again.updates["source_menu_selected"] == ["tag0"]
    pick = menu.resolve_action("tag:pick:1", context(state))
    assert pick.action == "confirm"
    assert pick.filters["sources"] == ["civitai_red"]
    assert pick.filters["tags"] == ["tag1"]
    off = menu.resolve_action("tag:off:0", context(state))
    assert off.updates["source_menu_selected"] == []


def test_review_uses_or_and_returns_to_same_page_and_selection():
    opened = opened_context()
    state = {**opened.state, "source_menu_selected": ["tag0", "kneeling"], "source_menu_page": 4}
    decision = menu.resolve_action("review", context(state))
    assert decision.filters["tags"] == ["tag0", "kneeling"]
    assert decision.filters["match_mode"] == "or"
    texts = [b.text for row in menu.review_keyboard(context(state)).inline_keyboard for b in row]
    assert "Полная выгрузка" in texts and "Назад к тегам" in texts
    back = menu.resolve_action("back", context(state))
    assert "5/10" in back.screen.text
    assert back.updates["source_menu_selected"] == ["tag0", "kneeling"]


def test_empty_review_and_invalid_indices_do_not_start_broad_search():
    opened = opened_context()
    for action in ("review", "tag:pick:-1", "tag:pick:102", "page:10"):
        assert menu.resolve_action(action, opened).action == "reject"


def test_sort_change_preserves_tags_and_rejects_unavailable_mode():
    opened = opened_context()
    state = {**opened.state, "source_menu_selected": ["makeup"]}
    decision = menu.resolve_action("order:top_week", context(state))
    assert decision.filters["order"] == "top_week"
    assert decision.filters["tags"] == ["makeup"]
    assert menu.resolve_action("order:trending", context(state)).action == "reject"


def test_pin_name_id_mismatch_is_rejected_before_opening_menu(monkeypatch):
    monkeypatch.setattr(menu, "load_pinned_tags", lambda: [{"name": "makeup", "id": 3571}])
    decision = menu.resolve_action("tags", context())
    assert decision.action == "reject"
    assert "ID" in decision.error
