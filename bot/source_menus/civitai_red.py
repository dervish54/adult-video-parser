"""Civitai Red owns its source screen and tag-search transitions."""
from dataclasses import replace
import secrets

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.source_menus.base import MenuDecision, MenuScreen
from bot.source_menus.common import (build_standard_home, resolve_standard_action,
                                     source_order_modes, SEARCH_MODE_LABELS)
from bot.source_menus.tag_catalog import build_tag_snapshot, load_pinned_tags
from services.search_preferences import build_search_filters


SITE = "civitai_red"


def _button(context, text, action):
    revision = context.state.get("source_menu_revision", "home")
    return InlineKeyboardButton(text=text, callback_data=f"source-menu:{SITE}:{revision}:{action}")


def build_home(context):
    screen = build_standard_home(context)
    rows = list(screen.keyboard.inline_keyboard)
    rows.insert(-1, [_button(context, "Теги", "tags")])
    return MenuScreen(screen.text, InlineKeyboardMarkup(inline_keyboard=rows))


def _tag_screen(context):
    snapshot = context.state["source_menu_snapshot"]
    page = context.state.get("source_menu_page", 0)
    selected = set(context.state.get("source_menu_selected", []))
    regular, pinned = snapshot["regular"], snapshot["pinned"]
    values = list(enumerate(regular[page * 10:(page + 1) * 10], start=page * 10))
    if page == 0:
        values += list(enumerate(pinned, start=len(regular)))
    rows = []
    for index, row in values:
        name = row["name"]
        rows.append([
            _button(context, "✅" if name in selected else "⬜",
                    f"tag:{'off' if name in selected else 'on'}:{index}"),
            _button(context, name, f"tag:pick:{index}"),
        ])
    navigation = []
    if page > 0:
        navigation.append(_button(context, "◀", f"page:{page-1}"))
    if page + 1 < snapshot["pages"]:
        navigation.append(_button(context, f"{page+1}/{snapshot['pages']} ▶", f"page:{page+1}"))
    if navigation:
        rows.append(navigation)
    rows.append([_button(context, "Подтвердить теги", "review")])
    rows.append([_button(context, "К источнику", "home")])
    metadata = snapshot.get("metadata") or {}
    window = (f"\nСчётчики: {metadata['start'][:10]} — {metadata['end'][:10]} (граница исключена)."
              if metadata.get("start") and metadata.get("end") else "\nНедельное окно счётчиков неизвестно.")
    text = (f"civitai_red: выберите теги. Страница {page+1}/{snapshot['pages']}.\n"
            "Слева — включить/выключить тег. Нажмите имя для поиска только по нему.\n"
            f"Выбрано: {len(selected)}. Объединение: ИЛИ." + window)
    if snapshot["pages"] < 10:
        text += "\nВ каталоге меньше 100 обычных тегов."
    return MenuScreen(text, InlineKeyboardMarkup(inline_keyboard=rows))


def review_keyboard(context):
    order = context.state.get("source_menu_order", "new")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Подтвердить поиск", callback_data="search:confirm"),
         InlineKeyboardButton(text="Отмена", callback_data="search:cancel")],
        [InlineKeyboardButton(text="Полная выгрузка", callback_data="search:full-export")],
        [_button(context, "Назад к тегам", "back")],
        [_button(context, f"Сортировка: {SEARCH_MODE_LABELS[order]}", "orders")],
    ])


def _review(context, updates=None):
    updates = updates or {}
    context = replace(context, state={**context.state, **updates})
    selected = context.state.get("source_menu_selected", [])
    if not selected:
        return MenuDecision("reject", error="Выберите хотя бы один тег.")
    order = context.state.get("source_menu_order", "new")
    filters = build_search_filters(context.preferences, [SITE], {}, order,
                                   {"kind": "sources", "value": SITE})
    filters["tags"] = list(selected)
    return MenuDecision("confirm", updates=updates, filters=filters,
                        screen=MenuScreen("", review_keyboard(context)))


def resolve_action(action, context):
    if action.startswith("sort:"):
        return resolve_standard_action(action, context)
    if action == "tags":
        try:
            pinned = load_pinned_tags()
            known_ids = {name.strip().casefold(): value
                         for name, value in context.source_catalog.get("tag_ids", {}).items()}
            for tag in pinned:
                if known_ids.get(tag["name"].casefold()) != tag["id"]:
                    raise ValueError(f"ID закреплённого тега {tag['name']} не совпадает со справочником.")
            snapshot = build_tag_snapshot(context.source_catalog.get("tags", []), pinned)
        except (ValueError, OSError) as exc:
            return MenuDecision("reject", error=f"Не удалось открыть теги: {exc}")
        snapshot["metadata"] = context.source_catalog.get("tag_count_snapshot", {})
        updates = {"source_menu_snapshot": snapshot, "source_menu_selected": [],
                   "source_menu_page": 0, "source_menu_order": "new",
                   "source_menu_revision": secrets.token_hex(4)}
        current = replace(context, state={**context.state, **updates})
        return MenuDecision("screen", _tag_screen(current), updates)
    if action == "home":
        return MenuDecision("home", build_home(context))
    if not context.state.get("source_menu_snapshot"):
        return MenuDecision("reject", error="Откройте меню тегов заново.")
    if action == "review":
        return _review(context)
    if action == "back":
        return MenuDecision("screen", _tag_screen(context),
                            {"source_menu_selected": list(context.state.get("source_menu_selected", []))})
    if action == "orders":
        rows = [[_button(context, label, f"order:{order}")]
                for order, label in source_order_modes(context)]
        rows.append([_button(context, "Назад", "review")])
        return MenuDecision("screen", MenuScreen("Выберите сортировку для выбранных тегов:",
                            InlineKeyboardMarkup(inline_keyboard=rows)))
    if action.startswith("order:"):
        order = action.split(":", 1)[1]
        if order not in dict(source_order_modes(context)):
            return MenuDecision("reject", error="Эта сортировка недоступна.")
        return _review(context, {"source_menu_order": order})
    if action.startswith("page:"):
        try:
            page = int(action.split(":", 1)[1])
            if not 0 <= page < context.state["source_menu_snapshot"]["pages"]:
                raise ValueError()
        except ValueError:
            return MenuDecision("reject", error="Этой страницы нет.")
        updates = {"source_menu_page": page}
        return MenuDecision("screen", _tag_screen(replace(context, state={**context.state, **updates})), updates)
    if action.startswith("tag:"):
        try:
            _, operation, value = action.split(":", 2)
            index = int(value)
            snapshot = context.state["source_menu_snapshot"]
            values = snapshot["regular"] + snapshot["pinned"]
            if operation not in {"on", "off", "pick"} or not 0 <= index < len(values):
                raise ValueError()
        except ValueError:
            return MenuDecision("reject", error="Этого тега нет в меню.")
        name = values[index]["name"]
        selected = list(context.state.get("source_menu_selected", []))
        if operation == "pick":
            return _review(context, {"source_menu_selected": [name]})
        if operation == "on" and name not in selected:
            selected.append(name)
        if operation == "off" and name in selected:
            selected.remove(name)
        updates = {"source_menu_selected": selected}
        return MenuDecision("screen", _tag_screen(replace(context, state={**context.state, **updates})), updates)
    return MenuDecision("reject", error="Неизвестное действие меню.")
