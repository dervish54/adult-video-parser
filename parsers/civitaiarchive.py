"""Explicit video previews attached to CivArchive model versions."""
import asyncio
import datetime
import json
import re
from collections import Counter
from urllib.parse import urljoin

import httpx

from parsers.base import BaseParser, SearchResult, Video


BASE = "https://civitaiarchive.com"
ORDER_PATHS = {
    "new": "latest-models",
    "top_day": "hot-models",       # Closest public period is one week.
    "top_week": "hot-models",
    "top_month": "trending-models",
    "hottest": "hot-models",
    "most_liked": "top-models",   # Ranked by downloads, not video likes.
    "trending": "trending-models",
}
MAX_PAGE = 20  # The site's total_hits stops at 1000, 50 records per page.


def read_page(html: str) -> dict:
    match = re.search(
        r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE,
    )
    if not match:
        raise ValueError("CivArchive page has no Next.js data")
    return json.loads(match.group(1))["props"]["pageProps"]


def parse_model_video(raw: dict) -> Video | None:
    file_url = str(raw.get("video_url") or "")
    if raw.get("is_nsfw") is not True or not file_url.lower().split("?", 1)[0].endswith(".mp4"):
        return None
    path = str(raw.get("url") or "")
    if not path.startswith("/models/"):
        return None
    created = raw.get("created_at")
    try:
        date = datetime.datetime.fromtimestamp(int(created), datetime.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        date = ""
    return Video(
        site="civitaiarchive",
        file_url=file_url,
        page_url=urljoin(BASE, path),
        preview_url=str(raw.get("image_url") or ""),
        title=str(raw.get("name") or "CivArchive video preview"),
        tags=[str(tag) for tag in raw.get("tags") or []],
        categories=[str(value) for value in (raw.get("type"), raw.get("base_model")) if value],
        likes=0,
        views=max(0, int(raw.get("download_count") or 0)),
        views_metadata_available=False,
        downloads_metadata_available=False,
        date=date,
        tag_metadata_available=isinstance(raw.get("tags"), list),
        likes_metadata_available=False,
        username=str(raw.get("username") or ""),
    )


def build_requests(tags: list[str], filters: dict, model_types: list[str],
                   base_models: list[str]) -> list[tuple[str, dict]]:
    path = ORDER_PATHS.get(filters.get("order", "new"), "latest-models")
    base = {"platform": "civitai", "rating": "explicit"}
    type_names = {value.casefold(): value for value in model_types}
    base_names = {value.casefold(): value for value in base_models}
    branches = []
    for tag in dict.fromkeys(str(t).strip() for t in tags if str(t).strip()):
        branches.append({"tags": tag})
    for category in dict.fromkeys(str(c).strip() for c in filters.get("categories", [])
                                  if str(c).strip()):
        key = category.casefold()
        if key in type_names:
            branches.append({"type": type_names[key]})
        elif key in base_names:
            branches.append({"base_model": base_names[key]})
    if not branches:
        branches = [{}]
    return [(path, {**base, **branch}) for branch in branches]


class CivitaiArchiveParser(BaseParser):
    site = "civitaiarchive"
    capabilities = {
        "tags": "server", "and_or": "client", "exclusions": "client",
        "categories": "server", "min_likes": False, "date": "server",
        "order": "server", "cursor": True, "format": "client",
        "supported_orders": ["new", "top_week", "top_month"],
        "approximate_orders": {
            "top_day": "Top Week (shortest available period)",
            "most_liked": "Top Quarter by model downloads; no video likes",
        },
    }

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout
        self._catalog_sample_date = ""
        self._catalog_sample: list[dict] = []

    @staticmethod
    def unsupported_reason(filters: dict) -> str:
        if int(filters.get("min_likes", 0) or 0) > 0:
            return "CivArchive has download counts but no video like counts"
        return ""

    async def _page(self, client: httpx.AsyncClient, path: str, params: dict) -> dict:
        response = await client.get(f"{BASE}/{path}", params=params)
        response.raise_for_status()
        return read_page(response.text)

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        filters = dict(filters or {})
        reason = self.unsupported_reason(filters)
        if reason:
            return SearchResult([], skip_reason=reason)
        requested_tags = list(filters.get("tags") or tags or [])
        limit = min(30, max(0, int(filters.get("limit", 30) or 0)))
        if not limit:
            return SearchResult([])
        try:
            states = json.loads(cursor) if cursor else []
        except (ValueError, TypeError):
            states = []
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0"}) as client:
            first = await self._page(client, ORDER_PATHS.get(filters.get("order", "new"), "latest-models"),
                                     {"platform": "civitai", "rating": "explicit"})
            options = first.get("filterOptions") or {}
            types = options.get("modelTypes") or []
            bases = options.get("baseModels") or []
            requested_categories = [str(c).casefold() for c in filters.get("categories", [])]
            known = {str(c).casefold() for c in types + bases}
            if any(category not in known for category in requested_categories):
                return SearchResult([], skip_reason="CivArchive category is not a supported model type or base model")
            requests = build_requests(requested_tags, filters, types, bases)
            if len(states) != len(requests):
                states = [{"page": 1, "offset": 0} for _ in requests]
            batches = []
            for index, (path, params) in enumerate(requests):
                page = max(1, int(states[index].get("page", 1)))
                offset = max(0, int(states[index].get("offset", 0)))
                if page > MAX_PAGE:
                    batches.append([])
                    continue
                payload = first if page == 1 and not requested_tags and not requested_categories else await self._page(
                    client, path, {**params, "page": page})
                rows = (payload.get("data") or {}).get("results") or []
                videos = [video for video in (parse_model_video(row) for row in rows) if video]
                batches.append(videos[offset:])
                states[index]["available"] = len(videos)
                states[index]["rows"] = len(rows)
            result, seen = [], set()
            consumed = [0] * len(requests)
            while len(result) < limit and any(batches):
                for index, batch in enumerate(batches):
                    if not batch:
                        continue
                    video = batch.pop(0)
                    consumed[index] += 1
                    if video.file_url not in seen:
                        seen.add(video.file_url)
                        result.append(video)
                        if len(result) >= limit:
                            break
            for index, state in enumerate(states):
                state["offset"] += consumed[index]
                if state.get("rows", 0) < 50 or state["offset"] >= state.get("available", 0):
                    state["page"] += 1
                    state["offset"] = 0
                state.pop("available", None)
                state.pop("rows", None)
            next_cursor = json.dumps(states) if any(state["page"] <= MAX_PAGE for state in states) else ""
            return SearchResult(result, next_cursor)

    async def _recent_video_sample(self) -> list[dict]:
        today = datetime.date.today().isoformat()
        if self._catalog_sample_date == today:
            return self._catalog_sample
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     limits=httpx.Limits(max_connections=5)) as client:
            semaphore = asyncio.Semaphore(5)

            async def fetch(page: int) -> list[dict]:
                async with semaphore:
                    payload = await self._page(client, "latest-models", {
                        "platform": "civitai", "rating": "explicit", "page": page})
                    return (payload.get("data") or {}).get("results") or []

            pages = await asyncio.gather(*(fetch(page) for page in range(1, MAX_PAGE + 1)))
        start = datetime.date.today() - datetime.timedelta(days=6)
        rows = [raw for page in pages for raw in page if parse_model_video(raw) and
                datetime.datetime.fromtimestamp(int(raw.get("created_at") or 0),
                                                datetime.timezone.utc).date() >= start]
        self._catalog_sample = rows
        self._catalog_sample_date = today
        return rows

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        rows = await self._recent_video_sample()
        counts = Counter(str(tag) for row in rows for tag in row.get("tags") or [])
        return [(tag, count, index) for index, (tag, count) in enumerate(counts.most_common())]

    async def fetch_catalog_categories(self) -> list[tuple[str, int, int]]:
        rows = await self._recent_video_sample()
        counts = Counter(str(value) for row in rows
                         for value in (row.get("type"), row.get("base_model")) if value)
        return [(category, count, index) for index, (category, count) in enumerate(counts.most_common())]
