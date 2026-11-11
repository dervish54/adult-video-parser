"""Public Aibooru explicit-video search and weekly tag catalog."""

import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from parsers.base import BaseParser, SearchResult, Video

SITE = "https://aibooru.ovh"
API = SITE + "/posts.json"
MOSCOW = ZoneInfo("Europe/Moscow")
MAX_CANDIDATES = 30
ORDER_MAP = {
    "new": "date", "top_day": "score", "top_week": "score",
    "top_month": "score", "hottest": "rank",
    "most_liked": "favcount", "trending": "rank",
}
WINDOW_DAYS = {"top_day": 1, "top_week": 7, "top_month": 30}


def _now(now: datetime | None = None) -> datetime:
    value = now or datetime.now(MOSCOW)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MOSCOW)


def _window(filters: dict, now: datetime | None = None) -> tuple[datetime | None, datetime | None]:
    days = WINDOW_DAYS.get(str(filters.get("order") or "new").casefold())
    if not days:
        return None, None
    today = _now(now).date()
    start = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), MOSCOW)
    end = datetime.combine(today + timedelta(days=1), datetime.min.time(), MOSCOW)
    return start, end


def _slug(tag: str) -> str:
    return "_".join(str(tag).strip().split())


def build_tags(tags: list[str], filters: dict, now: datetime | None = None) -> str:
    """Build one query; plan_queries splits a large OR selection first."""
    filters = filters or {}
    order = str(filters.get("order") or "new").casefold()
    quals = ["filetype:mp4,webm", "rating:explicit"]
    min_likes = max(0, int(filters.get("min_likes", 0) or 0))
    if min_likes:
        quals.append(f"score:>={min_likes}")
    # Legacy callers can pass a small exclusion list directly. The bot's
    # potentially large excluded_tags list is verified against returned tags.
    quals.extend(f"-{_slug(tag)}" for tag in filters.get("excluded", []) if _slug(tag))
    start, end = _window(filters, now)
    if start and end:
        quals.append(f"date:{(start - timedelta(days=1)).date()}..{end.date()}")
    elif filters.get("date_from") or filters.get("date_to"):
        quals.append(f"date:{filters.get('date_from', '')}..{filters.get('date_to', '')}")
    wanted = [_slug(tag) for tag in tags if _slug(tag)]
    site_order = ORDER_MAP.get(order, order if order in ORDER_MAP.values() else "date")
    if not wanted:
        return " ".join(quals + [f"order:{site_order}"])
    if filters.get("match_mode", "or") == "and":
        return " ".join(wanted + quals + [f"order:{site_order}"])
    branches = [" ".join([tag] + quals) for tag in wanted]
    return " or ".join(branches) + f" order:{site_order}"


def plan_queries(tags: list[str], filters: dict, now: datetime | None = None) -> list[str]:
    selected = list((filters or {}).get("tags", tags or []) or [])
    unique = list(dict.fromkeys(_slug(tag) for tag in selected if _slug(tag)))
    if not unique:
        return [build_tags([], filters, now)]
    if (filters or {}).get("match_mode") == "and":
        return [build_tags(unique, filters, now)] if len(unique) <= 3 else []
    return [build_tags(unique[index:index + 3], filters, now)
            for index in range(0, len(unique), 3)]


def parse_cursor(cursor: str) -> tuple[int, int]:
    if not cursor:
        return 1, 0
    try:
        if ":" in str(cursor):
            page, offset = str(cursor).split(":", 1)
            return max(1, int(page)), max(0, int(offset))
        return max(1, int(cursor)), 0
    except ValueError:
        return 1, 0


def merge_posts(groups: list[list[dict]], order: str) -> list[dict]:
    indexed = [(row, group_index, position)
               for group_index, rows in enumerate(groups)
               for position, row in enumerate(rows)]
    mode = str(order or "new").casefold()
    if mode in ("top_day", "top_week", "top_month"):
        indexed.sort(key=lambda item: (int(item[0].get("score") or 0),
                                       str(item[0].get("created_at") or "")), reverse=True)
    elif mode == "most_liked":
        indexed.sort(key=lambda item: (int(item[0].get("fav_count") or 0),
                                       int(item[0].get("score") or 0)), reverse=True)
    elif mode in ("hottest", "trending"):
        indexed.sort(key=lambda item: (item[2], item[1]))
    else:
        indexed.sort(key=lambda item: str(item[0].get("created_at") or ""), reverse=True)
    seen, merged = set(), []
    for row, _, _ in indexed:
        if row.get("id") not in seen:
            seen.add(row.get("id"))
            merged.append(row)
    return merged


def _created_at(post: dict) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(post.get("created_at") or "").replace("Z", "+00:00"))
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    except ValueError:
        return None


def _within_window(post: dict, filters: dict, now: datetime | None = None) -> bool:
    start, end = _window(filters, now)
    if not start:
        return True
    created = _created_at(post)
    return bool(created and start <= created.astimezone(MOSCOW) < end)


def catalog_from_posts(posts: list[dict], now: datetime | None = None) -> list[tuple[str, int, int]]:
    """Keep every video tag; rank by exact seven-calendar-day population."""
    start, end = _window({"order": "top_week"}, now)
    all_counts, weekly_counts = Counter(), Counter()
    for post in posts:
        tags = set(str(post.get("tag_string") or "").split())
        all_counts.update(tags)
        created = _created_at(post)
        if created and start <= created.astimezone(MOSCOW) < end:
            weekly_counts.update(tags)
    ranked = sorted(all_counts, key=lambda tag: (-weekly_counts[tag], -all_counts[tag], tag))
    return [(tag, weekly_counts[tag], position) for position, tag in enumerate(ranked)]


def parse_post(p: dict) -> Video:
    return Video(
        site="aibooru", file_url=p.get("file_url") or "",
        page_url=f"{SITE}/posts/{p['id']}",
        preview_url=p.get("preview_file_url") or "",
        title=f"aibooru #{p['id']}", tags=str(p.get("tag_string") or "").split(),
        likes=int(p.get("score", 0) or 0), date=str(p.get("created_at") or ""),
        width=int(p["image_width"]) if p.get("image_width") else None,
        height=int(p["image_height"]) if p.get("image_height") else None,
        tag_metadata_available=True, likes_metadata_available=True,
    )


class AibooruParser(BaseParser):
    site = "aibooru"
    capabilities = {
        "tags": "server", "and_or": "client", "exclusions": "client",
        "date": "server/client", "min_likes": "server", "categories": False,
        "order": True, "cursor": True,
        "supported_orders": ["new", "top_day", "top_week", "top_month"],
        "approximate_orders": {
            "hottest": "site Hot rank", "most_liked": "favorites count",
            "trending": "site Hot rank",
        },
    }

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        filters = filters or {}
        queries = plan_queries(tags, filters)
        if not queries:
            return SearchResult([], skip_reason="Aibooru limits AND searches to three tags")
        limit = max(0, min(MAX_CANDIDATES, int(filters.get("limit", MAX_CANDIDATES) or 0)))
        if not limit:
            return SearchResult([])
        page, offset = parse_cursor(cursor)
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as client:
            semaphore = asyncio.Semaphore(5)

            async def fetch(query):
                async with semaphore:
                    response = await client.get(API, params={"tags": query, "limit": limit, "page": page})
                    response.raise_for_status()
                    return response.json()

            groups = await asyncio.gather(*(fetch(query) for query in queries))
        merged = merge_posts(groups, filters.get("order", "new"))
        merged = [row for row in merged if row.get("file_ext") in ("mp4", "webm")
                  and row.get("rating") == "e" and _within_window(row, filters)]
        selected = merged[offset:offset + limit]
        if offset + limit < len(merged):
            next_cursor = f"{page}:{offset + limit}"
        elif any(len(group) >= limit for group in groups):
            next_cursor = f"{page + 1}:0"
        else:
            next_cursor = ""
        notes = (["Hot rank across separate OR queries is approximate"]
                 if filters.get("order") in ("hottest", "trending") else [])
        return SearchResult([parse_post(row) for row in selected], next_cursor, notes=notes)

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get(SITE + "/counts/posts.json",
                                        params={"tags": "filetype:mp4,webm rating:explicit"})
            response.raise_for_status()
            expected = int(response.json()["counts"]["posts"])
            pages = (expected + 199) // 200
            if pages > 100:
                raise ValueError("Aibooru video catalog exceeds safe pagination cap")
            posts = {}
            for page in range(1, pages + 1):
                response = await client.get(API, params={
                    "tags": "filetype:mp4,webm rating:explicit order:date",
                    "limit": 200, "page": page,
                })
                response.raise_for_status()
                for row in response.json():
                    posts[row["id"]] = row
        if len(posts) < expected:
            raise ValueError(f"Incomplete Aibooru video catalog: {len(posts)}/{expected}")
        return catalog_from_posts(list(posts.values()))
