"""Public video search integration for SpicyGen."""

import base64
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from parsers.base import BaseParser, SearchResult, Video


SITE = "https://www.spicygen.ai"
SEARCH_URL = f"{SITE}/api/videos/get-optimized"
TAGS_URL = f"{SITE}/api/videos/get-tags"
MAX_CANDIDATES = 30
MAX_CURSOR_IDS = 10_000
MAX_CATALOG_PAGES = 100
LOCAL_TIMEZONE = ZoneInfo("Europe/Moscow")
USER_AGENT = "Mozilla/5.0 (compatible; VideoSearchBot/1.0)"

SORT_MAP = {
    "new": "new",
    "trending": "trending",
    "hottest": "trending",
    "most_liked": "popular",
    "top_day": "new",
    "top_week": "new",
    "top_month": "new",
}
WINDOWS = {
    "top_day": timedelta(days=1),
    "top_week": timedelta(days=7),
    "top_month": timedelta(days=30),
}


def _normalized(value) -> str:
    return str(value or "").strip().replace("_", " ").casefold()


def sort_for_order(order: str) -> str:
    """Map the bot's order names to SpicyGen's exact lowercase API values."""
    return SORT_MAP.get(str(order or "new").casefold(), "new")


def build_request(tags: list[str], filters: dict, excluded_ids: list[str] | None = None) -> dict:
    filters = filters or {}
    chosen_tags = filters.get("tags", tags or []) or []
    limit = min(MAX_CANDIDATES, max(0, int(filters.get("limit", MAX_CANDIDATES))))
    return {
        "tags": list(chosen_tags),
        "limit": limit,
        "excludeIds": list(dict.fromkeys(str(value) for value in (excluded_ids or [])))[:MAX_CURSOR_IDS],
        "nsfw": True,
        "sort": sort_for_order(filters.get("order", "new")),
    }


def encode_cursor(ids: list[str]) -> str:
    unique_ids = list(dict.fromkeys(str(value) for value in (ids or []) if value))
    unique_ids = unique_ids[-MAX_CURSOR_IDS:]
    if not unique_ids:
        return ""
    raw = json.dumps(unique_ids, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> list[str]:
    if not cursor:
        return []
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = json.loads(base64.b64decode(padded, altchars=b"-_", validate=True))
    except (ValueError, TypeError, json.JSONDecodeError):
        return []
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(item) for item in value if item))[-MAX_CURSOR_IDS:]


def extract_videos(payload) -> tuple[list[dict], bool]:
    """Read the public endpoint's list payload while keeping pagination explicit."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)], False
    if not isinstance(payload, dict):
        raise ValueError("SpicyGen returned an invalid video response")
    rows = None
    for key in ("videos", "data", "results", "items"):
        candidate = payload.get(key)
        if isinstance(candidate, list):
            rows = candidate
            break
    if rows is None:
        raise ValueError("SpicyGen response did not contain a video list")
    return [item for item in rows if isinstance(item, dict)], bool(payload.get("hasMore"))


def _media_url(raw: dict) -> str:
    direct = raw.get("secureUrl")
    if direct:
        return str(direct)
    mp4_urls = raw.get("mp4Urls") or {}
    if isinstance(mp4_urls, dict):
        for key in ("primary", "mobile", "desktop"):
            if mp4_urls.get(key):
                return str(mp4_urls[key])
    fallbacks = raw.get("fallbackUrls") or []
    return str(fallbacks[0]) if fallbacks else ""


def parse_video(raw: dict) -> Video | None:
    """Parse only records explicitly marked adult and tagged 18+."""
    if not isinstance(raw, dict) or raw.get("isNsfw") is not True:
        return None
    raw_tags = raw.get("tags") or []
    if not isinstance(raw_tags, list):
        return None
    tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
    if "18+" not in {_normalized(tag) for tag in tags}:
        return None

    landscape = raw.get("isLandscape")
    is_landscape = landscape if isinstance(landscape, bool) else None
    video_id = str(raw.get("id") or "")
    title = str(raw.get("seoTitle") or raw.get("slug") or video_id or "SpicyGen video")
    return Video(
        site="spicygen",
        file_url=_media_url(raw),
        # Explore cards expose a confirmed direct MP4 but no stable individual detail route.
        page_url=f"{SITE}/",
        preview_url=str(raw.get("thumbnailUrl") or ""),
        title=title,
        tags=tags,
        likes=max(0, int(raw.get("likes") or 0)),
        likes_metadata_available=("likes" in raw and raw.get("likes") is not None),
        date=str(raw.get("createdAt") or ""),
        width=raw.get("width") if isinstance(raw.get("width"), int) else None,
        height=raw.get("height") if isinstance(raw.get("height"), int) else None,
        tag_metadata_available=True,
        is_landscape=is_landscape,
    )


def _as_datetime(value: str | datetime | None) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def filter_videos(videos: list[Video], filters: dict, now: datetime | None = None) -> list[Video]:
    """Apply checks supported by returned metadata; selected tags use OR semantics."""
    filters = filters or {}
    selected = {_normalized(tag) for tag in filters.get("tags", []) if _normalized(tag)}
    excluded = {
        _normalized(tag)
        for tag in (filters.get("excluded_tags", []) or []) + (filters.get("excluded", []) or [])
        if _normalized(tag)
    }
    min_likes = max(0, int(filters.get("min_likes", 0) or 0))
    order = str(filters.get("order", "new") or "new").casefold()
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cutoff = current.astimezone(timezone.utc) - WINDOWS[order] if order in WINDOWS else None

    kept = []
    for video in videos:
        normalized_tags = {_normalized(tag) for tag in video.tags}
        if selected and not selected.intersection(normalized_tags):
            continue
        if excluded.intersection(normalized_tags):
            continue
        if video.likes < min_likes:
            continue
        if cutoff is not None:
            created = _as_datetime(video.date)
            if created is None or created < cutoff:
                continue
        kept.append(video)

    if order in WINDOWS:
        kept.sort(key=lambda video: (video.likes, _as_datetime(video.date) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return kept[:MAX_CANDIDATES]


def weekly_counts_from_records(records: list[dict], today: date | None = None) -> dict[str, int]:
    """Count tags over the latest seven local calendar dates from safe adult records."""
    local_today = today or datetime.now(LOCAL_TIMEZONE).date()
    first_day = local_today - timedelta(days=6)
    counts: Counter[str] = Counter()
    for raw in records or []:
        video = parse_video(raw)
        if not video:
            continue
        created = _as_datetime(video.date)
        if created is None or not first_day <= created.astimezone(LOCAL_TIMEZONE).date() <= local_today:
            continue
        counts.update(set(video.tags))
    return dict(counts)


def catalog_tags_from_api(tag_records: list[dict], weekly_counts: dict[str, int]) -> list[tuple[str, int, int]]:
    """Return adult tag names ranked by weekly population, with API order as tie-breaker."""
    eligible = []
    seen = set()
    for position, record in enumerate(tag_records or []):
        if not isinstance(record, dict) or record.get("isNsfw") is not True:
            continue
        name = str(record.get("tag") or "").strip()
        key = _normalized(name)
        if not name or key in seen:
            continue
        seen.add(key)
        eligible.append((name, max(0, int(record.get("count") or 0)), position))

    count_by_key = {_normalized(tag): max(0, int(count or 0)) for tag, count in (weekly_counts or {}).items()}
    eligible.sort(key=lambda item: (-count_by_key.get(_normalized(item[0]), 0), -item[1], item[2]))
    return [(name, count_by_key.get(_normalized(name), 0), rank)
            for rank, (name, _all_time_count, _source_position) in enumerate(eligible)]


class SpicyGenParser(BaseParser):
    site = "spicygen"
    capabilities = {
        "tags": "server",
        "and_or": "server",
        "exclusions": "client",
        "categories": False,
        "date": "client",
        "min_likes": "client",
        "format": "client",
        "order": "server",
        "supported_orders": ["new", "most_liked", "trending"],
        "cursor": True,
        "approximate_orders": {
            "top_day": "new feed filtered to the last day, then sorted by likes",
            "top_week": "new feed filtered to the last seven days, then sorted by likes",
            "top_month": "new feed filtered to the last 30 days, then sorted by likes",
            "hottest": "site trending sort",
        },
    }

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        filters = filters or {}
        if filters.get("categories"):
            raise RuntimeError("SpicyGen has no separate searchable video categories")
        request = build_request(tags, filters, decode_cursor(cursor))
        if not request["limit"]:
            return SearchResult(videos=[])

        async with self._client() as client:
            response = await client.post(SEARCH_URL, json=request)
            response.raise_for_status()
            payload = response.json()

        rows, has_more = extract_videos(payload)
        newly_seen = []
        videos = []
        for raw in rows:
            item_id = str(raw.get("id") or "").strip()
            if item_id:
                newly_seen.append(item_id)
            video = parse_video(raw)
            if video:
                videos.append(video)

        videos = filter_videos(videos, filters)
        next_ids = list(dict.fromkeys(decode_cursor(cursor) + newly_seen))
        next_cursor = encode_cursor(next_ids) if has_more and len(next_ids) > len(decode_cursor(cursor)) else ""
        return SearchResult(videos=videos, next_cursor=next_cursor)

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        async with self._client() as client:
            tag_response = await client.get(TAGS_URL)
            tag_response.raise_for_status()
            tag_payload = tag_response.json()
            tag_records = tag_payload.get("tags") if isinstance(tag_payload, dict) else None
            if not isinstance(tag_records, list):
                raise ValueError("SpicyGen tag response did not contain a tag list")

            records = []
            excluded_ids = []
            for _page in range(MAX_CATALOG_PAGES):
                response = await client.post(
                    SEARCH_URL,
                    json=build_request([], {"order": "new", "limit": MAX_CANDIDATES}, excluded_ids),
                )
                response.raise_for_status()
                rows, has_more = extract_videos(response.json())
                new_ids = [str(row.get("id") or "").strip() for row in rows]
                new_ids = [video_id for video_id in new_ids if video_id and video_id not in set(excluded_ids)]
                records.extend(rows)
                if not has_more or not new_ids:
                    break
                excluded_ids = list(dict.fromkeys(excluded_ids + new_ids))
            else:
                raise RuntimeError("SpicyGen weekly catalog scan exceeded its pagination safety limit")

        counts = weekly_counts_from_records(records)
        return catalog_tags_from_api(tag_records, counts)
