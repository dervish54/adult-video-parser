"""Execute decisions from source modules without embedding their screen layouts."""
from aiogram.exceptions import TelegramBadRequest

from bot.source_menus.registry import SOURCE_MENUS


async def handle_callback(cb, state, context, *, confirmation_state, menu_state,
                          format_summary):
    try:
        prefix, site, revision, action = cb.data.split(":", 3)
    except (ValueError, AttributeError):
        await cb.answer("Неверная кнопка. Откройте меню источника заново.", show_alert=True)
        return
    data = context.state
    if (prefix != "source-menu" or site not in SOURCE_MENUS or site != context.site
            or site != data.get("source_menu_site")
            or revision != data.get("source_menu_revision")
            or cb.message.message_id != data.get("source_menu_message_id")):
        await cb.answer("Это меню устарело. Откройте источник заново.", show_alert=True)
        return
    decision = SOURCE_MENUS[site].resolve_action(action, context)
    if decision.action == "reject":
        await cb.answer(decision.error, show_alert=True)
        return
    updates = dict(decision.updates)
    if decision.action == "confirm":
        if decision.filters is None:
            await cb.answer("Не найдены параметры поиска.", show_alert=True)
            return
        updates.update(tags=decision.filters["tags"], filters=decision.filters,
                       cursors={}, pending_pages={}, seen_videos=[],
                       focused={"kind": "sources", "value": site})
        text = format_summary(decision.filters)
        next_state = confirmation_state
    else:
        text = decision.screen.text
        next_state = menu_state
    try:
        await cb.message.edit_text(text, reply_markup=decision.screen.keyboard)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            await cb.answer("Не удалось обновить меню. Откройте источник заново.", show_alert=True)
            return
    await state.update_data(**updates)
    await state.set_state(next_state)
    await cb.answer()
