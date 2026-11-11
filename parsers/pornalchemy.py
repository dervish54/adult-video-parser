import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from parsers.base import BaseParser, SearchResult, Video
from services.search_preferences import matches_values


SITE_BASE = "https://www.pornalchemy.com"
CATALOG_URL = f"{SITE_BASE}/generate"
VIDEO_CDN = "https://porn-alchemy.b-cdn.net"
IMAGE_CDN = "https://porn-alchemy.b-cdn.net"
NEW_LIMIT = 14
MAX_CANDIDATES = 30
LOCAL_TIMEZONE = ZoneInfo("Europe/Moscow")
TAG_VALUES = [
    "Anal", "Ass", "BBC", "BDSM", "Blowbang", "Blowjob", "Cumshot",
    "Double Penetration", "Gangbang", "Handjob", "Masturbation",
    "Penetration", "POV", "Pussy", "Sex Toy", "Tits", "Undress",
    "With Sound",
]
APPROXIMATE_ORDERS = {
    "top_day": "Top Rated (all-time template usage; no day window)",
    "top_week": "Top Rated (all-time template usage; no week window)",
    "top_month": "Top Rated (all-time template usage; no month window)",
    "hottest": "Top Rated (all-time template usage; no Hottest feed)",
    "most_liked": "Top Rated (clip count, not likes)",
    "trending": "Top Rated (all-time template usage; no Trending feed)",
}
_FLIGHT_PUSH = re.compile(r"self\.__next_f\.push\((\[.*?\])\)", re.DOTALL)
_UNDERAGE_LABEL = re.compile(
    r"\b(?:teen(?:age)?|underage|minor|child|schoolgirl|schoolboy)\b", re.IGNORECASE
)


def _flight_template_records(html: str) -> list[dict]:
    for match in _FLIGHT_PUSH.finditer(html or ""):
        try:
            chunks = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            continue
        for chunk in chunks:
            if not isinstance(chunk, str):
                continue
            marker = '"templates":['
            offset = chunk.find(marker)
            if offset < 0:
                continue
            start = offset + len('"templates":')
            try:
                records, _end = json.JSONDecoder().raw_decode(chunk, start)
            except json.JSONDecodeError:
                continue
            if isinstance(records, list):
                return [record for record in records if isinstance(record, dict)]
    return []


def _card_media(html: str) -> dict[str, dict[str, str]]:
    soup = BeautifulSoup(html or "", "html.parser")
    media = {}
    for link in soup.select('a[href^="/generate/"]'):
        slug = str(link.get("href", "")).rstrip("/").rsplit("/", 1)[-1]
        video = link.select_one("video")
        if not slug or video is None:
            continue
        media[slug] = {
            "video_url": str(video.get("src") or ""),
            "preview_url": str(video.get("poster") or ""),
        }
    return media


def _tag_names(record: dict) -> list[str]:
    values = []
    for relation in record.get("tags") or []:
        tag = relation.get("tag") if isinstance(relation, dict) else None
        name = str((tag or {}).get("title") or "").strip()
        if name and name.casefold() not in {value.casefold() for value in values}:
            values.append(name)
    return values


def _raw_date(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    value = value[2:] if value.startswith("$D") else value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed


def _local_date(value) -> date | None:
    parsed = _raw_date(value)
    return parsed.astimezone(LOCAL_TIMEZONE).date() if parsed else None


def _is_underage_labeled(record: dict, tags: list[str]) -> bool:
    labels = [record.get("name", ""), *tags]
    return any(_UNDERAGE_LABEL.search(str(label)) for label in labels)


def _video_url(record: dict, media: dict) -> str:
    card_url = str(media.get("video_url") or "").strip()
    if card_url.startswith(("https://", "http://")):
        return card_url
    output = str(record.get("output") or "").strip()
    if output.startswith(("https://", "http://")):
        return output
    if output and str(record.get("outputStorage", "")).upper() == "BUNNY":
        return f"{VIDEO_CDN}/{output.lstrip('/')}"
    return ""


def _preview_url(record: dict, media: dict) -> str:
    poster = str(media.get("preview_url") or "").strip()
    if poster.startswith(("https://", "http://")):
        return poster
    image = record.get("inputImage") or {}
    url = str(image.get("url") or "").strip()
    if url.startswith(("https://", "http://")):
        return url
    if url and str(image.get("storage") or record.get("outputStorage", "")).upper() == "BUNNY":
        return f"{IMAGE_CDN}/{url.lstrip('/')}"
    return ""


def _parse_video(record: dict, media: dict | None = None) -> Video | None:
    if not isinstance(record, dict) or record.get("published") is False:
        return None
    tags = _tag_names(record)
    if _is_underage_labeled(record, tags):
        return None
    slug = str(record.get("slug") or "").strip()
    if not slug:
        return None
    card_media = media or {}
    file_url = _video_url(record, card_media)
    if not file_url or not file_url.lower().split("?", 1)[0].endswith(".mp4"):
        return None
    created = _local_date(record.get("createdAt"))
    return Video(
        site="pornalchemy",
        file_url=file_url,
        page_url=f"{SITE_BASE}/generate/{slug}",
        preview_url=_preview_url(record, card_media),
        title=str(record.get("name") or slug.replace("-", " ").title()),
        tags=tags,
        likes=0,
        date=created.isoformat() if created else "",
        categories=[],
        width=None,
        height=None,
        tag_metadata_available=isinstance(record.get("tags"), list),
    )


def _date_is_in_range(value, filters: dict) -> bool:
    if not filters.get("date_from") and not filters.get("date_to"):
        return True
    created = _local_date(value)
    if created is None:
        return False
    if filters.get("date_from") and created < date.fromisoformat(str(filters["date_from"])):
        return False
    if filters.get("date_to") and created > date.fromisoformat(str(filters["date_to"])):
        return False
    return True


def parse_catalog(html: str, order: str = "top_rated", filters: dict | None = None,
                  limit: int | None = None) -> list[Video]:
    filters = dict(filters or {})
    records = _flight_template_records(html)
    media_by_slug = _card_media(html)
    videos = []
    for record in records:
        video = _parse_video(record, media_by_slug.get(str(record.get("slug") or ""), {}))
        if video is None or not _date_is_in_range(record.get("createdAt"), filters):
            continue
        if not matches_values(video.tags, video.categories, filters):
            continue
        query = str(filters.get("search") or filters.get("query") or "").strip().casefold()
        if query and query not in video.title.casefold() and not any(
            query in tag.casefold() for tag in video.tags
        ):
            continue
        videos.append((record, video))

    if str(order or "").casefold() == "new":
        videos.sort(key=lambda pair: _raw_date(pair[0].get("createdAt")) or datetime.min.replace(tzinfo=ZoneInfo("UTC")), reverse=True)
        videos = videos[:NEW_LIMIT]
    else:
        videos.sort(
            key=lambda pair: (
                int((pair[0].get("_count") or {}).get("clips", 0) or 0),
                _raw_date(pair[0].get("createdAt")) or datetime.min.replace(tzinfo=ZoneInfo("UTC")),
            ),
            reverse=True,
        )

    candidates = [video for _record, video in videos]
    if limit is not None:
        candidates = candidates[:max(0, min(int(limit), MAX_CANDIDATES))]
    return candidates


def catalog_tags_from_records(records: list[dict], week_start: date | None = None,
                              week_end: date | None = None) -> list[tuple[str, int, int]]:
    today = datetime.now(LOCAL_TIMEZONE).date()
    week_start = week_start or (today - timedelta(days=6))
    week_end = week_end or (today + timedelta(days=1))
    total_counts = Counter()
    weekly_counts = Counter()
    observed_tags = set(TAG_VALUES)
    for record in records:
        tags = _tag_names(record)
        observed_tags.update(tags)
        total_counts.update(tags)
        created = _local_date(record.get("createdAt"))
        if created is not None and week_start <= created < week_end:
            weekly_counts.update(tags)

    source_order = {tag.casefold(): index for index, tag in enumerate(TAG_VALUES)}
    ordered = sorted(
        observed_tags,
        key=lambda tag: (
            -total_counts[tag],
            source_order.get(tag.casefold(), len(TAG_VALUES)),
            tag.casefold(),
        ),
    )
    return [(tag, weekly_counts[tag], position) for position, tag in enumerate(ordered)]


def catalog_tags_from_html(html: str, week_start: date | None = None,
                           week_end: date | None = None) -> list[tuple[str, int, int]]:
    return catalog_tags_from_records(_flight_template_records(html), week_start, week_end)


class PornAlchemyParser(BaseParser):
    site = "pornalchemy"
    name = "PornAlchemy"
    capabilities = {
        "tags": "client",
        "categories": False,
        "date": "client",
        "min_likes": False,
        "cursor": False,
        "order": "client",
        "supported_orders": ["new"],
        "format": "client",
        "approximate_orders": APPROXIMATE_ORDERS,
    }

    def __init__(self, timeout: float = 10):
        self.timeout = timeout

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        if cursor:
            return SearchResult(videos=[], next_cursor="")
        active_filters = dict(filters or {})
        active_filters.setdefault("tags", tags or [])
        order = str(active_filters.get("order", "new"))
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            response = await client.get(CATALOG_URL)
            response.raise_for_status()
        videos = parse_catalog(
            response.text,
            order=order,
            filters=active_filters,
            limit=active_filters.get("limit", MAX_CANDIDATES),
        )
        return SearchResult(videos=videos, next_cursor="")

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            response = await client.get(CATALOG_URL)
            response.raise_for_status()
        return catalog_tags_from_html(response.text)
