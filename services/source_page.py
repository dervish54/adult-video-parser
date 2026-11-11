"""Fetch and apply the shared client-side rules to one source page."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx

from bot.config import SOURCE_RETRIES
from parsers.base import SearchResult
from services.search_pipeline import filter_candidates


PAGE_RETRY_DELAY_SECONDS = 1.5
PREVIEW_TIMEOUT_SECONDS = 5.0


def _category_filter_requires_support(filters: dict) -> bool:
    return bool(filters.get("excluded_categories") or (
        filters.get("categories") and not filters.get("tags")
    ))


async def _preview_bytes(videos: list, client_factory) -> dict[str, bytes]:
    unknown = [video for video in videos
               if not getattr(video, "is_landscape", None) in (True, False)
               and not (getattr(video, "width", None) and getattr(video, "height", None))
               and getattr(video, "preview_url", "")]
    if not unknown:
        return {}

    async with client_factory(
        timeout=PREVIEW_TIMEOUT_SECONDS,
        follow_redirects=True,
    ) as client:
        async def fetch(video):
            try:
                response = await client.get(video.preview_url)
                if (response.status_code == 200
                        and response.headers.get("content-type", "").startswith("image/")):
                    identity = getattr(video, "file_url", "") or getattr(video, "page_url", "")
                    return identity, response.content
            except httpx.HTTPError:
                return None
            return None

        results = await asyncio.gather(*(fetch(video) for video in unknown))
    return {identity: data for item in results if item
            for identity, data in [item] if identity}


async def fetch_source_page(
    parser,
    tags: list[str],
    filters: dict,
    cursor: str,
    *,
    excluded_urls: set[str],
    category_supported: bool,
    sleep: Callable = asyncio.sleep,
    preview_client_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient,
) -> SearchResult:
    """Fetch one parser page, retaining cursor state after client-side filtering."""
    query_filters = dict(filters or {})
    query_filters.setdefault("limit", 30)
    query_filters.setdefault("format", "any")
    capabilities = getattr(parser, "capabilities", {}) or {}
    if (_category_filter_requires_support(query_filters) and not category_supported):
        return SearchResult([], next_cursor=cursor,
                            skip_reason="category filter unsupported or unverified")
    if query_filters.get("min_likes", 0) and capabilities.get("min_likes") is False:
        return SearchResult([], next_cursor=cursor,
                            skip_reason="likes filter unsupported")

    attempts = max(1, 1 + SOURCE_RETRIES)
    for attempt in range(attempts):
        try:
            result = await parser.search(tags, query_filters, cursor)
            notes = list(getattr(result, "notes", []) or [])
            skip_reason = str(getattr(result, "skip_reason", "") or "")
            if skip_reason:
                return SearchResult([], getattr(result, "next_cursor", cursor),
                                    skip_reason, notes)
            candidates = list(getattr(result, "videos", []) or [])[:query_filters["limit"]]
            orientation_data = {}
            if query_filters["format"] in ("horizontal", "vertical"):
                orientation_data = await _preview_bytes(candidates, preview_client_factory)
            videos, filter_reason = filter_candidates(
                candidates,
                query_filters,
                orientation_data,
                max_results=query_filters["limit"],
                excluded_urls=excluded_urls,
            )
            return SearchResult(
                videos,
                next_cursor=str(getattr(result, "next_cursor", "") or ""),
                skip_reason=filter_reason,
                notes=notes,
            )
        except Exception:
            if attempt + 1 >= attempts:
                raise
            await sleep(PAGE_RETRY_DELAY_SECONDS)

    return SearchResult([], next_cursor=cursor)
