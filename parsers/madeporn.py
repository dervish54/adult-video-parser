import asyncio
import re
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser

import httpx

from parsers.base import SearchResult, Video

BASE = "https://made.porn"
JSON_API = BASE + "/endpoint/api/json"
MAX_CANDIDATES = 30
CATALOG_SAMPLE_SIZE = 100

ORDER_MAP = {
    "new": "last",
    "top_day": "day",
    "day": "day",
    "top_week": "week",
    "week": "week",
    "top_month": "month",
    "month": "month",
    "top_year": "year",
    "year": "year",
    "hottest": "day",
    "most_liked": "all",
    "trending": "week",
}


def _nonnegative_int(value, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def build_params(filters: dict | None = None, cursor: str = "", limit: int = MAX_CANDIDATES) -> dict:
    filters = filters or {}
    order = str(filters.get("order", "new") or "new").casefold()
    offset = _nonnegative_int(cursor)
    candidate_limit = min(MAX_CANDIDATES, _nonnegative_int(limit, MAX_CANDIDATES))
    return {
        "top": ORDER_MAP.get(order, "last"),
        "limit": str(candidate_limit),
        "from": str(offset),
    }


def next_cursor(cursor: str, returned: int, requested: int) -> str:
    requested = _nonnegative_int(requested)
    if not requested or _nonnegative_int(returned) < requested:
        return ""
    return str(_nonnegative_int(cursor) + requested)


def _parse_count(value) -> int | None:
    if value is None:
        return None
    raw = re.sub(r"[\s,]", "", str(value))
    return int(raw) if raw.isdigit() else None


class _DetailMetadataParser(HTMLParser):
    """Extract the visible likes counter and the labeled properties block."""

    _VOID_ELEMENTS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.properties_present = False
        self.invalid_property = False
        self.property = None
        self.tags = []
        self.like_anchor_depth = None
        self.like_span_depth = None
        self.like_parts = []
        self.likes = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        depth = len(self.stack) + 1

        if tag == "div" and "properties" in classes:
            self.properties_present = True
        if tag == "div" and "property" in classes:
            self.property = {
                "depth": depth,
                "label": [],
                "values": [],
                "current_value": [],
                "label_depth": None,
                "value_depth": None,
            }
        if self.property is not None:
            if tag == "div" and "property-value" in classes:
                self.property["value_depth"] = depth
                self.property["current_value"] = []
            elif (tag == "span" and self.property["label_depth"] is None
                  and self.property["value_depth"] is None):
                self.property["label_depth"] = depth

        if tag == "a" and attributes.get("id") == "like-video":
            self.like_anchor_depth = depth
            self.like_parts = []
        elif (tag == "span" and self.like_anchor_depth is not None
              and self.like_span_depth is None):
            self.like_span_depth = depth

        if tag not in self._VOID_ELEMENTS:
            self.stack.append((tag, classes))

    def handle_startendtag(self, tag, attrs):
        if tag in self._VOID_ELEMENTS:
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        depth = len(self.stack)
        if self.property is not None:
            if (self.property["value_depth"] is not None
                    and depth >= self.property["value_depth"]):
                self.property["current_value"].append(data)
            elif (self.property["label_depth"] is not None
                  and depth >= self.property["label_depth"]):
                self.property["label"].append(data)
        if self.like_span_depth is not None and depth >= self.like_span_depth:
            self.like_parts.append(data)

    def handle_endtag(self, tag):
        match_index = next(
            (index for index in range(len(self.stack) - 1, -1, -1)
             if self.stack[index][0] == tag),
            None,
        )
        if match_index is None:
            return

        depth = match_index + 1
        _, classes = self.stack[match_index]
        if self.property is not None:
            if self.property["label_depth"] == depth:
                self.property["label_depth"] = None
            if self.property["value_depth"] == depth:
                value = re.sub(
                    r"\s+", " ", "".join(self.property["current_value"])
                ).strip()
                if value:
                    self.property["values"].append(value)
                else:
                    self.invalid_property = True
                self.property["value_depth"] = None
            if "property" in classes and self.property["depth"] == depth:
                label = re.sub(r"\s+", " ", "".join(self.property["label"])).strip()
                if label and self.property["values"]:
                    self.tags.extend(
                        f"{label}: {value}" for value in self.property["values"]
                    )
                elif label or self.property["values"]:
                    self.invalid_property = True
                self.property = None

        if self.like_span_depth == depth:
            self.like_span_depth = None
        if self.like_anchor_depth == depth:
            if self.likes is None:
                self.likes = _parse_count("".join(self.like_parts))
            self.like_anchor_depth = None
            self.like_span_depth = None
            self.like_parts = []

        del self.stack[match_index:]


def parse_video_page_metadata(html: str) -> dict:
    parser = _DetailMetadataParser()
    parser.feed(html or "")
    parser.close()
    tags = parser.tags if parser.properties_present and not parser.invalid_property else None
    return {"tags": tags, "likes": parser.likes}


def apply_video_page_metadata(video: Video, html: str) -> dict:
    metadata = parse_video_page_metadata(html)
    if metadata["tags"] is not None:
        video.tags = metadata["tags"]
        video.tag_metadata_available = True
    if metadata["likes"] is not None:
        video.likes = metadata["likes"]
        video.likes_metadata_available = True
    return metadata


def count_catalog_tags(videos: list[Video]) -> list[tuple[str, int, int]]:
    counts = Counter()
    for video in videos:
        if video.tag_metadata_available is not True:
            continue
        for tag in dict.fromkeys(str(value).strip() for value in video.tags if str(value).strip()):
            counts[tag] += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))
    return [(tag, count, position) for position, (tag, count) in enumerate(ranked)]


class MadepornParser:
    """Public Made.Porn feed with tag/like metadata hydrated from video pages."""

    name = "madeporn"
    capabilities = {
        "tags": "client",
        "and_or": "client",
        "exclusions": "client",
        "categories": False,
        "min_likes": "client",
        "format": "client",
        "date": "server",
        "order": "server",
        "cursor": "server",
        "catalog": True,
        "multi_tag_or": "client",
        "supported_orders": ["new", "top_day", "top_week", "top_month"],
        "approximate_orders": {
            "hottest": "Top Day",
            "most_liked": "Top All candidate sample sorted locally by likes; global order unavailable",
            "trending": "Top Week",
        },
    }

    def __init__(self, timeout: float = 10.0):
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            )
        return self._client

    @staticmethod
    def parse_item(item: dict) -> Video:
        ts = item.get("Time") or 0
        date = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else ""
        width = _nonnegative_int(item.get("Width")) or None
        height = _nonnegative_int(item.get("Height")) or None
        raw_tags = item.get("Tags")
        tags = ([str(tag).strip() for tag in raw_tags if str(tag).strip()]
                if isinstance(raw_tags, list) else [])
        likes = _parse_count(item.get("Likes")) if "Likes" in item else None
        return Video(
            site="madeporn",
            file_url=item.get("VideoURLAVC") or item.get("VideoURLAV1") or "",
            page_url=f"{BASE}/v/{item['ID']}" if item.get("ID") else BASE,
            preview_url=item.get("Thumb") or item.get("SourceImageURL") or item.get("URL") or "",
            title=(item.get("Description") or "made.porn").strip() or "made.porn",
            tags=tags,
            likes=likes if likes is not None else 0,
            date=date,
            categories=[],
            width=width,
            height=height,
            tag_metadata_available=True if isinstance(raw_tags, list) else None,
            likes_metadata_available=True if likes is not None else None,
        )

    async def _hydrate_metadata(self, client: httpx.AsyncClient,
                                videos: list[Video], require_likes: bool = False) -> str:
        targets = [video for video in videos if (
            video.tag_metadata_available is not True or
            (require_likes and video.likes_metadata_available is not True)
        )]
        if not targets:
            return ""

        async def fetch_detail(video):
            response = await client.get(
                video.page_url,
                headers={"Accept": "text/html,application/xhtml+xml"},
            )
            response.raise_for_status()
            apply_video_page_metadata(video, response.text)
            return (
                video.tag_metadata_available is True and
                (not require_likes or video.likes_metadata_available is True)
            )

        semaphore = asyncio.Semaphore(5)

        async def limited_fetch(video):
            async with semaphore:
                return await fetch_detail(video)

        results = await asyncio.gather(
            *(limited_fetch(video) for video in targets), return_exceptions=True
        )
        if all(result is True for result in results):
            return ""
        requested = "tags and minimum likes" if require_likes else "tags"
        return f"Made.porn could not verify {requested} for every video candidate"

    async def search(self, tags, filters, cursor=""):
        filters = dict(filters or {})
        limit = min(MAX_CANDIDATES, _nonnegative_int(filters.get("limit", MAX_CANDIDATES), MAX_CANDIDATES))
        if not limit:
            return SearchResult([])

        client = await self._get_client()
        params = build_params(filters, cursor, limit)
        items = await self._fetch(client, params)
        videos = [self.parse_item(it) for it in items]
        need_likes = _nonnegative_int(filters.get("min_likes")) > 0
        metadata_error = await self._hydrate_metadata(client, videos, need_likes)
        if metadata_error:
            return SearchResult([], skip_reason=metadata_error)

        date_from = str(filters.get("date_from") or "")[:10]
        date_to = str(filters.get("date_to") or "")[:10]
        if date_from:
            videos = [video for video in videos if video.date[:10] and video.date[:10] >= date_from]
        if date_to:
            videos = [video for video in videos if video.date[:10] and video.date[:10] <= date_to]
        order = str(filters.get("order", "new") or "new").casefold()
        if order == "most_liked":
            videos.sort(key=lambda video: video.likes, reverse=True)
        return SearchResult(
            videos=videos[:limit],
            next_cursor=next_cursor(cursor, len(items), limit),
        )

    async def _fetch(self, client, params: dict):
        r = await client.get(JSON_API + "/get-last-videos", params=params)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    async def fetch_catalog_tags(self):
        client = await self._get_client()
        items = await self._fetch(client, {
            "top": "week",
            "limit": str(CATALOG_SAMPLE_SIZE),
            "from": "0",
        })
        videos = [self.parse_item(item) for item in items if item.get("ID")]
        metadata_error = await self._hydrate_metadata(client, videos)
        if metadata_error:
            raise RuntimeError(f"{metadata_error}; catalog sample was not updated")
        return count_catalog_tags(videos)
