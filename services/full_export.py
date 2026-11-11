"""Helpers for bounded collection of complete per-source result sets."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from parsers.base import Video
from services.search_pipeline import result_url_key
from services.source_page import fetch_source_page


METRIC_ORDER = ("likes", "views", "downloads")
EXPORT_PAGE_SIZE = 30
EXPORT_MAX_PAGES = 1000
EXPORT_SOURCE_TIMEOUT_SECONDS = 15 * 60
EXPORT_PAGE_DELAY_MIN_SECONDS = 0.4
EXPORT_PAGE_DELAY_MAX_SECONDS = 0.8


@dataclass
class FullExportResult:
    videos_by_source: dict[str, list[Video]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    completion_by_source: dict[str, str] = field(default_factory=dict)
    metric_by_source: dict[str, str | None] = field(default_factory=dict)


def _metric_value(video: Video, metric: str) -> int | None:
    value = getattr(video, metric, None)
    available = getattr(video, f"{metric}_metadata_available", None)
    if available is False or value is None:
        return None
    try:
        numeric = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if available is True or numeric != 0:
        return numeric
    return None


def source_metric(videos: list[Video]) -> str | None:
    """Choose the first media metric with at least one verified value."""
    return next((metric for metric in METRIC_ORDER
                 if any(_metric_value(video, metric) is not None for video in videos)), None)


def sort_by_source_metric(videos: list[Video], metric: str | None) -> list[Video]:
    """Sort descending by one media metric; unknowns go last, ties stay stable."""
    if metric not in METRIC_ORDER:
        return list(videos)
    return sorted(videos, key=lambda video: (
        _metric_value(video, metric) is None,
        -(_metric_value(video, metric) or 0),
    ))


async def collect_full_export(
    parsers: dict,
    filters: dict,
    *,
    excluded_urls: set[str],
    category_support: dict[str, bool],
    max_per_source: int = 500,
    max_pages: int = EXPORT_MAX_PAGES,
    source_timeout_seconds: float = EXPORT_SOURCE_TIMEOUT_SECONDS,
    sleep: Callable = asyncio.sleep,
    monotonic: Callable = time.monotonic,
    uniform: Callable = random.uniform,
    progress_callback: Callable | None = None,
) -> FullExportResult:
    """Collect up to the limit from each selected source, one cursor at a time."""
    if max_per_source < 1 or max_pages < 1 or source_timeout_seconds <= 0:
        raise ValueError("Export limits must be positive")
    snapshot = dict(filters or {})
    snapshot["sources"] = list(snapshot.get("sources") or [])
    snapshot["tags"] = list(snapshot.get("tags") or [])
    snapshot["categories"] = list(snapshot.get("categories") or [])
    snapshot["excluded_tags"] = list(snapshot.get("excluded_tags") or [])
    snapshot["excluded_categories"] = list(snapshot.get("excluded_categories") or [])
    snapshot["limit"] = EXPORT_PAGE_SIZE

    selected = set(snapshot["sources"])
    source_order = [site for site in parsers if site in selected]
    output = FullExportResult()
    seen_urls = set()

    for site in source_order:
        parser = parsers[site]
        source_videos = []
        cursor = ""
        seen_cursors = {cursor}
        started_at = monotonic()
        page_count = 0
        completion = "complete"

        while len(source_videos) < max_per_source:
            if page_count >= max_pages:
                completion = "partial"
                output.errors[site] = f"page limit reached ({max_pages})"
                break
            remaining = source_timeout_seconds - (monotonic() - started_at)
            if remaining <= 0:
                completion = "partial"
                output.errors[site] = "source time limit reached"
                break
            try:
                page = await asyncio.wait_for(
                    fetch_source_page(
                        parser, snapshot["tags"], snapshot, cursor,
                        excluded_urls=set(excluded_urls or set()),
                        category_supported=bool(category_support.get(site, False)),
                        sleep=sleep,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                completion = "partial"
                output.errors[site] = "source time limit reached"
                break
            except Exception as exc:
                completion = "partial"
                output.errors[site] = f"page request failed ({type(exc).__name__})"
                break

            page_count += 1
            output.notes.extend(f"{site}: {note}" for note in page.notes)
            if page.skip_reason:
                completion = "skipped"
                output.errors[site] = page.skip_reason
                if progress_callback is not None:
                    await progress_callback({
                        "site": site, "count": len(source_videos),
                        "page": page_count, "status": completion,
                    })
                break

            for video in page.videos:
                identity = result_url_key(video)
                if identity and identity in seen_urls:
                    continue
                if identity:
                    seen_urls.add(identity)
                source_videos.append(video)
                if len(source_videos) >= max_per_source:
                    completion = "limit"
                    break
            if progress_callback is not None:
                await progress_callback({
                    "site": site, "count": len(source_videos),
                    "page": page_count, "status": completion,
                })
            if completion == "limit":
                break

            next_cursor = str(page.next_cursor or "")
            if not next_cursor:
                completion = "complete"
                break
            if next_cursor in seen_cursors:
                completion = "partial"
                output.errors[site] = "cursor repeated; pagination stopped"
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
            await sleep(uniform(EXPORT_PAGE_DELAY_MIN_SECONDS,
                                EXPORT_PAGE_DELAY_MAX_SECONDS))

        metric = source_metric(source_videos)
        ranked = sort_by_source_metric(source_videos, metric)
        output.videos_by_source[site] = ranked
        output.metric_by_source[site] = metric
        output.completion_by_source[site] = completion
        if site == "aibooru" and metric == "likes":
            output.notes.append(f"{site}: ranking uses post score as a likes proxy")

    return output
