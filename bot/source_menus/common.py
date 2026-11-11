from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.source_menus.base import MenuContext, MenuDecision, MenuScreen


SEARCH_MODES = [
    ("new", "Новое"), ("top_day", "Топ за день"),
    ("top_week", "Топ за неделю"), ("top_month", "Топ за месяц"),
    ("hottest", "Горячее"), ("most_liked", "Больше лайков"),
    ("trending", "В тренде"),
]
SEARCH_MODE_LABELS = dict(SEARCH_MODES, site_default="Порядок сайта")


def source_order_modes(context: MenuContext) -> list[tuple[str, str]]:
    supported = set(context.capabilities.get("supported_orders", []))
    return [(mode, label) for mode, label in SEARCH_MODES if mode in supported] or [
        ("site_default", SEARCH_MODE_LABELS["site_default"])]


def build_standard_home(context: MenuContext) -> MenuScreen:
    rows = [[InlineKeyboardButton(text=label,
              callback_data=f"focus-mode:sources:{context.source_index}:{mode}")]
            for mode, label in source_order_modes(context)]
    rows.append([InlineKeyboardButton(text="Отмена", callback_data="settings:done")])
    return MenuScreen(f"Выберите сортировку для {context.site}:",
                      InlineKeyboardMarkup(inline_keyboard=rows))


def resolve_standard_action(action: str, context: MenuContext) -> MenuDecision:
    if action.startswith("sort:"):
        order = action.split(":", 1)[1]
        if order in dict(source_order_modes(context)):
            return MenuDecision("confirm", updates={"order": order})
    return MenuDecision("reject", error="Эта сортировка недоступна для источника.")
