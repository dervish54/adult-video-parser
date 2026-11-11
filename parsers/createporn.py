"""Createporn public series, episode, and playable watch-page integration."""
import asyncio
import html
import json
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from parsers.base import BaseParser, SearchResult, Video

SITE = "https://www.createporn.com"
SEARCH_API = "https://api.createporn.com/movie/public/search"
FEED_API = "https://api.createporn.com/movie/public/feed"
SERIES_API = "https://api.createporn.com/movie/public/series"
# Kept as an alias for small integrations that used the original feed constant.
API = FEED_API
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
LOCAL_TZ = ZoneInfo("Europe/Moscow")
PAGE_SIZE = 30
CATALOG_CACHE_SECONDS = 3600

# The menu exposes all 62 genre slugs. Counts are fetched from actual episode
# records in the rolling seven-calendar-day window, not inferred from names.
GENRES = [
    "erotic_couplings", "drama", "exhibitionist_voyeur", "strong_female_lead",
    "fetish", "romance", "fantasy", "bdsm", "group_sex", "first_time", "anal",
    "supernatural", "lesbian_sex", "slice_of_life", "dark", "loving_wives",
    "underdog_rise", "sports", "ceo", "billionaire", "comedy", "betrayal",
    "historical", "thriller", "scifi", "mythology", "interracial_love", "urban",
    "action", "enemies_to_lovers", "twisted", "second_chance_love", "revenge",
    "misunderstanding", "adventure", "toys_masturbation", "mystery", "heartwarming",
    "informative", "soulmate", "mecha", "love_triangle", "cyberpunk", "superhero",
    "graphic_novel", "alternative_history", "bitter_love", "cinderella", "comeback",
    "divine_tycoon", "mafia", "rebirth", "isekai", "system_leveling", "psychological",
    "post_apocalyptic", "secret_identity", "son_in_law", "sudden_wealth", "sweet_love",
    "time_travel", "werewolf",
]

# The older generic vocabulary is retained for callers that still pass it.
ORDER_MAP = {
    "score": "most_watched",
    "upvotes": "most_liked",
    "favcount": "most_saved",
    "curated": "most_liked",
    "rank": "most_commented",
    "recent": "new",
    "date": "new",
    "random": "new",
}

SEARCH_SORTS = {
    "new": "new",
    "top_day": "hot",
    "top_month": "top1",
    "hottest": "hot",
    "trending": "hot",
}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _style_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").casefold())


def build_request_plan(tags: list[str], filters: dict, page: int = 1) -> dict:
    """Map a bot mode to a confirmed Createporn endpoint and server filters."""
    filters = filters or {}
    page = max(1, int(page or 1))
    order = str(filters.get("order") or "new").casefold()
    params = {"page": page, "limit": PAGE_SIZE}
    notes = []

    if order == "top_week":
        endpoint = FEED_API
        params.update(type="most_watched", window="top7")
    elif order == "most_liked":
        endpoint = FEED_API
        params.update(type="most_liked", window="top15")
        notes.append("most_liked: Createporn's widest liked feed is 15 days, not all time")
    else:
        endpoint = SEARCH_API
        params["sort"] = SEARCH_SORTS.get(order, "hot")
        if order == "top_day":
            notes.append("top_day: Createporn has no exact day window; using Hot")
        elif order == "trending":
            notes.append("trending: Createporn has no separate trending sort; using Hot")
        elif order not in SEARCH_SORTS:
            notes.append(f"{order}: unsupported mode; using Createporn's Hot sort")

        query = str(filters.get("query") or "").strip()
        if query:
            params["searchQuery"] = query

        selected_tags = list(filters.get("tags") or []) + list(tags or [])
        selected_categories = list(filters.get("categories") or [])
        selected = {}
        for value in selected_tags:
            key = ("style", str(value).casefold())
            selected.setdefault(key, ("style", str(value)))
        for value in selected_categories:
            key = ("genre", str(value).casefold())
            selected.setdefault(key, ("genre", str(value)))

        # The API accepts only one genre OR one style parameter per request.
        # Sending both, or just one from a multi-value OR, would silently turn
        # the user's OR into an AND or omit matching records.
        if len(selected) == 1:
            kind, value = next(iter(selected.values()))
            if kind == "genre":
                params["genre"] = value
            else:
                params["style"] = _style_slug(value)

    return {"endpoint": endpoint, "params": params, "notes": notes}


def parse_cursor(cursor: str) -> tuple[int, int]:
    try:
        page_text, offset_text = str(cursor).split(":", 1)
        return max(1, int(page_text)), max(0, int(offset_text))
    except (AttributeError, TypeError, ValueError):
        try:
            return max(1, int(cursor)), 0
        except (TypeError, ValueError):
            return 1, 0


def _cursor(page: int, offset: int = 0) -> str:
    return f"{page}:{offset}"


def _walk_urls(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"contentUrl", "renderedVideo"} and isinstance(item, str):
                yield item
            yield from _walk_urls(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_urls(item)


def extract_episode_video_url(document: str) -> str:
    """Extract the real media URL from JSON-LD or Next's public page payload."""
    raw = html.unescape(str(document or ""))
    for body in re.findall(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            payload = json.loads(body.strip())
        except (TypeError, ValueError):
            continue
        for value in _walk_urls(payload):
            if value.startswith(("https://", "http://")) and ".mp4" in value.casefold():
                return value.replace("\\u0026", "&").replace("\\/", "/")

    # Next serializes the same key/value with escaped JSON quotes inside a
    # script string. Normalizing those quotes leaves a small, stable pattern.
    normalized = raw.replace("\\\"", '"').replace("\\/", "/")
    normalized = normalized.replace("\\u0026", "&").replace("\\u003d", "=")
    match = re.search(
        r"[\"'](?:renderedVideo|contentUrl)[\"']\s*:\s*[\"'](https?://[^\"'<>\s]+)",
        normalized,
        flags=re.IGNORECASE,
    )
    if match and ".mp4" in match.group(1).casefold():
        return match.group(1)
    return ""


def _integer(value, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _float_or_none(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _has_count(value) -> bool:
    try:
        return value is not None and int(value) >= 0
    except (TypeError, ValueError, OverflowError):
        return False


def parse_series(item: dict) -> Video:
    """Keep a series card mapper for catalog/debug callers; search uses episodes."""
    if not isinstance(item, dict):
        return Video(site="createporn")
    sid = item.get("_id") or ""
    title = (item.get("title") or "createporn").strip() or "createporn"
    genres = [g for g in (item.get("genres") or []) if isinstance(g, str)]
    style = item.get("styleName") or ""
    if style and style not in genres:
        genres.append(style)
    synopsis = (item.get("synopsis") or "").strip()
    return Video(
        site="createporn",
        file_url="",
        page_url=f"{SITE}/video/{sid}/{slugify(title)}" if sid else SITE,
        preview_url=item.get("coverImage") or item.get("wideThumbnail") or "",
        title=(synopsis[:80] or title),
        tags=[g.replace("_", " ") for g in genres],
        categories=[g for g in item.get("genres", []) if isinstance(g, str)],
        likes=_integer(item.get("likeCount")),
        date=str(item.get("createdAt") or ""),
    )


def parse_episode(item: dict, series: dict, watch_html: str = "") -> Video | None:
    """Map a public, unlocked episode and its watch page to a bot video."""
    if not isinstance(item, dict) or not isinstance(series, dict):
        return None
    if item.get("paywalled") is True or item.get("locked") is True:
        return None

    episode_id = str(item.get("_id") or item.get("id") or "")
    series_id = str(series.get("_id") or "")
    if not episode_id or not series_id:
        return None
    page_url = f"{SITE}/video/watch/{episode_id}?series={series_id}"
    genres = list(dict.fromkeys(
        genre for genre in (series.get("genres") or []) if isinstance(genre, str)
    ))
    style = str(series.get("styleName") or "").strip()
    tags = [style] if style else []
    ratio = str(series.get("aspectRatio") or "").split(":", 1)
    width = height = None
    if len(ratio) == 2:
        width, height = _integer(ratio[0]), _integer(ratio[1])
        if width <= 0 or height <= 0:
            width = height = None

    return Video(
        site="createporn",
        file_url=extract_episode_video_url(watch_html),
        page_url=page_url,
        preview_url=(item.get("thumbnail") or series.get("wideThumbnail") or
                     series.get("coverImage") or ""),
        title=(str(item.get("title") or "").strip() or
               f"{series.get('title') or 'Createporn'} E{item.get('number') or ''}".strip()),
        tags=tags,
        categories=genres,
        likes=_integer(item.get("likes")),
        views=_integer(item.get("views")),
        likes_metadata_available=_has_count(item.get("likes")),
        views_metadata_available=_has_count(item.get("views")),
        date=str(item.get("renderedAt") or item.get("createdAt") or ""),
        duration=_float_or_none(item.get("duration")),
        width=width,
        height=height,
        tag_metadata_available=bool(style),
    )


def date_bounds_for_preset(preset: str, today=None) -> tuple[str, str]:
    today = today or datetime.now(LOCAL_TZ).date()
    if isinstance(today, datetime):
        today = today.date()
    if preset == "today":
        start = end = today
    elif preset == "7d":
        start, end = today - timedelta(days=7), today
    elif preset == "30d":
        start, end = today - timedelta(days=30), today
    else:
        return "", ""
    return start.isoformat(), end.isoformat()


def _matches_value_filters(video: Video, filters: dict, tags: list[str]) -> bool:
    available_tags = {str(value).casefold() for value in video.tags}
    available_categories = {str(value).casefold() for value in video.categories}
    blocked_tags = {str(value).casefold() for value in filters.get("excluded_tags", [])}
    blocked_categories = {str(value).casefold()
                          for value in filters.get("excluded_categories", [])}
    legacy_excluded = {str(value).casefold() for value in filters.get("excluded", [])}
    if (available_tags & blocked_tags or available_categories & blocked_categories or
            (available_tags | available_categories) & legacy_excluded):
        return False
    wanted_tags = {str(value).casefold()
                   for value in list(filters.get("tags") or []) + list(tags or [])}
    wanted_categories = {str(value).casefold()
                         for value in filters.get("categories", [])}
    if wanted_tags or wanted_categories:
        if filters.get("match_mode") == "and":
            if not wanted_tags <= available_tags or not wanted_categories <= available_categories:
                return False
        elif not (available_tags & wanted_tags or available_categories & wanted_categories):
            return False

    date_from = str(filters.get("date_from") or "")
    date_to = str(filters.get("date_to") or "")
    if not date_from and not date_to:
        date_from, date_to = date_bounds_for_preset(filters.get("date_preset", "any"))
    if date_from or date_to:
        parsed_video_date = _parse_time(video.date)
        video_date = parsed_video_date.date().isoformat() if parsed_video_date else ""
        if not video_date or (date_from and video_date < date_from) or (
            date_to and video_date > date_to
        ):
            return False
    return True


def _parse_time(value: str):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.astimezone(LOCAL_TZ)


def weekly_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return the last seven complete Moscow calendar days, including today."""
    now = now or datetime.now(LOCAL_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=LOCAL_TZ)
    local_now = now.astimezone(LOCAL_TZ)
    end = datetime.combine(local_now.date() + timedelta(days=1), datetime.min.time(), LOCAL_TZ)
    return end - timedelta(days=7), end


def weekly_catalog_counts(series_episodes: list, now: datetime | None = None) -> tuple[dict, dict]:
    start, end = weekly_window(now)
    tag_counts, category_counts = Counter(), Counter()
    for series, episodes in series_episodes or []:
        if not isinstance(series, dict):
            continue
        genres = {str(value) for value in series.get("genres", []) if isinstance(value, str)}
        style = str(series.get("styleName") or "").strip()
        for episode in episodes or []:
            rendered_at = _parse_time(episode.get("renderedAt")) if isinstance(episode, dict) else None
            if rendered_at is None or not start <= rendered_at < end:
                continue
            for genre in genres:
                category_counts[genre] += 1
            if style:
                tag_counts[style] += 1
    return dict(tag_counts), dict(category_counts)


def order_episode_groups(series_episodes: list, order: str) -> list[tuple[dict, list[dict]]]:
    """Preserve the API-ranked series order while ordering episodes per series."""
    order = str(order or "new").casefold()
    ranked = []
    for series, episodes in series_episodes or []:
        rows = list(episodes or [])
        if order == "most_liked":
            rows.sort(key=lambda episode: _integer(episode.get("likes")), reverse=True)
        elif order == "top_month":
            rows.sort(key=lambda episode: _integer(episode.get("likes")), reverse=True)
        elif order in {"top_week", "top_day", "hottest", "trending"}:
            rows.sort(key=lambda episode: _integer(episode.get("views")), reverse=True)
        elif order == "new":
            rows.sort(key=lambda episode: str(
                episode.get("renderedAt") or episode.get("createdAt") or ""), reverse=True)
        ranked.append((series, rows))
    return ranked


def discard_failed_episode_groups(results: list) -> tuple[list, int]:
    successful, failures = [], 0
    for result in results or []:
        if isinstance(result, asyncio.CancelledError):
            raise result
        if isinstance(result, Exception):
            failures += 1
        else:
            successful.append(result)
    return successful, failures


class CreatepornParser(BaseParser):
    site = "createporn"
    capabilities = {
        "tags": "client", "categories": "client", "and_or": "client",
        "exclusions": "client", "date": "client", "min_likes": "client",
        "order": True, "cursor": True,
        "supported_orders": ["new", "top_week", "top_month", "hottest"],
        "approximate_orders": {
            "top_day": "Hot (no exact day window)",
            "most_liked": "Most Liked over the latest 15 days",
            "trending": "Hot (no separate trending sort)",
        },
    }

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout
        self._catalog_cache = None
        self._catalog_cache_at = 0.0
        self._catalog_lock = asyncio.Lock()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout, headers={
            "User-Agent": UA,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Origin": SITE,
            "Referer": f"{SITE}/videos",
            "x-origin": SITE,
        }, follow_redirects=True)

    async def _series_episodes(self, client: httpx.AsyncClient, series: dict,
                               semaphore: asyncio.Semaphore) -> tuple[dict, list]:
        series_id = str(series.get("_id") or "")
        if not series_id:
            return series, []
        async with semaphore:
            response = await client.get(f"{SERIES_API}/{series_id}/episodes")
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list):
            episodes = payload
        else:
            episodes = payload.get("episodes") or []
        return series, [row for row in episodes if isinstance(row, dict)]

    async def _resolve_episode(self, client: httpx.AsyncClient, video: Video,
                               semaphore: asyncio.Semaphore) -> Video:
        async with semaphore:
            try:
                response = await client.get(
                    video.page_url,
                    headers={"Accept": "text/html,application/xhtml+xml"},
                )
                if response.status_code == 200:
                    video.file_url = extract_episode_video_url(response.text)
            except httpx.HTTPError:
                pass
        return video

    @staticmethod
    def _has_more(payload: dict, page: int) -> bool:
        if "hasMore" in payload:
            return bool(payload.get("hasMore"))
        try:
            return page * int(payload.get("limit") or PAGE_SIZE) < int(payload.get("total") or 0)
        except (TypeError, ValueError):
            return False

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        filters = filters or {}
        page, offset = parse_cursor(cursor)
        notes, videos = [], []
        client_sem = asyncio.Semaphore(4)
        pages_seen = 0
        next_cursor = ""

        async with self._client() as client:
            while len(videos) < PAGE_SIZE and pages_seen < 12:
                plan = build_request_plan(tags, filters, page)
                notes.extend(plan["notes"])
                response = await client.get(plan["endpoint"], params=plan["params"])
                response.raise_for_status()
                payload = response.json()
                series_rows = [row for row in payload.get("series", []) if isinstance(row, dict)]
                if not series_rows:
                    break

                episode_results = await asyncio.gather(*(
                    self._series_episodes(client, row, client_sem) for row in series_rows
                ), return_exceptions=True)
                episode_rows, failures = discard_failed_episode_groups(episode_results)
                if failures:
                    notes.append(
                        f"{failures} series episode list(s) unavailable; those series were skipped"
                    )
                candidates = []
                for series, episodes in order_episode_groups(
                    episode_rows, str(filters.get("order") or "new")
                ):
                    for episode in episodes:
                        video = parse_episode(episode, series)
                        if video and _matches_value_filters(video, filters, tags):
                            candidates.append(video)

                current = candidates[offset:offset + PAGE_SIZE - len(videos)]
                await asyncio.gather(*(
                    self._resolve_episode(client, video, client_sem) for video in current
                ))
                videos.extend(current)
                offset += len(current)
                pages_seen += 1

                has_more = self._has_more(payload, page)
                if offset < len(candidates):
                    next_cursor = _cursor(page, offset)
                    break
                if has_more:
                    page += 1
                    offset = 0
                    next_cursor = _cursor(page, 0)
                    continue
                next_cursor = ""
                break

        min_likes = max(0, _integer(filters.get("min_likes")))
        if min_likes:
            videos = [video for video in videos if video.likes >= min_likes]
        return SearchResult(videos=videos[:PAGE_SIZE], next_cursor=next_cursor,
                            notes=list(dict.fromkeys(notes)))

    async def _fetch_catalog_snapshot(self):
        async with self._client() as client:
            series_rows, page = [], 1
            while page <= 100:
                response = await client.get(SEARCH_API, params={
                    "page": page, "limit": PAGE_SIZE, "sort": "new",
                })
                response.raise_for_status()
                payload = response.json()
                rows = [row for row in payload.get("series", []) if isinstance(row, dict)]
                if not rows:
                    break
                series_rows.extend(rows)
                if not self._has_more(payload, page):
                    break
                page += 1

            semaphore = asyncio.Semaphore(2)
            # The catalog snapshot is all-or-nothing: a partial crawl would
            # publish false low counts. The catalog job retains the last good
            # Createporn snapshot if any series endpoint fails.
            episode_rows = await asyncio.gather(*(
                self._series_episodes(client, row, semaphore) for row in series_rows
            ))

        tag_counts, category_counts = weekly_catalog_counts(episode_rows)
        all_tags = set(tag_counts)
        for series, _ in episode_rows:
            style = str(series.get("styleName") or "").strip()
            if style:
                all_tags.add(style)
        tags = sorted(all_tags, key=lambda value: (-tag_counts.get(value, 0), value.casefold()))
        categories = sorted(GENRES,
                            key=lambda value: (-category_counts.get(value, 0), GENRES.index(value)))
        return {
            "tags": [(value, tag_counts.get(value, 0), index)
                     for index, value in enumerate(tags)],
            "categories": [(value, category_counts.get(value, 0), index)
                           for index, value in enumerate(categories)],
        }

    async def _catalog_snapshot(self) -> dict:
        if (self._catalog_cache is not None and
                time.monotonic() - self._catalog_cache_at < CATALOG_CACHE_SECONDS):
            return self._catalog_cache
        async with self._catalog_lock:
            if (self._catalog_cache is not None and
                    time.monotonic() - self._catalog_cache_at < CATALOG_CACHE_SECONDS):
                return self._catalog_cache
            snapshot = await self._fetch_catalog_snapshot()
            self._catalog_cache = snapshot
            self._catalog_cache_at = time.monotonic()
            return snapshot

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        return (await self._catalog_snapshot())["tags"]

    async def fetch_catalog_categories(self) -> list[tuple[str, int, int]]:
        return (await self._catalog_snapshot())["categories"]
