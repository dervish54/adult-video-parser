"""Run bounded full exports and deliver their XLSX and private Google Sheet."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from aiogram.types import BufferedInputFile

from services.export_rows import build_export_rows
from services.full_export import collect_full_export
from services.google_sheets_export import (
    GoogleSheetsExportError,
    GoogleSheetsExporter,
    load_google_export_config,
)
from services.imagekit_previews import ImageKitPreviewStore
from services.search_pipeline import result_url_key
from services.xlsx_export import build_xlsx
from stores.shown_results import ShownResultsStore


log = logging.getLogger(__name__)
MAX_ACTIVE_EXPORTS = 2
MAX_ACTIVE_EXPORTS_PER_USER = 1
STATUS_DIRECTORY = "exports"
_ACTIVE_BY_USER: dict[int, asyncio.Task] = {}
_ACTIVE_TASKS: set[asyncio.Task] = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _status_path(data_dir: str | Path, user_id: int) -> Path:
    return Path(data_dir) / STATUS_DIRECTORY / f"{int(user_id)}.json"


def _write_status(data_dir: str | Path, user_id: int, value: dict) -> None:
    path = _status_path(data_dir, user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    temporary.replace(path)


def recover_interrupted_exports(data_dir: str | Path = "data") -> int:
    """Mark jobs interrupted by a process restart without replaying API calls."""
    folder = Path(data_dir) / STATUS_DIRECTORY
    if not folder.is_dir():
        return 0
    recovered = 0
    for path in folder.glob("*.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(value, dict) or value.get("status") != "running":
            continue
        value["status"] = "interrupted"
        value["updated_at"] = _now()
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            temporary.replace(path)
        except OSError:
            log.exception("Could not mark an interrupted export status")
            continue
        recovered += 1
    return recovered


def _safe_error(error: Exception) -> str:
    if isinstance(error, GoogleSheetsExportError):
        return str(error)
    return type(error).__name__


async def _maybe_await(value):
    if hasattr(value, "__await__"):
        return await value
    return value


async def execute_full_export(
    *,
    bot,
    chat_id: int,
    user_id: int,
    export_id: str,
    filters: dict,
    parsers: dict,
    category_support: dict[str, bool],
    preferences: dict,
    excluded_urls: set[str],
    data_dir: str | Path = "data",
    collector: Callable = collect_full_export,
    rows_builder: Callable = build_export_rows,
    xlsx_builder: Callable = build_xlsx,
    google_exporter=None,
    google_config: dict | None = None,
    preview_store=None,
    shown_results=None,
) -> dict:
    """Execute an export from immutable user settings and preserve partial work."""
    request_filters = copy.deepcopy(filters or {})
    request_preferences = copy.deepcopy(preferences or {})
    excluded_snapshot = set(excluded_urls or set())
    status = {
        "export_id": export_id,
        "status": "running",
        "started_at": _now(),
        "updated_at": _now(),
        "spreadsheet_id": "",
    }
    _write_status(data_dir, user_id, status)
    google_error = ""
    destination = None
    exporter = google_exporter
    config = google_config
    google_ready = False

    try:
        try:
            if config is None:
                config = load_google_export_config(Path(data_dir))
            if exporter is None:
                exporter = GoogleSheetsExporter(
                    credentials_path=Path(data_dir) / "google_service_account.json")
            await exporter.preflight()
            google_ready = True
        except Exception as exc:
            google_error = _safe_error(exc)
            log.warning("Google export preflight failed: %s", google_error)

        if preview_store is None:
            try:
                preview_store = ImageKitPreviewStore.from_env()
            except Exception:
                preview_store = None

        progress_message = None
        try:
            progress_message = await bot.send_message(
                chat_id, "Полная выгрузка запущена. Сбор идёт по выбранным источникам.")
        except Exception:
            progress_message = None
        last_progress_at = 0.0

        async def update_progress(progress: dict) -> None:
            nonlocal last_progress_at
            now = time.monotonic()
            if progress_message is None or now - last_progress_at < 5:
                return
            last_progress_at = now
            edit = getattr(progress_message, "edit_text", None)
            if edit is None:
                return
            site = str(progress.get("site") or "")
            count = int(progress.get("count") or 0)
            try:
                await edit(f"Полная выгрузка: {site} — собрано {count} видео.")
            except Exception:
                pass

        result = await _maybe_await(collector(
            parsers, request_filters,
            excluded_urls=excluded_snapshot,
            category_support=copy.deepcopy(category_support),
            progress_callback=update_progress,
        ))

        if not any(result.videos_by_source.values()):
            status.update(status="empty", updated_at=_now(),
                          completion_by_source=result.completion_by_source,
                          errors=result.errors)
            _write_status(data_dir, user_id, status)
            await bot.send_message(chat_id, "В выбранных источниках нет результатов для выгрузки.")
            return {"status": "empty", "result": result}

        built = await _maybe_await(rows_builder(result, request_filters, preview_store))
        rows = list(built.rows)
        notes = list(result.notes) + list(built.notes)
        if not rows:
            status.update(status="empty", updated_at=_now(),
                          completion_by_source=result.completion_by_source,
                          errors=result.errors)
            _write_status(data_dir, user_id, status)
            await bot.send_message(chat_id, "После подготовки не осталось строк для выгрузки.")
            return {"status": "empty", "result": result}

        workbook = await asyncio.to_thread(xlsx_builder, rows)
        if google_ready:
            try:
                destination = await exporter.create_private_google_sheet(
                    rows, user_id=user_id, export_id=export_id, config=config)
                status["spreadsheet_id"] = destination.spreadsheet_id
                status["updated_at"] = _now()
                _write_status(data_dir, user_id, status)
            except Exception as exc:
                if isinstance(exc, GoogleSheetsExportError):
                    status["spreadsheet_id"] = exc.spreadsheet_id or ""
                google_error = _safe_error(exc)
                notes.append(f"Google Таблица не создана: {google_error}")
                log.warning("Google export failed: %s", google_error)
        elif google_error:
            notes.append(f"Google Таблица не подготовлена: {google_error}")

        delivered = False
        delivery_errors = []
        try:
            file = BufferedInputFile(workbook, filename=f"video-export-{export_id}.xlsx")
            await bot.send_document(
                chat_id, file,
                caption=f"Полная выгрузка: {len(rows)} строк. ID: {export_id}",
            )
            delivered = True
        except Exception as exc:
            delivery_errors.append(f"XLSX: {_safe_error(exc)}")

        if destination is not None:
            try:
                await bot.send_message(
                    chat_id,
                    f"Приватная Google Таблица: {destination.spreadsheet_url}",
                    disable_web_page_preview=True,
                )
                delivered = True
            except Exception as exc:
                delivery_errors.append(f"Google Таблица: {_safe_error(exc)}")

        counts = [
            f"{site}: {len(videos)} ({result.completion_by_source.get(site, 'complete')})"
            for site, videos in result.videos_by_source.items()
        ]
        message_lines = ["Выгрузка завершена.", *counts]
        if result.errors:
            message_lines.append("Ошибки источников: " + "; ".join(
                f"{site}: {reason}" for site, reason in result.errors.items()))
        if notes:
            message_lines.append("Примечания: " + "; ".join(dict.fromkeys(notes)))
        if delivery_errors:
            message_lines.append("Не удалось доставить: " + "; ".join(delivery_errors))
        if not delivered:
            message_lines.insert(0, "Артефакты созданы, но Telegram не подтвердил доставку.")
        try:
            await bot.send_message(chat_id, "\n".join(message_lines))
        except Exception:
            log.warning("Could not send full-export completion message")

        if delivered:
            history = shown_results or ShownResultsStore()
            for videos in result.videos_by_source.values():
                for video in videos:
                    key = result_url_key(video)
                    if key:
                        history.add(user_id, key)

        final_status = "complete" if delivered and not result.errors and not google_error else (
            "partial" if delivered else "failed")
        status.update(
            status=final_status,
            updated_at=_now(),
            row_count=len(rows),
            completion_by_source=result.completion_by_source,
            errors=result.errors,
            delivery_errors=delivery_errors,
        )
        _write_status(data_dir, user_id, status)
        return {"status": final_status, "result": result, "rows": rows,
                "spreadsheet_id": status["spreadsheet_id"],
                "google_error": google_error}
    except asyncio.CancelledError:
        status.update(status="interrupted", updated_at=_now())
        _write_status(data_dir, user_id, status)
        raise
    except Exception as exc:
        status.update(status="failed", updated_at=_now(), error=_safe_error(exc))
        _write_status(data_dir, user_id, status)
        log.exception("Full export failed")
        try:
            await bot.send_message(chat_id, f"Полная выгрузка завершилась с ошибкой: {_safe_error(exc)}")
        except Exception:
            pass
        return {"status": "failed", "error": _safe_error(exc)}


async def start_full_export(
    callback,
    *,
    filters: dict,
    parsers: dict,
    category_support: dict[str, bool],
    preferences: dict,
    excluded_urls: set[str],
    runner: Callable = execute_full_export,
    data_dir: str | Path = "data",
    shown_results=None,
) -> str | None:
    """Reserve a per-user slot before the first await, then start the job."""
    user_id = int(callback.from_user.id)
    current = _ACTIVE_BY_USER.get(user_id)
    if current is not None and not current.done():
        await callback.answer("Выгрузка уже выполняется.", show_alert=True)
        return None
    if len([task for task in _ACTIVE_TASKS if not task.done()]) >= MAX_ACTIVE_EXPORTS:
        await callback.answer("Сейчас выполняются две выгрузки. Попробуйте позже.",
                              show_alert=True)
        return None

    export_id = uuid.uuid4().hex
    filters_snapshot = copy.deepcopy(filters or {})
    preferences_snapshot = copy.deepcopy(preferences or {})
    excluded_snapshot = set(excluded_urls or set())
    chat_id = int(callback.message.chat.id)
    task = asyncio.create_task(runner(
        bot=callback.bot,
        chat_id=chat_id,
        user_id=user_id,
        export_id=export_id,
        filters=filters_snapshot,
        parsers=parsers,
        category_support=copy.deepcopy(category_support),
        preferences=preferences_snapshot,
        excluded_urls=excluded_snapshot,
        data_dir=data_dir,
        shown_results=shown_results,
    ))
    _ACTIVE_BY_USER[user_id] = task
    _ACTIVE_TASKS.add(task)

    def clear_slot(done_task):
        _ACTIVE_TASKS.discard(done_task)
        if _ACTIVE_BY_USER.get(user_id) is done_task:
            _ACTIVE_BY_USER.pop(user_id, None)
        if not done_task.cancelled():
            try:
                error = done_task.exception()
            except Exception:
                error = None
            if error:
                log.error("Export task ended unexpectedly", exc_info=error)

    task.add_done_callback(clear_slot)
    await callback.answer("Полная выгрузка запущена.")
    return export_id


async def shutdown_exports() -> None:
    tasks = list(_ACTIVE_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
