"""Public Explore API integration for Fapify video templates."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import re

import httpx

from parsers.base import BaseParser, SearchResult, Video


API_BASE = "https://api.fapify.com/api"
SITE_BASE = "https://www.fapify.com"
PAGE_SIZE = 20
MAX_CANDIDATES = 30
MOSCOW_TZ = timezone(timedelta(hours=3))

FAPIFY_TAGS = [
    "Ass", "Tits", "Pussy", "Penetration", "Anal", "Cumshot", "Blowjob",
    "Handjob", "Footplay", "Masturbation", "Blowbang", "Gangbang",
    "Double Penetration (DP)", "Softcore", "BDSM", "Undress", "Lesbian",
    "Trans", "Gay", "Fetish", "Big Cock", "Bukkake", "Cartoon", "Couple",
    "Sex Toy", "BBC", "Interracial", "POV", "BIZARRE",
]

ORDER_CATEGORIES = {
    "new": "New",
    "top_day": "Most Favorited",
    "top_week": "Most Favorited",
    "top_month": "Most Favorited",
    "hottest": "Trending",
    "most_liked": "Most Favorited",
    "trending": "Trending",
}

APPROXIMATE_ORDERS = {
    "top_day": "Most Favorited (no period filter)",
    "top_week": "Most Favorited (no period filter)",
    "top_month": "Most Favorited (no period filter)",
}

_UNDERAGE_LABEL = re.compile(
    r"\b(?:teen|teenage|underage|minor|schoolgirl|schoolboy|loli|shota)\b",
    re.IGNORECASE,
)
_TAG_BY_CASEFOLD = {tag.casefold(): tag for tag in FAPIFY_TAGS}


def parse_categories(payload: dict) -> dict[str, str]:
    """Return the API's category display name to ID mapping."""
    data = payload.get("data", []) if isinstance(payload, dict) else []
    return {
        str(item["name"]).strip().casefold(): str(item["_id"])
        for item in data
        if isinstance(item, dict) and item.get("name") and item.get("_id")
    }


def category_name_for_order(order: str) -> str:
    return ORDER_CATEGORIES.get(str(order or "new").casefold(), "Trending")


def build_params(page: int, filters: dict, keyword: str | None = None) -> dict:
    params = {"page": max(1, int(page))}
    search = str((filters or {}).get("search") or "").strip()
    if search:
        params["search"] = search
    if keyword:
        params["keyword"] = "Disturbing" if keyword.casefold() == "bizarre" else keyword
    return params


def parse_cursor(cursor: str) -> tuple[int, int]:
    if not cursor:
        return 1, 0
    try:
        if cursor.isdigit():
            return max(1, int(cursor)), 0
        state = json.loads(cursor)
        return max(1, int(state.get("page", 1))), max(0, int(state.get("offset", 0)))
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
        return 1, 0


def encode_cursor(page: int, offset: int = 0) -> str:
    return json.dumps(
        {"page": max(1, int(page)), "offset": max(0, int(offset))},
        separators=(",", ":"),
        sort_keys=True,
    )


def _local_date(value) -> date | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(MOSCOW_TZ).date()


def _has_underage_label(item: dict) -> bool:
    labels = [item.get("name", ""), item.get("modelName", "")]
    labels.extend(item.get("keywords") or [])
    labels.extend(tag.get("name", "") for tag in item.get("tags") or []
                  if isinstance(tag, dict))
    return any(_UNDERAGE_LABEL.search(str(label)) for label in labels)


def parse_video(item: dict) -> Video | None:
    if not isinstance(item, dict) or item.get("isPublic") is not True:
        return None
    if str(item.get("status", "")).upper() != "COMPLETED" or _has_underage_label(item):
        return None

    output = item.get("output") or {}
    if str(output.get("type", "")).upper() != "VIDEO":
        return None
    output_video = output.get("video") or {}
    file_url = output_video.get("url") or output_video.get("compressedUrl") or ""
    if not file_url:
        return None

    input_data = item.get("input") or {}
    input_image = input_data.get("image") or {}
    resized_image = input_image.get("resizedImage") or {}
    preview_url = (
        output_video.get("posterUrl")
        or input_image.get("url")
        or resized_image.get("url")
        or ""
    )
    raw_tags = item.get("keywords") or []
    tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
    date_value = _local_date(item.get("publishedAt") or item.get("createdAt"))
    slug = str(item.get("slug") or "").strip()

    return Video(
        site="fapify",
        file_url=str(file_url),
        page_url=f"{SITE_BASE}/template/{slug}" if slug else "",
        preview_url=str(preview_url),
        title=str(item.get("name") or "Fapify video"),
        tags=tags,
        likes=0,
        date=date_value.isoformat() if date_value else "",
        # These API categories are feed-ranking buckets, not genre categories.
        categories=[],
        width=_positive_int(output_video.get("width")),
        height=_positive_int(output_video.get("height")),
        # `keywords` is present in the API schema even when it is empty.
        tag_metadata_available=isinstance(item.get("keywords"), list),
    )


def _positive_int(value) -> int | None:
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _within_date_filters(video: Video, filters: dict) -> bool:
    start = (filters or {}).get("date_from")
    end = (filters or {}).get("date_to")
    if not start and not end:
        return True
    if not video.date:
        return False
    try:
        item_date = date.fromisoformat(video.date)
        start_date = date.fromisoformat(start) if start else None
        end_date = date.fromisoformat(end) if end else None
    except (TypeError, ValueError):
        return False
    return not ((start_date and item_date < start_date) or (end_date and item_date > end_date))


def catalog_tags_from_weekly_records(
    records: list[dict], start_date: date, end_date: date
) -> list[tuple[str, int, int]]:
    counts = Counter()
    for item in records or []:
        video = parse_video(item)
        if not video or not video.date:
            continue
        item_date = date.fromisoformat(video.date)
        if not start_date <= item_date <= end_date:
            continue
        for tag in video.tags:
            canonical = _TAG_BY_CASEFOLD.get(tag.casefold())
            if canonical:
                counts[canonical] += 1

    ordered = sorted(enumerate(FAPIFY_TAGS), key=lambda pair: (-counts[pair[1]], pair[0]))
    return [(tag, counts[tag], position) for position, (_source_position, tag) in enumerate(ordered)]


class FapifyParser(BaseParser):
    site = "fapify"
    name = "Fapify"
    capabilities = {
        "tags": "client",
        "categories": False,
        "date": "client",
        "min_likes": False,
        "cursor": True,
        "order": "server",
        "supported_orders": ["new", "most_liked", "trending"],
        "format": "client",
        "approximate_orders": APPROXIMATE_ORDERS,
    }

    def __init__(self, timeout: float = 10):
        self.timeout = timeout

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        selected_tags = list((filters or {}).get("tags", tags or []) or [])
        keyword = None
        if len(selected_tags) == 1 and selected_tags[0].casefold() in _TAG_BY_CASEFOLD:
            keyword = _TAG_BY_CASEFOLD[selected_tags[0].casefold()]
        elif len(selected_tags) == 1 and selected_tags[0].casefold() == "bizarre":
            keyword = "BIZARRE"

        limit = min(MAX_CANDIDATES, max(0, int((filters or {}).get("limit", MAX_CANDIDATES))))
        if not limit:
            return SearchResult([])

        page, offset = parse_cursor(cursor)
        headers = {"Origin": SITE_BASE, "Referer": f"{SITE_BASE}/"}
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers=headers) as client:
            categories_response = await client.get(f"{API_BASE}/model/categories")
            categories_response.raise_for_status()
            categories = parse_categories(categories_response.json())
            category_id = categories.get(category_name_for_order(
                (filters or {}).get("order", "new")
            ).casefold())
            if not category_id:
                return SearchResult([])

            videos = []
            while True:
                response = await client.get(
                    f"{API_BASE}/model/explore/{category_id}",
                    params=build_params(page, filters or {}, keyword),
                )
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("data") or []
                max_reached = bool(payload.get("maxReached"))
                if offset >= len(rows):
                    if max_reached or not rows:
                        return SearchResult(videos)
                    page += 1
                    offset = 0
                    continue

                for index in range(offset, len(rows)):
                    video = parse_video(rows[index])
                    if video and _within_date_filters(video, filters or {}):
                        videos.append(video)
                    if len(videos) >= limit:
                        if index + 1 < len(rows):
                            next_cursor = encode_cursor(page, index + 1)
                        elif max_reached:
                            next_cursor = ""
                        else:
                            next_cursor = encode_cursor(page + 1, 0)
                        return SearchResult(videos, next_cursor)

                if max_reached or not rows:
                    return SearchResult(videos)
                page += 1
                offset = 0

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        today = date.today()
        first_day = today - timedelta(days=6)
        headers = {"Origin": SITE_BASE, "Referer": f"{SITE_BASE}/"}
        records = []
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers=headers) as client:
            categories_response = await client.get(f"{API_BASE}/model/categories")
            categories_response.raise_for_status()
            category_id = parse_categories(categories_response.json()).get("new")
            if not category_id:
                return catalog_tags_from_weekly_records([], first_day, today)

            for page in range(1, 501):
                response = await client.get(
                    f"{API_BASE}/model/explore/{category_id}",
                    params={"page": page},
                )
                response.raise_for_status()
                payload = response.json()
                batch = payload.get("data") or []
                records.extend(batch)
                dates = [
                    _local_date(item.get("publishedAt") or item.get("createdAt"))
                    for item in batch if isinstance(item, dict)
                ]
                dates = [item_date for item_date in dates if item_date]
                if payload.get("maxReached") or not batch:
                    break
                if dates and min(dates) < first_day:
                    break

        return catalog_tags_from_weekly_records(records, first_day, today)
