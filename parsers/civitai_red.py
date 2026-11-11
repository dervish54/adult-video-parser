"""Civitai Red video feed through its Site REST API."""
import asyncio
import json
import os
import random
import time
from datetime import date, datetime, timedelta

import httpx

from parsers.base import BaseParser, SearchResult, Video

API_URL = "https://civitai.red/api/v1/images"
TAG_URL = "https://civitai.red/api/trpc/tag.getAll"
SITE_URL = "https://civitai.red"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PAGE_SIZE = 30
XXX_BROWSING_LEVEL = 16
CATALOG_PAGE_SIZE = 100
API_ATTEMPTS = 3
RETRY_BASE_SECONDS = 0.5
RETRY_MAX_SECONDS = 8.0
REQUEST_MIN_INTERVAL = 0.35
REQUEST_JITTER = (0.05, 0.2)
MAX_TAG_QUERIES = 6
MAX_BLOCKLIST_PAGES = 50
MAX_LOLI_TAG_PAGES = 10
MAX_CATEGORY_PAGES = 50
TRANSIENT_STATUSES = {408, 425, 429, 500, 502, 503, 504}

CATEGORY_IDS = {
    "ANIMAL": 111768,
    "ANIME": 4,
    "BEACH": 5998,
    "CARTOON": 5186,
    "CAT": 5132,
    "COMICS": 2397,
    "COSPLAY": 334,
    "CYBERPUNK": 499,
    "DOG": 2539,
    "DRAGON": 5499,
    "ELF": 2040,
    "FANTASY": 5207,
    "FURRY": 5140,
    "MAID": 6976,
    "MANGA": 413,
    "MECHA": 482,
    "MONSTER": 5668,
    "PORTRAIT": 1441,
    "REALISTIC": 5248,
    "ROBOT": 6594,
    "SELFIE": 1949,
    "STEAMPUNK": 1776,
}
CATEGORY_NAMES = {value: key for key, value in CATEGORY_IDS.items()}

ORDER_SPECS = {
    "new": ("Newest", "AllTime"),
    "recent": ("Newest", "AllTime"),
    "date": ("Newest", "AllTime"),
    "top_day": ("Most Reactions", "Day"),
    "top_week": ("Most Reactions", "Week"),
    "top_month": ("Most Reactions", "Month"),
    "hottest": ("Most Reactions", "Day"),
    "trending": ("Most Reactions", "Week"),
    "most_liked": ("Most Reactions", "AllTime"),
    "score": ("Most Reactions", "AllTime"),
    "upvotes": ("Most Reactions", "AllTime"),
}
APPROXIMATE_ORDERS = {
    "hottest": "Most Reactions за день",
    "trending": "Most Reactions за неделю",
    "most_liked": "Most Reactions; сортировка не только по лайкам",
}
DATE_PRESET_DAYS = {"today": 0, "7d": 6, "30d": 29}
TAG_SEEDS = list("abcdefghijklmnopqrstuvwxyz0123456789")


def parse_tag_payload(payload: dict) -> list[dict]:
    result = payload.get("result") if isinstance(payload, dict) else None
    data = result.get("data") if isinstance(result, dict) else None
    body = data.get("json", data) if isinstance(data, dict) else data
    items = body.get("items", body) if isinstance(body, dict) else body
    return [item for item in (items or []) if isinstance(item, dict)]


def has_browsing_level(item: dict, required_mask: int) -> bool:
    level = item.get("browsingLevel") if isinstance(item, dict) else None
    return (
        isinstance(level, int)
        and not isinstance(level, bool)
        and isinstance(required_mask, int)
        and not isinstance(required_mask, bool)
        and required_mask > 0
        and (level & required_mask) == required_mask
    )


def parse_item(raw: dict, tags: list[str] | None = None,
               categories: list[str] | None = None) -> Video:
    image_id = raw.get("id")
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    likes = stats.get("likeCount")
    width, height = raw.get("width"), raw.get("height")
    try:
        width = int(width) if width is not None else None
    except (TypeError, ValueError):
        width = None
    try:
        height = int(height) if height is not None else None
    except (TypeError, ValueError):
        height = None
    likes_available = False
    try:
        likes = int(likes) if likes is not None else 0
        likes_available = "likeCount" in stats and stats.get("likeCount") is not None
    except (TypeError, ValueError):
        likes = 0
    title = str(meta.get("prompt") or "").strip()[:80]
    thumbnail = raw.get("thumbnail") if isinstance(raw.get("thumbnail"), dict) else {}
    preview_url = str(thumbnail.get("url") or "").strip()
    return Video(
        site="civitai_red",
        file_url=str(raw.get("url") or ""),
        page_url=f"{SITE_URL}/images/{image_id}" if image_id else "",
        preview_url=preview_url,
        title=title or f"Civitai Red #{image_id}",
        tags=list(tags or []),
        categories=list(categories or []),
        likes=likes,
        date=str(raw.get("createdAt") or ""),
        width=width,
        height=height,
        tag_metadata_available=False,
        likes_metadata_available=likes_available,
    )


def is_usable(raw: dict) -> bool:
    if not isinstance(raw, dict) or raw.get("type") != "video" or not raw.get("url"):
        return False
    if raw.get("nsfwLevel") == "Blocked":
        return False
    level = raw.get("browsingLevel")
    if isinstance(level, (int, float)):
        return level >= 4
    return raw.get("nsfwLevel") in {"Mature", "X"}


def build_params(filters: dict, tag_ids: list[int] | None = None,
                 cursor: str = "", limit: int = PAGE_SIZE) -> dict:
    filters = filters or {}
    order = str(filters.get("order") or "new")
    sort, period = ORDER_SPECS.get(order, ORDER_SPECS["new"])
    safe_limit = max(0, min(PAGE_SIZE, int(limit)))
    params = {
        "limit": safe_limit,
        "sort": sort,
        "period": period,
        "type": "video",
        "browsingLevel": XXX_BROWSING_LEVEL,
    }
    ids = [int(value) for value in (tag_ids or []) if str(value).isdigit()]
    if ids:
        params["tags"] = ",".join(str(value) for value in ids)
    if cursor:
        params["cursor"] = cursor
    return params


def _date_bounds(filters: dict, today: date | None = None) -> tuple[date | None, date | None]:
    today = today or date.today()
    preset = filters.get("date_preset")
    days = DATE_PRESET_DAYS.get(preset)
    start = today - timedelta(days=days) if days is not None else None
    end = None
    for key, which in (("date_from", "start"), ("date_to", "end")):
        value = filters.get(key)
        if not value:
            continue
        try:
            parsed = datetime.strptime(str(value), "%Y-%m-%d").date()
        except ValueError:
            continue
        if which == "start":
            start = parsed
        else:
            end = parsed
    return start, end


def _within_date_bounds(raw: dict, bounds: tuple[date | None, date | None]) -> bool:
    start, end = bounds
    if start is None and end is None:
        return True
    try:
        created = datetime.fromisoformat(
            str(raw.get("createdAt") or "").replace("Z", "+00:00")
        ).date()
    except ValueError:
        return False
    return (start is None or created >= start) and (end is None or created <= end)


class CivitaiRedParser(BaseParser):
    site = "civitai_red"
    capabilities = {
        "catalog_tags_complete": False,
        "tags": "server",
        "and_or": "server",
        "exclusions": False,
        "categories": True,
        "date": "client",
        "min_likes": "client",
        "format": "client",
        "order": True,
        "supported_orders": ["new", "top_day", "top_week", "top_month"],
        "cursor": True,
        "approximate_orders": APPROXIMATE_ORDERS,
    }

    def __init__(self, timeout: float = 10.0, token: str | None = None):
        self.timeout = timeout
        self._token = token if token is not None else os.environ.get("CIVITAI_API_TOKEN", "")
        self._tag_cache: dict[str, int] = {}
        self._request_lock = asyncio.Lock()
        self._last_request_at = 0.0

    def _client(self) -> httpx.AsyncClient:
        headers = {"User-Agent": UA, "Referer": f"{SITE_URL}/", "Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return httpx.AsyncClient(timeout=self.timeout, headers=headers, follow_redirects=True)

    async def _sleep(self, delay: float) -> None:
        await asyncio.sleep(delay)

    @staticmethod
    def _retry_delay(attempt: int, retry_after: str | None = None) -> float:
        if retry_after:
            try:
                return max(0.0, float(retry_after)) + random.uniform(0.05, 0.5)
            except ValueError:
                pass
        ceiling = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** attempt))
        return random.uniform(ceiling / 2, ceiling * 1.5)

    async def _request_json(self, client: httpx.AsyncClient, method: str,
                            url: str, **kwargs) -> dict:
        for attempt in range(API_ATTEMPTS):
            async with self._request_lock:
                if self._last_request_at:
                    elapsed = time.monotonic() - self._last_request_at
                    delay = max(0.0, REQUEST_MIN_INTERVAL - elapsed)
                    delay += random.uniform(*REQUEST_JITTER)
                    await self._sleep(delay)
                try:
                    response = await client.request(method, url, **kwargs)
                except httpx.TransportError:
                    self._last_request_at = time.monotonic()
                    if attempt + 1 >= API_ATTEMPTS:
                        raise
                    response = None
                else:
                    self._last_request_at = time.monotonic()
            if response is None:
                await self._sleep(self._retry_delay(attempt))
                continue
            if response.status_code in TRANSIENT_STATUSES:
                if attempt + 1 >= API_ATTEMPTS:
                    response.raise_for_status()
                await self._sleep(self._retry_delay(
                    attempt, response.headers.get("Retry-After")
                ))
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError("Civitai Red API retries exhausted")

    async def _post_tags(self, client: httpx.AsyncClient, query: str,
                         limit: int = 200, page: int = 1) -> list[dict]:
        payload = {"json": {
            "query": query,
            "limit": limit,
            "types": [],
            "nsfw": True,
            "page": page,
        }}
        response = await self._request_json(client, "POST", TAG_URL, json=payload)
        return parse_tag_payload(response)

    async def _resolve_tag_id(self, client: httpx.AsyncClient, name: str) -> int | None:
        normalized = name.strip().casefold()
        if normalized in self._tag_cache:
            return self._tag_cache[normalized]
        rows = await self._post_tags(client, name, limit=50)
        exact = next((row for row in rows
                      if str(row.get("name") or "").strip().casefold() == normalized), None)
        if not exact or not isinstance(exact.get("id"), int):
            return None
        self._tag_cache[normalized] = exact["id"]
        return exact["id"]

    async def _loli_tag_ids(self, client: httpx.AsyncClient) -> list[int]:
        found: set[int] = set()
        page_signatures: set[tuple[int, ...]] = set()
        pages_without_new_ids = 0
        for page in range(1, MAX_LOLI_TAG_PAGES + 1):
            rows = await self._post_tags(client, "loli", limit=200, page=page)
            page_ids = tuple(sorted({
                row["id"] for row in rows if isinstance(row.get("id"), int)
            }))
            if page_ids:
                if page_ids in page_signatures:
                    raise RuntimeError("repeated page during loli tag check")
                page_signatures.add(page_ids)

            new_ids = set(page_ids) - found
            if new_ids:
                found.update(new_ids)
                pages_without_new_ids = 0
            else:
                pages_without_new_ids += 1

            if pages_without_new_ids >= 2:
                if not found:
                    raise RuntimeError("loli tag records unavailable")
                return sorted(found)

        raise RuntimeError("loli tag pagination limit reached before completion")

    async def _blocked_video_ids(self, client: httpx.AsyncClient, filters: dict,
                                 tag_ids: list[int]) -> set[int]:
        blocked: set[int] = set()
        cursor = ""
        seen_cursors = set()
        for _ in range(MAX_BLOCKLIST_PAGES):
            params = build_params(filters, tag_ids=tag_ids, cursor=cursor, limit=PAGE_SIZE)
            params["limit"] = CATALOG_PAGE_SIZE
            body = await self._request_json(client, "GET", API_URL, params=params)
            page_items = body.get("items", []) or []
            for item in page_items:
                if is_usable(item) and isinstance(item.get("id"), int):
                    blocked.add(item["id"])
            next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
            if not next_cursor:
                if len(page_items) >= CATALOG_PAGE_SIZE:
                    raise RuntimeError("loli block page may be truncated")
                return blocked
            if next_cursor in seen_cursors:
                raise RuntimeError("repeated cursor during loli block check")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise RuntimeError("loli block check exceeded pagination limit")

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        filters = filters or {}
        candidate_limit = max(0, min(PAGE_SIZE, int(filters.get("limit", PAGE_SIZE))))
        if candidate_limit == 0:
            return SearchResult([])
        if filters.get("excluded_tags"):
            return SearchResult([], skip_reason="tag metadata unavailable; exclusions cannot be verified")
        if filters.get("excluded_categories"):
            return SearchResult([], skip_reason="category metadata unavailable; exclusions cannot be verified")

        selected_tags = list(filters.get("tags") or tags or [])
        selected_categories = list(filters.get("categories") or [])
        selected_tags = list(dict.fromkeys(str(tag).strip() for tag in selected_tags if str(tag).strip()))
        if len(selected_tags) > 1 and not selected_categories:
            return await self._search_tag_union(selected_tags, filters, cursor, candidate_limit)
        if len(selected_tags) + len(selected_categories) > 1:
            return SearchResult([], skip_reason="multiple tag/category matches cannot be mapped to each result")

        selected_tag = str(selected_tags[0]).strip() if selected_tags else ""
        selected_category = str(selected_categories[0]).strip() if selected_categories else ""
        selection = selected_tag or selected_category
        if selected_category:
            tag_id = CATEGORY_IDS.get(selected_category.upper())
        elif selected_tag:
            async with self._client() as client:
                tag_id = await self._resolve_tag_id(client, selected_tag)
        else:
            tag_id = None

        if selection and tag_id is None:
            return SearchResult([], skip_reason="selected tag/category ID could not be resolved")

        async with self._client() as client:
            params = build_params(filters, tag_ids=[tag_id] if tag_id else [],
                                  cursor=cursor, limit=candidate_limit)
            body = await self._request_json(client, "GET", API_URL, params=params)
            raw_items = [item for item in body.get("items", []) or []
                         if is_usable(item) and _within_date_bounds(item, _date_bounds(filters))]
            if not raw_items:
                next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
                return SearchResult([], next_cursor=next_cursor)
            try:
                loli_ids = await self._loli_tag_ids(client)
                blocked = await self._blocked_video_ids(client, filters, loli_ids)
            except (httpx.HTTPError, RuntimeError, ValueError):
                return SearchResult([], skip_reason="permanent loli tag block could not be verified")

        matched_tags = [selected_tag] if selected_tag else []
        matched_categories = [selected_category] if selected_category else []
        videos = [parse_item(item, matched_tags, matched_categories)
                  for item in raw_items if item.get("id") not in blocked]
        notes = []
        approximation = APPROXIMATE_ORDERS.get(str(filters.get("order") or ""))
        if approximation:
            notes.append(f"{filters.get('order')}: приближение «{approximation}»")
        next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
        return SearchResult(videos=videos[:candidate_limit], next_cursor=next_cursor, notes=notes)

    async def _search_tag_union(self, tags: list[str], filters: dict,
                                cursor: str, limit: int) -> SearchResult:
        """OR of independently verified tag feeds with one total candidate budget."""
        async with self._client() as client:
            tag_ids = []
            for tag in tags:
                tag_id = await self._resolve_tag_id(client, tag)
                if tag_id is None:
                    return SearchResult([], skip_reason=f"selected tag ID could not be resolved: {tag}")
                tag_ids.append(tag_id)
            if len(set(tag_ids)) != len(tag_ids):
                return SearchResult([], skip_reason="selected tag names resolve to duplicate IDs")
            order = str(filters.get("order") or "new")
            state = {"version": 1, "order": order, "tag_ids": tag_ids,
                     "next_stream": 0,
                     "streams": {str(i): {"cursor": "", "done": False} for i in tag_ids}}
            if cursor:
                try:
                    saved = json.loads(cursor)
                    if not (saved["version"] == 1 and saved["order"] == order):
                        raise ValueError("Invalid tag cursor state")
                    if not (saved["tag_ids"] == tag_ids):
                        raise ValueError("Invalid tag cursor state")
                    if not (set(saved["streams"]) == {str(i) for i in tag_ids}):
                        raise ValueError("Invalid tag cursor state")
                    if not (type(saved["next_stream"]) is int and 0 <= saved["next_stream"] < len(tag_ids)):
                        raise ValueError("Invalid tag cursor state")
                    for stream in saved["streams"].values():
                        if not (isinstance(stream["cursor"], str) and type(stream["done"]) is bool):
                            raise ValueError("Invalid tag cursor state")
                    state = saved
                except (ValueError, KeyError, TypeError, AttributeError):
                    return SearchResult([], skip_reason="tag cursor is invalid or does not match this search")
            start = state["next_stream"]
            indices = [(start + offset) % len(tag_ids) for offset in range(len(tag_ids))]
            active = [index for index in indices if not state["streams"][str(tag_ids[index])]["done"]][:limit]
            if not active:
                return SearchResult([])
            budget, extra = divmod(limit, len(active))
            combined = {}
            for offset, index in enumerate(active):
                tag_id = tag_ids[index]
                stream = state["streams"][str(tag_id)]
                params = build_params(filters, tag_ids=[tag_id], cursor=stream["cursor"],
                                      limit=budget + (offset < extra))
                body = await self._request_json(client, "GET", API_URL, params=params)
                next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
                if next_cursor and next_cursor == stream["cursor"]:
                    return SearchResult([], skip_reason="repeated cursor in a tag feed")
                raw_items = body.get("items", []) or []
                if len(raw_items) > params["limit"]:
                    return SearchResult([], skip_reason="tag feed exceeded requested candidate limit")
                stream.update(cursor=next_cursor, done=not bool(next_cursor))
                for raw in raw_items:
                    if not is_usable(raw) or not _within_date_bounds(raw, _date_bounds(filters)):
                        continue
                    identity = raw.get("id") or raw.get("url")
                    if identity in combined:
                        video = combined[identity]
                        if tags[index] not in video.tags:
                            video.tags.append(tags[index])
                    else:
                        combined[identity] = parse_item(raw, tags=[tags[index]])
            state["next_stream"] = (active[-1] + 1) % len(tag_ids)
            if combined:
                try:
                    blocked_ids = await self._loli_tag_ids(client)
                    if not blocked_ids:
                        return SearchResult([], skip_reason="permanent loli tag block could not be verified")
                    blocked = await self._blocked_video_ids(client, filters, blocked_ids)
                except (httpx.HTTPError, RuntimeError, ValueError):
                    return SearchResult([], skip_reason="permanent loli tag block could not be verified")
                videos = [v for identity, v in combined.items() if identity not in blocked]
            else:
                videos = []
            if order in {"new", "recent", "date"}:
                videos.sort(key=lambda v: v.date, reverse=True)
            next_cursor = (json.dumps(state, separators=(",", ":"))
                           if any(not s["done"] for s in state["streams"].values()) else "")
            return SearchResult(videos=videos[:limit], next_cursor=next_cursor,
                                notes=["ИЛИ: объединены отдельные выдачи тегов; общий рейтинг сайта не гарантируется."])

    async def fetch_catalog_tags(self) -> list[tuple[str, int | None, int]]:
        found: dict[str, int] = {}
        async with self._client() as client:
            for seed in TAG_SEEDS:
                for item in await self._post_tags(client, seed, limit=200):
                    name = item.get("name")
                    if isinstance(name, str) and name.strip():
                        found.setdefault(name.strip(), len(found))
        # The tag API has no video counts. Keep count unknown; do not report zero.
        return [(name, None, position) for name, position in found.items()]

    async def fetch_catalog_categories(self) -> list[tuple[str, int | None, int]]:
        counts = []
        async with self._client() as client:
            for position, (name, tag_id) in enumerate(CATEGORY_IDS.items()):
                cursor = ""
                seen_ids = set()
                seen_cursors = set()
                for _ in range(MAX_CATEGORY_PAGES):
                    params = build_params({"order": "new"}, tag_ids=[tag_id],
                                          cursor=cursor, limit=PAGE_SIZE)
                    params.update({"limit": CATALOG_PAGE_SIZE, "sort": "Newest", "period": "Week"})
                    body = await self._request_json(client, "GET", API_URL, params=params)
                    page_items = body.get("items", []) or []
                    for item in page_items:
                        if is_usable(item) and isinstance(item.get("id"), int):
                            seen_ids.add(item["id"])
                    next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
                    if not next_cursor:
                        if len(page_items) >= CATALOG_PAGE_SIZE:
                            raise RuntimeError(f"category page may be truncated: {name}")
                        counts.append((name, len(seen_ids), position))
                        break
                    if next_cursor in seen_cursors:
                        raise RuntimeError(f"repeated category cursor: {name}")
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
                else:
                    raise RuntimeError(f"category weekly count exceeded pagination: {name}")
        return counts
