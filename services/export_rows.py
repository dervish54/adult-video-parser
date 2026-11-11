"""Build the shared row model used by XLSX and Google Sheets exports."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from services.search_pipeline import result_url_key


ORDER_LABELS = {
    "new": "Новое",
    "top_day": "Топ за день",
    "top_week": "Топ за неделю",
    "top_month": "Топ за месяц",
    "hottest": "Горячее",
    "most_liked": "Больше лайков",
    "trending": "В тренде",
    "site_default": "Порядок сайта",
}
PREVIEW_WORKERS = 3


@dataclass(frozen=True)
class ExportRow:
    source: str
    order: str
    category: str
    tag: str
    media_url: str
    page_url: str
    preview_url: str


@dataclass
class ExportRowsResult:
    rows: list[ExportRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


async def build_export_rows(result, filters: dict, preview_store,
                            *, semaphore_factory: Callable = asyncio.Semaphore
                            ) -> ExportRowsResult:
    """Upload blurred previews once per URL and keep every media row on failure."""
    selected_tags = [str(value) for value in (filters.get("tags") or [])]
    selected_categories = [str(value) for value in (filters.get("categories") or [])]
    order = ORDER_LABELS.get(str(filters.get("order") or "new"),
                             str(filters.get("order") or "new"))
    tag_text = ", ".join(selected_tags)
    category_text = ", ".join(selected_categories)
    rows = []
    preview_tasks = {}
    semaphore = semaphore_factory(PREVIEW_WORKERS)
    notes = []

    async def upload(identity: str, video, site: str):
        if preview_store is None:
            return "", f"{site}: preview storage is unavailable"
        async with semaphore:
            try:
                url = str(await preview_store.upload_video_preview(video) or "")
                if not url.startswith("https://"):
                    return "", f"{site}: preview upload returned no secure URL"
                return url, ""
            except Exception as exc:
                return "", f"{site}: preview upload failed ({type(exc).__name__})"

    for site, videos in (result.videos_by_source or {}).items():
        for video in videos:
            source = str(getattr(video, "site", "") or site)
            identity = result_url_key(video)
            if identity and identity not in preview_tasks:
                preview_tasks[identity] = asyncio.create_task(
                    upload(identity, video, source))
            rows.append(ExportRow(
                source=source,
                order=order,
                category=category_text,
                tag=tag_text,
                media_url=str(getattr(video, "file_url", "") or ""),
                page_url=str(getattr(video, "page_url", "") or ""),
                preview_url="",
            ))

    completed = await asyncio.gather(*preview_tasks.values()) if preview_tasks else []
    preview_by_identity = {}
    for identity, (url, note) in zip(preview_tasks, completed):
        preview_by_identity[identity] = url
        if note:
            notes.append(note)

    row_index = 0
    for site, videos in (result.videos_by_source or {}).items():
        for video in videos:
            identity = result_url_key(video)
            rows[row_index] = ExportRow(
                **{
                    **rows[row_index].__dict__,
                    "preview_url": preview_by_identity.get(identity, ""),
                }
            )
            row_index += 1

    return ExportRowsResult(rows=rows, notes=list(dict.fromkeys(notes)))
