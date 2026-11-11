import asyncio
import datetime

from aiogram import Router, F, BaseMiddleware
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, CallbackQuery, InlineKeyboardMarkup,
                           InlineKeyboardButton, LinkPreviewOptions)

import logging
import time
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter, TelegramNetworkError

from bot.config import (PAGE_SIZE, REQUEST_TIMEOUT, ALLOWED_USER_IDS,
                        VALIDATE_LINKS)
from stores.sessions import load_session, save_session
from stores.preferences import UserPreferencesStore, item_enabled
from stores.shown_results import ShownResultsStore
from bot.rich_messages import SendRichMessage, build_rich_video_result_html
from bot.export import start_full_export
from stores.catalog_store import load_catalog
from services.catalog import normalize, top_source_tags
from services.search_preferences import build_search_filters, build_tag_search_filters
from services.catalog_job import _load_source_catalog
from services.merger import round_robin
from services.validator import filter_excluded, check_links
from services.search_pipeline import (dedupe_new_results, group_by_source,
                                     select_search_sources,
                                     advance_cursor, split_pending_page,
                                     drain_pending_page, result_url_key)
from services.source_page import fetch_source_page
from parsers.aibooru import AibooruParser
from parsers.madeporn import MadepornParser
from parsers.civitai import CivitaiParser
from parsers.civitaiarchive import CivitaiArchiveParser
from parsers.civitai_red import CivitaiRedParser
from parsers.createporn import CreatepornParser
from parsers.ourdream import OurDreamParser
from parsers.goloveai import GoLoveAIParser
from parsers.fapify import FapifyParser
from parsers.pornalchemy import PornAlchemyParser
from parsers.spicygen import SpicyGenParser
from parsers.seduced import SeducedParser
from parsers.stuffer import StufferParser

router = Router()
# Sources blocked before visual video verification stay out of the bot registry.
UNVERIFIED_SOURCES = {
    "promptchan": "Safe Mode and signup gates prevent visual video verification",
    "realfakegirls": "Tested public feeds contained images; no video resources found",
}
PARSERS = {
    "ourdream": OurDreamParser(timeout=REQUEST_TIMEOUT),
    "goloveai": GoLoveAIParser(timeout=REQUEST_TIMEOUT),
    "fapify": FapifyParser(timeout=REQUEST_TIMEOUT),
    "pornalchemy": PornAlchemyParser(timeout=REQUEST_TIMEOUT),
    "spicygen": SpicyGenParser(timeout=REQUEST_TIMEOUT),
    "seduced": SeducedParser(timeout=REQUEST_TIMEOUT),
    "madeporn": MadepornParser(timeout=REQUEST_TIMEOUT),
    "stuffer": StufferParser(timeout=REQUEST_TIMEOUT),
    "createporn": CreatepornParser(timeout=REQUEST_TIMEOUT),
    "civitai": CivitaiParser(timeout=REQUEST_TIMEOUT),
    "civitaiarchive": CivitaiArchiveParser(timeout=REQUEST_TIMEOUT),
    "civitai_red": CivitaiRedParser(timeout=REQUEST_TIMEOUT),
    "aibooru": AibooruParser(timeout=REQUEST_TIMEOUT),
}
log = logging.getLogger(__name__)
ALL_SOURCES = list(PARSERS)
DATE_PRESETS = {"today": "📅 Сегодня", "7d": "📅 7 дней", "30d": "📅 30 дней", "any": "📅 За всё время"}
from bot.source_menus.common import SEARCH_MODES, SEARCH_MODE_LABELS, source_order_modes
from bot.source_menus.base import MenuContext
from bot.source_menus.registry import SOURCE_MENUS
from bot.source_menus.router import handle_callback as handle_source_menu_callback

USER_PREFERENCES = UserPreferencesStore()
SHOWN_RESULTS = ShownResultsStore()
LAST_BOT_MESSAGE_IDS: dict[int, int] = {}
RICH_RESULT_TIMEOUT_SECONDS = 30


def _format_label(value: str) -> str:
    return {
        "any": "\u041b\u044e\u0431\u043e\u0439",
        "horizontal": "\u0413\u043e\u0440\u0438\u0437\u043e\u043d\u0442\u0430\u043b\u044c\u043d\u044b\u0439",
        "vertical": "\u0412\u0435\u0440\u0442\u0438\u043a\u0430\u043b\u044c\u043d\u044b\u0439",
    }.get(str(value).lower(), str(value))


def _enabled_label(enabled: bool) -> str:
    return "\u0432\u043a\u043b\u044e\u0447\u0451\u043d\u043e" if enabled else "\u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d\u043e"


def _settings_kind_label(kind: str) -> str:
    return {"categories": "\u041a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0438",
            "sources": "\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438"}.get(kind, kind)


def _match_mode_label(mode: str) -> str:
    return "\u0412\u0421\u0415 (\u0418)" if mode == "and" else "\u041b\u042e\u0411\u041e\u0419 (\u0418\u041b\u0418)"


def remember_bot_message(message: Message) -> Message:
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    message_id = getattr(message, "message_id", None)
    if chat_id is not None and message_id is not None:
        LAST_BOT_MESSAGE_IDS[chat_id] = message_id
    return message


async def show_control_message(message: Message, text: str, **kwargs) -> Message:
    """Edit the current bot message; an older button starts a new message."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    message_id = getattr(message, "message_id", None)
    if chat_id is not None and LAST_BOT_MESSAGE_IDS.get(chat_id) == message_id:
        try:
            await message.edit_text(text, **kwargs)
            return message
        except TelegramBadRequest:
            pass
    return remember_bot_message(await message.answer(text, **kwargs))


async def update_control_markup(message: Message, reply_markup: InlineKeyboardMarkup) -> Message:
    try:
        await message.edit_reply_markup(reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    return message


def apply_date_preset(filters: dict, preset: str) -> dict:
    f = dict(filters)
    today = datetime.date.today()
    if preset == "today":
        f["date_from"] = f["date_to"] = today.isoformat()
    elif preset == "7d":
        f["date_from"] = (today - datetime.timedelta(days=7)).isoformat()
        f["date_to"] = today.isoformat()
    elif preset == "30d":
        f["date_from"] = (today - datetime.timedelta(days=30)).isoformat()
        f["date_to"] = today.isoformat()
    else:
        f["date_from"] = f["date_to"] = ""
    f["date_preset"] = preset
    return f


def next_date_preset(current: str) -> str:
    order = list(DATE_PRESETS)
    return order[(order.index(current) + 1) % len(order)] if current in order else "today"


def default_filters() -> dict:
    return apply_date_preset({"sources": list(ALL_SOURCES), "min_likes": 0, "order": "score"}, "7d")


DEFAULT_FILTERS = default_filters()


def main_menu_keyboard(preferences: dict | None = None, sources: list[str] | None = None) -> InlineKeyboardMarkup:
    prefs = preferences or {}
    sources = sources or list(PARSERS)
    enabled_count = sum(item_enabled(prefs, "sources", source) for source in sources)
    mode_rows = [
        [InlineKeyboardButton(text=label, callback_data=f"mode:{mode}")]
        for mode, label in SEARCH_MODES
    ]
    settings = [
        [InlineKeyboardButton(text=f"\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438 ({enabled_count}/{len(sources)})", callback_data="settings:sources")],
        [InlineKeyboardButton(
            text=("\u0423\u0436\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0442\u044c"
                  if prefs.get("show_previous_results", False) else
                  "\u0423\u0436\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: \u0441\u043a\u0440\u044b\u0432\u0430\u0442\u044c"),
            callback_data="settings:previous_results")],
        [InlineKeyboardButton(
            text=("\u0421\u043a\u0440\u044b\u0432\u0430\u0442\u044c \u043a\u043e\u043d\u0442\u0435\u043d\u0442: \u2705"
                  if prefs.get("hide_content", False) else
                  "\u0421\u043a\u0440\u044b\u0432\u0430\u0442\u044c \u043a\u043e\u043d\u0442\u0435\u043d\u0442: \u2b1c"),
            callback_data="settings:hide_content")],
        [InlineKeyboardButton(text="\u0418\u0441\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0435\u0433\u0438", callback_data="settings:tags")],
        [InlineKeyboardButton(text="\u041f\u043e\u0438\u0441\u043a \u043f\u043e \u0442\u0435\u0433\u0430\u043c", callback_data="tag-search:start")],
        [InlineKeyboardButton(text="\u041a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u0438", callback_data="settings:categories")],
        [InlineKeyboardButton(text=f"\u0424\u043e\u0440\u043c\u0430\u0442: {_format_label(prefs.get('format', 'any'))}", callback_data="settings:format")],
        [InlineKeyboardButton(text=f"\u041c\u0438\u043d. \u043b\u0430\u0439\u043a\u043e\u0432: {prefs.get('min_likes', 0)}", callback_data="settings:min_likes")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=mode_rows + settings)


def tag_search_sources(parsers: dict, preferences: dict) -> list[str]:
    return [site for site, parser in parsers.items()
            if item_enabled(preferences, "sources", site)
            and (getattr(parser, "capabilities", {}) or {}).get("tags") not in (False, None)]


def tag_search_tags(site: str, source_catalog: dict, fallback_tags: list[str],
                    preferences: dict) -> list[str]:
    records = (source_catalog.get(site) or {}).get("tags") or []
    values = [str(row[0]) for row in records if isinstance(row, (list, tuple)) and row]
    if not values:
        values = list(fallback_tags[:30])
    disabled = {str(value).casefold() for value in preferences.get("disabled_tags", [])}
    return [value for value in dict.fromkeys(values)
            if value.casefold() not in disabled]


def tag_search_source_keyboard(sources: list[str]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=site, callback_data=f"tag-search:source:{index}")]
            for index, site in enumerate(sources)]
    rows.append([InlineKeyboardButton(text="\u0413\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tag_search_tags_keyboard(tags: list[str], selected: list[str],
                             page: int = 0, page_size: int = 10) -> InlineKeyboardMarkup:
    pages = max(1, (len(tags) + page_size - 1) // page_size)
    page = min(max(0, page), pages - 1)
    chosen = {tag.casefold() for tag in selected}
    rows = [[InlineKeyboardButton(
        text=f"{'✅' if value.casefold() in chosen else '⬜'} {value}",
        callback_data=f"tag-search:toggle:{index}")]
        for index, value in enumerate(tags[page * page_size:(page + 1) * page_size],
                                      start=page * page_size)]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀", callback_data=f"tag-search:page:{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages} ▶",
                                        callback_data=f"tag-search:page:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u0442\u0435\u0433\u0438", callback_data="tag-search:review")])
    rows.append([InlineKeyboardButton(text="\u041a \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0430\u043c", callback_data="tag-search:start")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tag_search_review_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Полная выгрузка", callback_data="search:full-export")],
        [InlineKeyboardButton(text="\u041d\u0430\u0447\u0430\u0442\u044c \u043f\u043e\u0438\u0441\u043a", callback_data="tag-search:confirm")],
        [InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434 \u043a \u0442\u0435\u0433\u0430\u043c", callback_data="tag-search:back")],
    ])


def format_video_result(video) -> str:
    if video.file_url:
        links = f"{video.file_url}\n{video.page_url}" if video.page_url else video.file_url
    else:
        links = f"{video.preview_url}\n{video.page_url}" if video.preview_url else video.page_url
    metadata_missing = getattr(video, "tag_metadata_available", None) is False
    unavailable = "недоступны через API" if metadata_missing else "—"
    tags = ", ".join(str(value) for value in (video.tags or [])) or unavailable
    categories = ", ".join(str(value) for value in (video.categories or [])) or unavailable
    metadata_note = (
        "\nПримечание: сайт не возвращает полный список тегов и категорий для этой выдачи."
        if metadata_missing else ""
    )
    return (f"🎬 {video.title}\n{links}\nИсточник: {video.site} | лайки: {video.likes}"
            f"\nТеги: {tags}\nКатегории: {categories}{metadata_note}")


def settings_keyboard(kind: str, values: list[str], preferences: dict,
                     page: int = 0, page_size: int = 10) -> InlineKeyboardMarkup:
    visible = values[:30] if kind == "categories" else values
    pages = max(1, (len(visible) + page_size - 1) // page_size)
    page = min(max(0, page), pages - 1)
    start = page * page_size
    rows = []
    for index, value in enumerate(visible[start:start + page_size], start=start):
        enabled = item_enabled(preferences, kind, value)
        state = "✅" if enabled else "⬜"
        rows.append([
            InlineKeyboardButton(text=state, callback_data=f"item-toggle:{kind}:{index}"),
            InlineKeyboardButton(text=str(value), callback_data=(
                f"item-toggle:{kind}:{index}" if kind == "tags"
                else f"item-search:{kind}:{index}")),
        ])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀", callback_data=f"items:page:{kind}:{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages} ▶", callback_data=f"items:page:{kind}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="\u0413\u043e\u0442\u043e\u0432\u043e", callback_data="settings:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def search_summary(filters: dict) -> str:
    labels = [SEARCH_MODE_LABELS.get(filters.get("order"), filters.get("order", "New").title())]
    lines = [
        f"Поиск: {labels[0]}",
        f"Источники: {', '.join(filters.get('sources', [])) or 'не выбраны'}",
        f"Теги (ИЛИ): {', '.join(filters.get('tags', [])) or 'не выбраны'}",
        f"Категории (ИЛИ): {', '.join(filters.get('categories', [])) or 'не выбраны'}",
        f"Формат: {_format_label(filters.get('format', 'any'))}",
        f"Минимум лайков: {filters.get('min_likes', 0)}",
        f"Кандидатов на источник: {filters.get('limit', 30)}; результатов на источник — до 10.",
    ]
    excluded_tags = filters.get("excluded_tags", [])
    excluded_categories = filters.get("excluded_categories", [])
    if excluded_tags or excluded_categories:
        lines.append(f"Исключённые теги/категории: {', '.join(excluded_tags + excluded_categories)}")
    category_filter_active = _category_filter_requires_source_support(filters)
    if category_filter_active:
        skipped_categories = [
            site for site in filters.get("sources", [])
            if not _category_filter_supported(site)
        ]
        if skipped_categories:
            lines.append("По фильтру категорий будут пропущены источники: " + ", ".join(skipped_categories))
    default_order = [
        site for site in filters.get("sources", [])
        if filters.get("order") != "site_default"
        and site in PARSERS
        and (getattr(PARSERS[site], "capabilities", {}) or {}).get("order") is False
    ]
    if default_order:
        labels = ["OurDream" if site == "ourdream" else site.title() for site in default_order]
        lines.append("Запрошенная сортировка недоступна; для этих источников используется порядок сайта: " + ", ".join(labels) + ".")
    approximations = []
    requested_order = filters.get("order", "")
    for site in filters.get("sources", []):
        capabilities = getattr(PARSERS.get(site), "capabilities", {}) or {}
        fallback = (capabilities.get("approximate_orders", {}) or {}).get(requested_order)
        if fallback:
            source = "Fapify" if site == "fapify" else site.title()
            mode = SEARCH_MODE_LABELS.get(requested_order, requested_order.title())
            approximations.append(f"{source} {mode} \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442 «{fallback}»")
    if approximations:
        lines.append("Приближённые сортировки: " + "; ".join(approximations) + ".")
    if "stuffer" in filters.get("sources", []) and (
        filters.get("categories") or filters.get("excluded_categories")
    ):
        if filters.get("order") == "new":
            lines.append(
                "Stuffer будет пропущен для режима «Новое»: фильтры категорий нельзя проверить."
            )
        elif filters.get("date_from") or filters.get("date_to"):
            lines.append(
                "Stuffer будет пропущен: фильтры категорий нельзя проверить для выбранного периода."
            )
        else:
            lines.append(
                "Stuffer: \u0432\u044b\u0434\u0430\u0447\u0430 \u043f\u043e \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u044f\u043c \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442 Top Viewed; \u043f\u043e\u0442\u043e\u043a Top Rated \u0434\u043b\u044f \u0432\u0438\u0434\u0435\u043e \u043f\u043e \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u044f\u043c \u043d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d."
            )
    return "\n".join(lines)


def _category_filter_supported(site: str) -> bool:
    capabilities = getattr(PARSERS.get(site), "capabilities", {}) or {}
    return capabilities.get("categories") in (True, "client", "server")


def _category_filter_requires_source_support(filters: dict) -> bool:
    # With OR, a verified positive tag match is sufficient even when this
    # source has no categories. Excluded categories always require support.
    return bool(filters.get("excluded_categories") or (
        filters.get("categories") and not filters.get("tags")
    ))


def confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Подтвердить поиск", callback_data="search:confirm"),
         InlineKeyboardButton(text="Отмена", callback_data="search:cancel")],
        [InlineKeyboardButton(text="Полная выгрузка", callback_data="search:full-export")],
    ])


class Search(StatesGroup):
    source_menu = State()
    tag_source = State()
    tag_choices = State()
    tag_review = State()
    tags = State()
    filters = State()
    confirmation = State()
    results = State()


def is_allowed(user_id: int) -> bool:
    return user_id in ALLOWED_USER_IDS


class AuthMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None or not is_allowed(user.id):
            if isinstance(event, Message):
                await event.answer("⛔ \u0414\u043e\u0441\u0442\u0443\u043f \u0437\u0430\u043a\u0440\u044b\u0442. \u041e\u0431\u0440\u0430\u0442\u0438\u0442\u0435\u0441\u044c \u043a \u0432\u043b\u0430\u0434\u0435\u043b\u044c\u0446\u0443 \u0437\u0430 \u0434\u043e\u0441\u0442\u0443\u043f\u043e\u043c.")
            elif isinstance(event, CallbackQuery):
                await event.answer("⛔ \u0414\u043e\u0441\u0442\u0443\u043f \u0437\u0430\u043a\u0440\u044b\u0442.", show_alert=True)
            return None
        return await handler(event, data)


router.message.middleware(AuthMiddleware())
router.callback_query.middleware(AuthMiddleware())


def _setting_values(kind: str) -> list[str]:
    if kind == "sources":
        return list(PARSERS)
    if kind == "tags":
        catalog = load_catalog()
        if isinstance(catalog.get("bot_tags"), list):
            return list(catalog["bot_tags"])
        return top_source_tags(_load_source_catalog(), list(PARSERS))
    catalog = load_catalog()
    return list(catalog.get("categories", []))[:30]


def _tag_wizard_values(site: str, user_id: int) -> list[str]:
    return tag_search_tags(site, _load_source_catalog(),
                           list(load_catalog().get("tags", [])),
                           USER_PREFERENCES.load(user_id))


def _menu_markup(user_id: int) -> InlineKeyboardMarkup:
    return main_menu_keyboard(USER_PREFERENCES.load(user_id), list(PARSERS))


async def _ask_search_confirmation(target, state: FSMContext, user_id: int,
                                   order: str, focused: dict | None = None) -> None:
    catalog = load_catalog()
    prefs = USER_PREFERENCES.load(user_id)
    filters = build_search_filters(prefs, list(PARSERS), catalog, order, focused)
    await state.update_data(tags=filters["tags"], filters=filters, cursors={}, focused=focused)
    await state.set_state(Search.confirmation)
    await show_control_message(target, search_summary(filters), reply_markup=confirmation_keyboard())


def _source_menu_context(site: str, state: dict | None = None, preferences: dict | None = None) -> MenuContext:
    parser = PARSERS.get(site)
    return MenuContext(site, list(PARSERS).index(site) if site in PARSERS else -1,
                       getattr(parser, "capabilities", {}) or {},
                       preferences or {}, state or {}, _load_source_catalog().get(site, {}))


def _source_order_modes(site: str) -> list[tuple[str, str]]:
    return source_order_modes(_source_menu_context(site))


def _focus_modes_keyboard(kind: str, index: int) -> InlineKeyboardMarkup:
    modes = SEARCH_MODES
    if kind == "sources":
        values = _setting_values(kind)
        if 0 <= index < len(values):
            site = values[index]
            return SOURCE_MENUS[site].build_home(_source_menu_context(site)).keyboard
        else:
            modes = [("site_default", SEARCH_MODE_LABELS["site_default"])]
    rows = [[InlineKeyboardButton(text=label, callback_data=f"focus-mode:{kind}:{index}:{mode}")]
            for mode, label in modes]
    rows.append([InlineKeyboardButton(text="Отмена", callback_data="settings:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("start", "search"))
async def cmd_main_menu(msg: Message, state: FSMContext):
    await state.clear()
    remember_bot_message(await msg.answer("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0440\u0435\u0436\u0438\u043c \u043f\u043e\u0438\u0441\u043a\u0430 \u0438\u043b\u0438 \u0438\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043b\u0438\u0447\u043d\u044b\u0435 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438:",
                                          reply_markup=_menu_markup(msg.from_user.id)))


@router.callback_query(F.data == "menu")
async def open_main_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_control_message(cb.message, "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0440\u0435\u0436\u0438\u043c \u043f\u043e\u0438\u0441\u043a\u0430 \u0438\u043b\u0438 \u0438\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043b\u0438\u0447\u043d\u044b\u0435 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438:",
                               reply_markup=_menu_markup(cb.from_user.id))
    await cb.answer()


@router.callback_query(F.data.startswith("mode:"))
async def mode_selected(cb: CallbackQuery, state: FSMContext):
    order = cb.data.split(":", 1)[1]
    await _ask_search_confirmation(cb.message, state, cb.from_user.id, order)
    await cb.answer()


@router.callback_query(F.data == "tag-search:start")
async def tag_search_start(cb: CallbackQuery, state: FSMContext):
    sources = tag_search_sources(PARSERS, USER_PREFERENCES.load(cb.from_user.id))
    await state.clear()
    await state.update_data(tag_search_sources=sources)
    await state.set_state(Search.tag_source)
    await show_control_message(cb.message, "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a \u0434\u043b\u044f \u043f\u043e\u0438\u0441\u043a\u0430 \u043f\u043e \u0442\u0435\u0433\u0443:",
                               reply_markup=tag_search_source_keyboard(sources))
    await cb.answer()


@router.callback_query(Search.tag_source, F.data.startswith("tag-search:source:"))
async def tag_search_choose_source(cb: CallbackQuery, state: FSMContext):
    index = int(cb.data.rsplit(":", 1)[1])
    sources = (await state.get_data()).get("tag_search_sources", [])
    if index < 0 or index >= len(sources):
        await cb.answer("\u0421\u043f\u0438\u0441\u043e\u043a \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u0417\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 \u043f\u043e\u0438\u0441\u043a \u043f\u043e \u0442\u0435\u0433\u0443 \u0437\u0430\u043d\u043e\u0432\u043e.", show_alert=True)
        return
    site = sources[index]
    tags = _tag_wizard_values(site, cb.from_user.id)
    if not tags:
        await cb.answer("\u0414\u043b\u044f \u044d\u0442\u043e\u0433\u043e \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0430 \u043d\u0435\u0442 \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b\u0445 \u0442\u0435\u0433\u043e\u0432 \u0434\u043b\u044f \u043f\u043e\u0438\u0441\u043a\u0430.", show_alert=True)
        return
    await state.update_data(tag_search_site=site, tag_search_selected=[], tag_search_page=0)
    await state.set_state(Search.tag_choices)
    await show_control_message(cb.message,
        f"{site}: choose tags, then confirm your selection. ⬜ unselected / ✅ selected.",
        reply_markup=tag_search_tags_keyboard(tags, []))
    await cb.answer()


@router.callback_query(Search.tag_choices, F.data.startswith("tag-search:toggle:"))
async def tag_search_toggle(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    tags = _tag_wizard_values(data.get("tag_search_site", ""), cb.from_user.id)
    index = int(cb.data.rsplit(":", 1)[1])
    if index < 0 or index >= len(tags):
        await cb.answer("\u0421\u043f\u0438\u0441\u043e\u043a \u0442\u0435\u0433\u043e\u0432 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0442\u0435\u0433 \u0438\u0437 \u0441\u043f\u0438\u0441\u043a\u0430.", show_alert=True)
        return
    value = tags[index]
    selected = list(data.get("tag_search_selected", []))
    if value in selected:
        selected.remove(value)
    else:
        selected.append(value)
    await state.update_data(tag_search_selected=selected)
    await update_control_markup(cb.message, reply_markup=tag_search_tags_keyboard(
        tags, selected, data.get("tag_search_page", 0)))
    await cb.answer(f"{value}: {_enabled_label(value in selected)}")


@router.callback_query(Search.tag_choices, F.data.startswith("tag-search:page:"))
async def tag_search_page(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    page = max(0, int(cb.data.rsplit(":", 1)[1]))
    tags = _tag_wizard_values(data.get("tag_search_site", ""), cb.from_user.id)
    await state.update_data(tag_search_page=page)
    await update_control_markup(cb.message, reply_markup=tag_search_tags_keyboard(
        tags, data.get("tag_search_selected", []), page))
    await cb.answer()


@router.callback_query(Search.tag_choices, F.data == "tag-search:review")
async def tag_search_review(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    site = data.get("tag_search_site", "")
    available = set(_tag_wizard_values(site, cb.from_user.id))
    selected = [tag for tag in data.get("tag_search_selected", []) if tag in available]
    if not selected:
        await cb.answer("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0432\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0445\u043e\u0442\u044f \u0431\u044b \u043e\u0434\u0438\u043d \u0442\u0435\u0433.", show_alert=True)
        return
    filters = build_tag_search_filters(USER_PREFERENCES.load(cb.from_user.id), site,
                                       selected)
    if not filters["sources"] or not filters["tags"]:
        await cb.answer("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0439 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a \u0438\u043b\u0438 \u0442\u0435\u0433\u0438 \u0431\u043e\u043b\u044c\u0448\u0435 \u043d\u0435 \u0432\u043a\u043b\u044e\u0447\u0435\u043d\u044b.", show_alert=True)
        return
    await state.update_data(tags=filters["tags"], filters=filters, cursors={},
                            pending_pages={}, seen_videos=[])
    await state.set_state(Search.tag_review)
    await show_control_message(cb.message, "\u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u0430\u0440\u0430\u043c\u0435\u0442\u0440\u044b \u043f\u043e\u0438\u0441\u043a\u0430 \u043f\u043e \u0442\u0435\u0433\u0430\u043c:\n" + search_summary(filters),
                               reply_markup=tag_search_review_keyboard())
    await cb.answer()


@router.callback_query(Search.tag_review, F.data == "tag-search:back")
async def tag_search_back(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    tags = _tag_wizard_values(data.get("tag_search_site", ""), cb.from_user.id)
    await state.set_state(Search.tag_choices)
    await show_control_message(cb.message, "\u0418\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0435 \u0442\u0435\u0433\u0438:", reply_markup=tag_search_tags_keyboard(
        tags, data.get("tag_search_selected", []), data.get("tag_search_page", 0)))
    await cb.answer()


@router.callback_query(Search.tag_review, F.data == "tag-search:confirm")
async def tag_search_confirm(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    data = await state.get_data()
    await state.set_state(Search.results)
    await show_control_message(cb.message, "\u0418\u0449\u0443 \u0432 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u043c \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0435 \u043f\u043e \u0442\u0435\u0433\u0430\u043c…")
    await run_search(cb.message, state, data["tags"], data["filters"], {},
                     user_id=cb.from_user.id)


@router.callback_query(F.data.startswith("focus-mode:"))
async def focused_mode_selected(cb: CallbackQuery, state: FSMContext):
    _, kind, index, order = cb.data.split(":", 3)
    values = _setting_values(kind)
    index = int(index)
    if index < 0 or index >= len(values):
        await cb.answer("\u042d\u0442\u043e\u0433\u043e \u044d\u043b\u0435\u043c\u0435\u043d\u0442\u0430 \u0443\u0436\u0435 \u043d\u0435\u0442 \u0432 \u043a\u0430\u0442\u0430\u043b\u043e\u0433\u0435.", show_alert=True)
        return
    if kind == "sources":
        decision = SOURCE_MENUS[values[index]].resolve_action(
            f"sort:{order}", _source_menu_context(values[index]))
        if decision.action == "reject":
            await cb.answer(decision.error, show_alert=True)
            return
    await _ask_search_confirmation(
        cb.message, state, cb.from_user.id, order,
        {"kind": kind, "value": values[index]},
    )
    await cb.answer()


@router.callback_query(F.data.startswith("settings:"))
async def open_settings(cb: CallbackQuery, state: FSMContext):
    kind = cb.data.split(":", 1)[1]
    prefs = USER_PREFERENCES.load(cb.from_user.id)
    if kind == "previous_results":
        prefs["show_previous_results"] = not prefs.get("show_previous_results", False)
        USER_PREFERENCES.save(cb.from_user.id, prefs)
        await update_control_markup(cb.message, reply_markup=_menu_markup(cb.from_user.id))
        value = "\u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0442\u044c" if prefs["show_previous_results"] else "\u0441\u043a\u0440\u044b\u0432\u0430\u0442\u044c"
        await cb.answer(f"\u0420\u0430\u043d\u0435\u0435 \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0435: {value}")
        return
    if kind == "hide_content":
        prefs["hide_content"] = not prefs.get("hide_content", False)
        USER_PREFERENCES.save(cb.from_user.id, prefs)
        await update_control_markup(cb.message, reply_markup=_menu_markup(cb.from_user.id))
        value = "\u0432\u043a\u043b\u044e\u0447\u0435\u043d\u043e" if prefs["hide_content"] else "\u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d\u043e"
        await cb.answer(f"\u0421\u043a\u0440\u044b\u0442\u0438\u0435 \u043a\u043e\u043d\u0442\u0435\u043d\u0442\u0430: {value}")
        return
    if kind == "format":
        values = ["any", "horizontal", "vertical"]
        prefs["format"] = values[(values.index(prefs.get("format", "any")) + 1) % len(values)]
        USER_PREFERENCES.save(cb.from_user.id, prefs)
        await update_control_markup(cb.message, reply_markup=_menu_markup(cb.from_user.id))
        await cb.answer(f"\u0424\u043e\u0440\u043c\u0430\u0442: {_format_label(prefs['format'])}")
        return
    if kind == "min_likes":
        values = [0, 10, 50, 100]
        current = prefs.get("min_likes", 0)
        prefs["min_likes"] = values[(values.index(current) + 1) % len(values)] if current in values else 0
        USER_PREFERENCES.save(cb.from_user.id, prefs)
        await update_control_markup(cb.message, reply_markup=_menu_markup(cb.from_user.id))
        await cb.answer(f"\u041c\u0438\u043d\u0438\u043c\u0443\u043c \u043b\u0430\u0439\u043a\u043e\u0432: {prefs['min_likes']}")
        return
    if kind == "done":
        await show_control_message(cb.message, "\u0413\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e:", reply_markup=_menu_markup(cb.from_user.id))
        await cb.answer()
        return
    if kind not in ("sources", "tags", "categories"):
        await cb.answer("\u041d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u0430\u044f \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430.", show_alert=True)
        return
    await state.update_data(settings_kind=kind, settings_page=0)
    description = ("\u0418\u0441\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0435\u0433\u0438 — ✅ \u0432\u043a\u043b\u044e\u0447\u0435\u043d\u044b / ⬜ \u0438\u0441\u043a\u043b\u044e\u0447\u0435\u043d\u044b. \u041d\u0430\u0436\u043c\u0438\u0442\u0435 \u043d\u0430 \u0442\u0435\u0433 \u0438\u043b\u0438 \u0435\u0433\u043e \u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0430\u0442\u0435\u043b\u044c, \u0447\u0442\u043e\u0431\u044b \u0438\u0437\u043c\u0435\u043d\u0438\u0442\u044c \u0441\u0442\u0430\u0442\u0443\u0441."
                   if kind == "tags" else
                   f"{_settings_kind_label(kind)} — ✅ \u0432\u043a\u043b\u044e\u0447\u0435\u043d\u044b / ⬜ \u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d\u044b. \u041d\u0430\u0436\u043c\u0438\u0442\u0435 \u043d\u0430 \u0437\u043d\u0430\u0447\u0435\u043d\u0438\u0435, \u0447\u0442\u043e\u0431\u044b \u0438\u0441\u043a\u0430\u0442\u044c \u0442\u043e\u043b\u044c\u043a\u043e \u043f\u043e \u043d\u0435\u043c\u0443.")
    await show_control_message(cb.message,
        description,
        reply_markup=settings_keyboard(kind, _setting_values(kind), prefs),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("items:page:"))
async def settings_page_nav(cb: CallbackQuery, state: FSMContext):
    _, _, kind, page = cb.data.split(":", 3)
    prefs = USER_PREFERENCES.load(cb.from_user.id)
    await state.update_data(settings_kind=kind, settings_page=int(page))
    await update_control_markup(cb.message, reply_markup=settings_keyboard(
        kind, _setting_values(kind), prefs, int(page)))
    await cb.answer()


@router.callback_query(F.data.startswith("item-toggle:"))
async def settings_item_toggle(cb: CallbackQuery, state: FSMContext):
    _, kind, index = cb.data.split(":", 2)
    values = _setting_values(kind)
    index = int(index)
    if index < 0 or index >= len(values):
        await cb.answer("\u042d\u0442\u043e\u0433\u043e \u044d\u043b\u0435\u043c\u0435\u043d\u0442\u0430 \u0443\u0436\u0435 \u043d\u0435\u0442 \u0432 \u043a\u0430\u0442\u0430\u043b\u043e\u0433\u0435.", show_alert=True)
        return
    prefs = USER_PREFERENCES.load(cb.from_user.id)
    value = values[index]
    USER_PREFERENCES.set_item_enabled(cb.from_user.id, kind, value,
                                      not item_enabled(prefs, kind, value))
    data = await state.get_data()
    page = data.get("settings_page", 0)
    await update_control_markup(cb.message, reply_markup=settings_keyboard(kind, values, USER_PREFERENCES.load(cb.from_user.id), page))
    await cb.answer(f"{value}: {_enabled_label(item_enabled(USER_PREFERENCES.load(cb.from_user.id), kind, value))}")


@router.callback_query(F.data.startswith("item-search:"))
async def settings_item_search(cb: CallbackQuery, state: FSMContext):
    _, kind, index = cb.data.split(":", 2)
    if kind == "tags":
        await cb.answer("\u0412\u043e\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0439\u0442\u0435\u0441\u044c \u043f\u043e\u0438\u0441\u043a\u043e\u043c \u043f\u043e \u0442\u0435\u0433\u0430\u043c \u0432 \u0433\u043b\u0430\u0432\u043d\u043e\u043c \u043c\u0435\u043d\u044e.", show_alert=True)
        return
    values = _setting_values(kind)
    index = int(index)
    if index < 0 or index >= len(values):
        await cb.answer("\u042d\u0442\u043e\u0433\u043e \u044d\u043b\u0435\u043c\u0435\u043d\u0442\u0430 \u0443\u0436\u0435 \u043d\u0435\u0442 \u0432 \u043a\u0430\u0442\u0430\u043b\u043e\u0433\u0435.", show_alert=True)
        return
    await state.update_data(focused={"kind": kind, "value": values[index]})
    if kind == "sources":
        site = values[index]
        updates = {"source_menu_site": site, "source_menu_revision": "home"}
        screen = SOURCE_MENUS[site].build_home(_source_menu_context(site, updates))
        shown = await show_control_message(cb.message, screen.text, reply_markup=screen.keyboard)
        await state.update_data(**updates, source_menu_message_id=shown.message_id)
        await cb.answer()
        return
    await show_control_message(cb.message, f"\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0441\u043e\u0440\u0442\u0438\u0440\u043e\u0432\u043a\u0443 \u0434\u043b\u044f {values[index]}:",
                               reply_markup=_focus_modes_keyboard(kind, index))
    await cb.answer()


@router.callback_query(F.data.startswith("source-menu:"))
async def source_menu_callback(cb: CallbackQuery, state: FSMContext):
    parts = cb.data.split(":", 3)
    site = parts[1] if len(parts) == 4 else ""
    if site not in PARSERS:
        await cb.answer("Источник недоступен.", show_alert=True)
        return
    context = _source_menu_context(site, await state.get_data(), USER_PREFERENCES.load(cb.from_user.id))
    await handle_source_menu_callback(cb, state, context,
        confirmation_state=Search.confirmation, menu_state=Search.source_menu,
        format_summary=search_summary)


@router.callback_query(Search.confirmation, F.data == "search:confirm")
async def confirm_search(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    data = await state.get_data()
    await state.set_state(Search.results)
    await cb.message.edit_text("\u0418\u0449\u0443 \u0432 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0445 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0430\u0445…", reply_markup=None)
    await run_search(cb.message, state, data.get("tags", []), data.get("filters", default_filters()), {},
                     user_id=cb.from_user.id)


@router.callback_query(Search.confirmation, F.data == "search:full-export")
@router.callback_query(Search.tag_review, F.data == "search:full-export")
async def start_full_export_from_confirmation(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    filters = data.get("filters")
    if not isinstance(filters, dict) or not filters.get("sources"):
        await cb.answer("Не найдены подтверждённые параметры поиска. Откройте поиск заново.",
                        show_alert=True)
        return
    preferences = USER_PREFERENCES.load(cb.from_user.id)
    excluded_urls = (set() if preferences.get("show_previous_results", False)
                     else SHOWN_RESULTS.load(cb.from_user.id))
    export_id = await start_full_export(
        cb,
        filters=filters,
        parsers=PARSERS,
        category_support={site: _category_filter_supported(site) for site in PARSERS},
        preferences=preferences,
        excluded_urls=excluded_urls,
        shown_results=SHOWN_RESULTS,
    )
    if export_id:
        await cb.message.edit_text(
            "Полная выгрузка запущена.\n" + search_summary(filters),
            reply_markup=None,
        )


@router.callback_query(Search.confirmation, F.data == "search:cancel")
async def cancel_search(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_control_message(cb.message, "\u041f\u043e\u0438\u0441\u043a \u043e\u0442\u043c\u0435\u043d\u0451\u043d.", reply_markup=_menu_markup(cb.from_user.id))
    await cb.answer()


def parse_tag_message(text: str, catalog: dict, mode: str = "or") -> tuple[list, list, str, list]:
    known = {normalize(t): t for t in catalog.get("tags", [])}
    included, excluded, rejected = [], [], []
    for raw in [p.strip() for p in text.split(",") if p.strip()]:
        low = raw.lower()
        if low in ("and", "or", "и", "или"):
            mode = "and" if low in ("and", "и") else "or"
            continue
        want_exclude = low.startswith("-") or low.startswith("!")
        bare = raw[1:] if raw[:1] in ("-", "!", "+") else raw
        key = normalize(bare)
        if key not in known:
            rejected.append(raw)
            continue
        target = excluded if want_exclude else included
        if known[key] not in target:
            target.append(known[key])
    return included, excluded, mode, rejected


def toggle_selection(selected: list, tag: str) -> list:
    return [t for t in selected if t != tag] if tag in selected else selected + [tag]


def toggle_exclusion(excluded: list, tag: str) -> list:
    return [t for t in excluded if t != tag] if tag in excluded else excluded + [tag]


def toggle_mode(mode: str) -> str:
    return "and" if mode == "or" else "or"


FILTER_KEYS = {"source", "sources", "min_likes", "likes", "date", "date_from", "from", "date_to", "to", "order"}


def parse_filter_message(text: str) -> tuple[dict, list]:
    upd, errors = {}, {}
    for raw in [p.strip() for p in text.split(",") if p.strip()]:
        if ":" not in raw:
            errors[raw] = "use key:value"
            continue
        key, _, val = raw.partition(":")
        key, val = key.strip().lower(), val.strip()
        if key not in FILTER_KEYS:
            errors[raw] = "unknown filter"
        elif key in ("source", "sources"):
            sites = [s.strip().lower() for s in val.replace("|", " ").split() if s.strip()]
            bad = [s for s in sites if s not in ALL_SOURCES]
            if bad:
                errors[raw] = f"unknown source(s): {', '.join(bad)}"
            else:
                upd["sources"] = sites
        elif key in ("min_likes", "likes"):
            if val.isdigit():
                upd["min_likes"] = int(val)
            else:
                errors[raw] = "min_likes must be a number"
        elif key == "date":
            if val in DATE_PRESETS:
                upd["date_preset"] = val
            else:
                errors[raw] = "date must be today|7d|30d|any"
        elif key in ("date_from", "from", "date_to", "to"):
            upd["date_from" if key in ("date_from", "from") else "date_to"] = val
        elif key == "order":
            if val in ("score", "favcount", "rank", "upvotes", "curated"):
                upd["order"] = val
            else:
                errors[raw] = "order must be score|favcount|rank|upvotes|curated"
    return upd, [f"{k} — {v}" for k, v in errors.items()]


TAGS_PER_PAGE = 10


def tag_page(tags: list, page: int, per_page: int = TAGS_PER_PAGE) -> list:
    start = page * per_page
    return tags[start:start + per_page]


def tags_keyboard(catalog_tags: list, selected: list, page: int = 0, excluded: list | None = None, mode: str = "or") -> InlineKeyboardMarkup:
    excluded = excluded or []
    rows = []
    for t in tag_page(catalog_tags, page):
        inc = "✅ " if t in selected else ""
        exc = "🚫" if t in excluded else ""
        rows.append([
            InlineKeyboardButton(text=f"{inc}{t}", callback_data=f"tag:{t}"),
            InlineKeyboardButton(text=exc or "🚫", callback_data=f"xtag:{t}"),
        ])
    total_pages = max(1, (len(catalog_tags) + TAGS_PER_PAGE - 1) // TAGS_PER_PAGE)
    mode_label = _match_mode_label(mode)
    nav = [InlineKeyboardButton(text=f"🔗 {mode_label} — нажмите, чтобы сменить", callback_data="mode")]
    if page > 0:
        nav.insert(0, InlineKeyboardButton(text="◀", callback_data=f"tags:page:{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="▶", callback_data=f"tags:page:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text="Готово ✅", callback_data="tags:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


CAPABILITY_NOTES = {
    "date": "нет фильтра по дате",
    "min_likes": "нет фильтра по лайкам",
    "order": "нет сортировки",
}


def source_label(site: str) -> str:
    caps = getattr(PARSERS.get(site), "capabilities", {}) or {}
    missing = [label for key, label in CAPABILITY_NOTES.items() if caps.get(key) is False]
    return site + (f" ({', '.join(missing)})" if missing else "")


def filters_keyboard(filters: dict) -> InlineKeyboardMarkup:
    rows = []
    for s in ALL_SOURCES:
        mark = "✅ " if s in filters.get("sources", []) else "⬜ "
        rows.append([InlineKeyboardButton(text=f"{mark}{source_label(s)}", callback_data=f"src:{s}")])
    rows.append([InlineKeyboardButton(text=DATE_PRESETS.get(filters.get("date_preset", "7d"), DATE_PRESETS["7d"]) + " — нажмите, чтобы сменить", callback_data="f:date")])
    rows.append([InlineKeyboardButton(text=f"👍 Минимум лайков: {filters.get('min_likes', 0)} (нажмите, чтобы сменить)", callback_data="likes")])
    rows.append([
        InlineKeyboardButton(text="🔍 Искать", callback_data="f:search"),
        InlineKeyboardButton(text="⏭ Пропустить (значения по умолчанию)", callback_data="f:skip"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(Search.tags, F.data.startswith("tag:"))
async def tag_toggle(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected = toggle_selection(data.get("selected", []), cb.data.split("tag:", 1)[1])
    await state.update_data(selected=selected)
    catalog = load_catalog()
    await update_control_markup(cb.message, reply_markup=tags_keyboard(
        catalog.get("tags", []), selected, data.get("tag_page", 0), data.get("excluded", []), data.get("match_mode", "or")))
    await cb.answer()


@router.callback_query(Search.tags, F.data.startswith("xtag:"))
async def tag_exclude(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    excluded = toggle_exclusion(data.get("excluded", []), cb.data.split("xtag:", 1)[1])
    await state.update_data(excluded=excluded)
    catalog = load_catalog()
    await update_control_markup(cb.message, reply_markup=tags_keyboard(
        catalog.get("tags", []), data.get("selected", []), data.get("tag_page", 0), excluded, data.get("match_mode", "or")))
    await cb.answer()


@router.callback_query(Search.tags, F.data == "mode")
async def tag_mode(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    mode = toggle_mode(data.get("match_mode", "or"))
    await state.update_data(match_mode=mode)
    catalog = load_catalog()
    await update_control_markup(cb.message, reply_markup=tags_keyboard(
        catalog.get("tags", []), data.get("selected", []), data.get("tag_page", 0), data.get("excluded", []), mode))
    await cb.answer(f"\u0420\u0435\u0436\u0438\u043c: {_match_mode_label(mode)}")


@router.callback_query(Search.tags, F.data.startswith("tags:page:"))
async def tags_page_nav(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    page = int(cb.data.split("tags:page:", 1)[1])
    await state.update_data(tag_page=page)
    catalog = load_catalog()
    await update_control_markup(cb.message, reply_markup=tags_keyboard(
        catalog.get("tags", []), data.get("selected", []), page, data.get("excluded", []), data.get("match_mode", "or")))
    await cb.answer()


@router.callback_query(Search.tags, F.data == "tags:done")
async def tags_done(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected = data.get("selected", [])
    if not selected:
        await cb.answer("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0432\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0445\u043e\u0442\u044f \u0431\u044b \u043e\u0434\u0438\u043d \u0442\u0435\u0433 ✅.", show_alert=True)
        return
    filters = default_filters()
    filters["match_mode"] = data.get("match_mode", "or")
    filters["excluded"] = data.get("excluded", [])
    await state.update_data(tags=selected, filters=filters)
    await state.set_state(Search.filters)
    await show_control_message(cb.message, "\u0428\u0430\u0433 2/3 — \u0444\u0438\u043b\u044c\u0442\u0440\u044b (\u0438\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043a\u043d\u043e\u043f\u043a\u0430\u043c\u0438 \u0438\u043b\u0438 \u043e\u0442\u043f\u0440\u0430\u0432\u044c\u0442\u0435, \u043d\u0430\u043f\u0440\u0438\u043c\u0435\u0440: `source:aibooru, min_likes:50`):", reply_markup=filters_keyboard(filters))
    await cb.answer()


@router.message(Search.tags)
async def tags_message(msg: Message, state: FSMContext):
    data = await state.get_data()
    catalog = load_catalog()
    included, excluded, mode, rejected = parse_tag_message(msg.text or "", catalog, data.get("match_mode", "or"))
    if not included:
        remember_bot_message(await msg.answer("\u0412 \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u0438 \u043d\u0435\u0442 \u0438\u0437\u0432\u0435\u0441\u0442\u043d\u044b\u0445 \u0442\u0435\u0433\u043e\u0432. \u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 ✅ \u0442\u0435\u0433\u0438 \u0438\u043b\u0438 \u0443\u043a\u0430\u0436\u0438\u0442\u0435 `+name` / `-name` \u0438\u0437 \u043a\u0430\u0442\u0430\u043b\u043e\u0433\u0430."))
        return
    note = f"\n⚠ skipped unknown: {', '.join(rejected)}" if rejected else ""
    filters = default_filters()
    filters["match_mode"] = mode
    filters["excluded"] = excluded
    exc_note = f"\n🚫 excluded: {', '.join(excluded)}" if excluded else ""
    await state.update_data(tags=included, filters=filters)
    await state.set_state(Search.filters)
    remember_bot_message(await msg.answer(
        f"\u0428\u0430\u0433 2/3 — \u0442\u0435\u0433\u0438: {', '.join(included)} (\u0440\u0435\u0436\u0438\u043c: {('И' if mode == 'and' else 'ИЛИ')}).{exc_note}{note}\n\u0424\u0438\u043b\u044c\u0442\u0440\u044b (\u0438\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043a\u043d\u043e\u043f\u043a\u0430\u043c\u0438 \u0438\u043b\u0438 \u043e\u0442\u043f\u0440\u0430\u0432\u044c\u0442\u0435, \u043d\u0430\u043f\u0440\u0438\u043c\u0435\u0440: `source:aibooru, min_likes:50`):",
        reply_markup=filters_keyboard(filters),
    ))


@router.callback_query(Search.filters, F.data.startswith("src:"))
async def filter_source_toggle(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    filters = data.get("filters", default_filters())
    filters["sources"] = toggle_selection(filters.get("sources", []), cb.data.split("src:", 1)[1])
    await state.update_data(filters=filters)
    await update_control_markup(cb.message, reply_markup=filters_keyboard(filters))
    await cb.answer()


@router.callback_query(Search.filters, F.data == "likes")
async def filter_likes_cycle(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    filters = data.get("filters", default_filters())
    steps = [0, 10, 50, 100]
    cur = filters.get("min_likes", 0)
    filters["min_likes"] = steps[(steps.index(cur) + 1) % len(steps)] if cur in steps else 0
    await state.update_data(filters=filters)
    await update_control_markup(cb.message, reply_markup=filters_keyboard(filters))
    await cb.answer()


@router.callback_query(Search.filters, F.data == "f:skip")
async def filters_skip(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await state.update_data(filters=default_filters())
    data = await state.get_data()
    await state.set_state(Search.results)
    await show_control_message(cb.message, "\u0428\u0430\u0433 3/3 — \u0438\u0441\u043a\u0430\u043d\u0438\u0435 \u0441 \u043f\u0430\u0440\u0430\u043c\u0435\u0442\u0440\u0430\u043c\u0438 \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e…")
    await run_search(cb.message, state, data.get("tags", []), default_filters(), {},
                     user_id=cb.from_user.id)


@router.callback_query(Search.filters, F.data == "f:search")
async def filters_go(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    data = await state.get_data()
    await state.set_state(Search.results)
    await show_control_message(cb.message, "\u0428\u0430\u0433 3/3 — \u0438\u0441\u043a\u0430\u043d\u0438\u0435…")
    await run_search(cb.message, state, data.get("tags", []), data.get("filters", default_filters()), {},
                     user_id=cb.from_user.id)


@router.callback_query(Search.filters, F.data == "f:date")
async def filter_date_cycle(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    filters = apply_date_preset(data.get("filters", default_filters()), next_date_preset(data.get("filters", {}).get("date_preset", "7d")))
    await state.update_data(filters=filters)
    await update_control_markup(cb.message, reply_markup=filters_keyboard(filters))
    await cb.answer(f"\u0414\u0430\u0442\u0430: {DATE_PRESETS[filters['date_preset']]}")


@router.message(Search.filters)
async def filters_message(msg: Message, state: FSMContext):
    data = await state.get_data()
    filters = data.get("filters", default_filters())
    upd, errors = parse_filter_message(msg.text or "")
    preset = upd.pop("date_preset", None)
    filters.update(upd)
    if preset:
        filters = apply_date_preset(filters, preset)
    elif "date_from" in upd or "date_to" in upd:
        filters["date_preset"] = "custom"
    await state.update_data(filters=filters)
    note = "\n⚠ " + "\n⚠ ".join(errors) if errors else ""
    span = f"{filters['date_from'] or '…'} → {filters['date_to'] or '…'}"
    remember_bot_message(await msg.answer(f"\u0424\u0438\u043b\u044c\u0442\u0440\u044b \u043e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u044b: \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438={','.join(filters['sources'])}, \u043c\u0438\u043d. \u043b\u0430\u0439\u043a\u043e\u0432={filters['min_likes']}, \u0434\u0430\u0442\u0430={span}.{note}\n\u041d\u0430\u0436\u043c\u0438\u0442\u0435 🔍 «\u0418\u0441\u043a\u0430\u0442\u044c», \u043a\u043e\u0433\u0434\u0430 \u0431\u0443\u0434\u0435\u0442\u0435 \u0433\u043e\u0442\u043e\u0432\u044b.", reply_markup=filters_keyboard(filters)))


@router.callback_query(F.data == "more")
async def more(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    data = await state.get_data()
    if not data.get("filters"):
        data = load_session(cb.message.chat.id)
        await state.update_data(**data)
    await run_search(cb.message, state, data.get("tags", []), data.get("filters", default_filters()),
                     data.get("cursors", {}), more=True, user_id=cb.from_user.id)


async def send_search_message(msg: Message, text: str, **kwargs):
    while True:
        try:
            return remember_bot_message(await msg.answer(text, **kwargs))
        except TelegramRetryAfter as exc:
            log.warning("Telegram flood limit: retrying search message in %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after)


async def send_rich_video_result(msg: Message, video, *, hide_content: bool):
    method = SendRichMessage(
        chat_id=msg.chat.id,
        rich_message={"html": build_rich_video_result_html(
            video, hide_content=hide_content)},
    )
    while True:
        try:
            return remember_bot_message(await asyncio.wait_for(
                msg.bot(method), timeout=RICH_RESULT_TIMEOUT_SECONDS))
        except TelegramRetryAfter as exc:
            log.warning("Telegram flood limit: retrying rich result in %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after)
        except (TelegramNetworkError, asyncio.TimeoutError) as exc:
            # A timed-out request can still be accepted by Telegram. Retrying it
            # with a second result message would duplicate the creative.
            log.warning("Rich result delivery is unconfirmed: %s", type(exc).__name__)
            return None
        except TelegramBadRequest as exc:
            log.warning("Rich result rejected; sending text without media preview: %s", exc)
            return await send_search_message(
                msg, format_video_result(video),
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )


async def run_search(msg: Message, state: FSMContext, tags, filters, cursors: dict,
                     more: bool = False, user_id: int | None = None):
    pages, new_cursors, errors, skipped, notes = {}, dict(cursors), [], [], []
    if user_id is None:
        user_id = getattr(getattr(msg, "from_user", None), "id", None)
    if user_id is None:
        user_id = getattr(getattr(msg, "chat", None), "id", 0)
    preferences = USER_PREFERENCES.load(user_id)
    excluded_urls = (set() if preferences.get("show_previous_results", False)
                     else SHOWN_RESULTS.load(user_id))
    state_data = await state.get_data()
    pending_pages = dict(state_data.get("pending_pages", {})) if more else {}
    requested = [s for s in filters.get("sources", ALL_SOURCES) if s in PARSERS]
    enabled, cursor_skips = select_search_sources(
        PARSERS, requested, filters, more=more,
        cursors=cursors if more else None,
        pending=pending_pages if more else None)
    skipped.extend(cursor_skips)
    candidate_filters = dict(filters)
    candidate_filters.setdefault("limit", 30)
    candidate_filters.setdefault("format", "any")

    async def one(site):
        nonlocal new_cursors
        if (pending_pages.get(site) or {}).get("videos"):
            pages[site], pending_pages[site] = drain_pending_page(
                pending_pages[site], excluded_urls=excluded_urls)
            if not pending_pages[site]["videos"]:
                new_cursors = advance_cursor(
                    new_cursors, site, pending_pages[site]["next_cursor"])
                pending_pages.pop(site)
            return
        t0 = time.monotonic()
        try:
            parser = PARSERS[site]
            result = await fetch_source_page(
                parser, tags, candidate_filters, cursors.get(site, ""),
                excluded_urls=excluded_urls,
                category_supported=_category_filter_supported(site),
            )
            if result.skip_reason:
                skipped.append(f"{site}: {result.skip_reason}")
                return
            notes.extend(f"{site}: {note}" for note in result.notes)
            pages[site], pending = split_pending_page(result.videos, result.next_cursor)
            if pending["videos"]:
                pending_pages[site] = pending
            else:
                new_cursors = advance_cursor(new_cursors, site, result.next_cursor)
            log.info("source %s: %d videos in %.1fs", site, len(pages[site]),
                     time.monotonic() - t0)
        except Exception as exc:
            log.warning("source %s failed after retries: %s", site, exc)
            errors.append(site)

    await asyncio.gather(*[one(s) for s in enabled])
    videos = group_by_source(pages, enabled)
    videos, seen_videos = dedupe_new_results(videos, state_data.get("seen_videos", []))
    if VALIDATE_LINKS and videos:
        before = len(videos)
        videos = await check_links(videos)
        if len(videos) < before:
            log.info("link validation dropped %d dead links", before - len(videos))
    if not videos and not more:
        details = "\n" + "\n".join(skipped + notes) if skipped or notes else ""
        message_text = "\u041f\u043e \u0432\u043a\u043b\u044e\u0447\u0451\u043d\u043d\u044b\u043c \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0430\u043c \u043f\u043e\u043a\u0430 \u043d\u0435\u0442 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u043e\u0432. \u0418\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 \u0438\u043b\u0438 \u043e\u0442\u043f\u0440\u0430\u0432\u044c\u0442\u0435 /start." + details
        if new_cursors or pending_pages:
            await state.update_data(cursors=new_cursors, seen_videos=seen_videos,
                                    pending_pages=pending_pages)
            save_session(msg.chat.id, {"tags": tags, "filters": filters,
                                       "cursors": new_cursors, "seen_videos": seen_videos,
                                       "pending_pages": pending_pages})
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u0415\u0449\u0451 ➡", callback_data="more")],
                [InlineKeyboardButton(text="\u0413\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e", callback_data="menu")],
            ])
            await send_search_message(msg, message_text, reply_markup=keyboard)
        else:
            await send_search_message(msg, message_text)
        return
    if not videos and more:
        await send_search_message(msg, "\u041d\u043e\u0432\u044b\u0445 \u0432\u0438\u0434\u0435\u043e \u043d\u0430 \u044d\u0442\u043e\u0439 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0435 \u043d\u0435\u0442. \u0418\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 \u0432 \u0433\u043b\u0430\u0432\u043d\u043e\u043c \u043c\u0435\u043d\u044e, \u0447\u0442\u043e\u0431\u044b \u043d\u0430\u0447\u0430\u0442\u044c \u043d\u043e\u0432\u044b\u0439 \u043f\u043e\u0438\u0441\u043a.")
    if notes:
        await send_search_message(msg, "\u041f\u0440\u0438\u043c\u0435\u0447\u0430\u043d\u0438\u044f \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432:\n" + "\n".join(dict.fromkeys(notes)))
    uncertain_deliveries = 0
    for v in videos:
        delivered = await send_rich_video_result(
            msg, v, hide_content=preferences.get("hide_content", False))
        if delivered is None:
            uncertain_deliveries += 1
            continue
        url_key = result_url_key(v)
        if url_key:
            SHOWN_RESULTS.add(user_id, url_key)
    if uncertain_deliveries:
        await send_search_message(msg, f"Доставка {uncertain_deliveries} результатов не подтверждена.")
    if errors:
        await send_search_message(msg, f"⚠ {', '.join(errors)}: \u0432\u044b\u0448\u043b\u043e \u0432\u0440\u0435\u043c\u044f \u043e\u0436\u0438\u0434\u0430\u043d\u0438\u044f; \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u044b \u043e\u0441\u0442\u0430\u043b\u044c\u043d\u044b\u0435 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u044b.")
    if skipped:
        await send_search_message(msg, "\u041f\u0440\u043e\u043f\u0443\u0449\u0435\u043d\u044b \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438:\n" + "\n".join(skipped))
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="\u0415\u0449\u0451 ➡", callback_data="more")],
        [InlineKeyboardButton(text="\u0413\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e", callback_data="menu")],
    ])
    await send_search_message(msg, "\u041f\u043e\u0438\u0441\u043a \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d — \u0434\u043e 10 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u043e\u0432 \u043d\u0430 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a. \u041a\u043d\u043e\u043f\u043a\u0430 «\u0415\u0449\u0451» \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442 \u044d\u0442\u043e\u0442 \u043f\u043e\u0438\u0441\u043a.", reply_markup=kb)
    await state.update_data(cursors=new_cursors, seen_videos=seen_videos,
                            pending_pages=pending_pages)
    save_session(msg.chat.id, {"tags": tags, "filters": filters,
                               "cursors": new_cursors, "seen_videos": seen_videos,
                               "pending_pages": pending_pages})
