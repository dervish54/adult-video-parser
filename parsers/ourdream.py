import asyncio
import datetime
import json
import re

import httpx

from parsers.base import BaseParser, SearchResult, Video


SITE = "https://ourdream.ai"
MEDIA_HOST = "https://vid.ourdream.ai/"
TAG_HOST = "https://img.ourdream.ai/thumb/"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36"
VIDEO_CATEGORY_SLUGS = frozenset({
    "ai-anal-porn", "ai-anime-porn", "ai-bbw-porn", "ai-blonde", "ai-cowgirl",
    "ai-creampie", "ai-cumshot-video", "ai-daddy-porn", "ai-deepthroat-porn",
    "ai-femboy-porn", "ai-futa-porn", "ai-generated-blowjob", "ai-generated-hentai",
    "ai-generated-porn", "ai-japanese-porn", "ai-latina-porn", "ai-milf-porn",
    "ai-missionary-sex", "ai-porn-big-ass", "ai-porn-chat", "ai-porn-doggystyle",
    "ai-porn-on-pornhub", "ai-porn-videos", "ai-sissy-porn", "ai-threesome-porn",
    "ai-tranny-porn", "ai-twink-porn", "ai-xxx", "arab-ai-porn", "asian-ai-porn",
    "asian-porn-star", "bareback-porn", "best-ai-porn", "big-tits-ai-porn",
    "big-tits-hentai", "black-ai-porn", "black-porn-star", "black-tranny-porn",
    "candy-ai-porn", "cartoon-ai-porn", "ebony-hentai", "free-ai-porn",
    "futanari-porn", "gay-ai-porn", "gay-asian-porn", "gay-bear-porn",
    "gay-jock-porn", "goth-porn", "hentai-blowjob", "hentai-porn", "indian-ai-porn",
    "janitor-ai-porn", "korean-ai-porn", "ladyboy-porn", "muscle-gay-porn",
    "nude-ai-videos", "pov-ai-porn", "realistic-ai-porn", "shemale-porn",
    "trans-porn", "uncensored-hentai",
})


def build_params(tags: list[str], filters: dict, cursor: str = "") -> dict:
    # A live comparison showed that the SSR payload is identical with and without
    # ?tag=. Keep site filtering client-side until a server-side contract is verified.
    return {}


def parse_characters(page_html: str) -> list[dict]:
    decoder = json.JSONDecoder()
    for match in re.finditer(r"self\.__next_f\.push\(", page_html):
        try:
            value, _ = decoder.raw_decode(page_html, match.end())
        except json.JSONDecodeError:
            continue
        if not isinstance(value, list) or len(value) < 2 or not isinstance(value[1], str):
            continue
        payload = value[1]
        marker = '"typesenseInitial":'
        position = payload.find(marker)
        if position < 0:
            continue
        try:
            initial, _ = decoder.raw_decode(payload, position + len(marker))
        except json.JSONDecodeError:
            continue
        characters = initial.get("characters", []) if isinstance(initial, dict) else []
        if isinstance(characters, list):
            return [item for item in characters if isinstance(item, dict)]
    return []


def _date_value(value: str) -> str:
    raw = str(value or "")
    if raw.startswith("$D"):
        raw = raw[2:]
    try:
        return datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return ""


def parse_explore_videos(page_html: str) -> list[Video]:
    videos = []
    for character in parse_characters(page_html):
        display_id = str(character.get("displayId", "")).strip()
        if not display_id:
            continue
        try:
            age = int(character.get("age"))
        except (TypeError, ValueError):
            continue
        tags = list(character.get("tags", []) or [])
        if age < 18 or any(str(tag).casefold() in {"teen", "underage", "minor"} for tag in tags):
            continue
        links = character.get("displayImageUrls", [])
        if not isinstance(links, list):
            continue
        file_urls = list(dict.fromkeys(
            str(link) for link in links
            if isinstance(link, str) and link.startswith(MEDIA_HOST)
        ))
        preview_url = next((str(link) for link in links
                            if isinstance(link, str) and link.startswith(TAG_HOST)), "")
        for file_url in file_urls:
            videos.append(Video(
                site="ourdream",
                file_url=file_url,
                page_url=f"{SITE}/c/{display_id}",
                preview_url=preview_url,
                title=str(character.get("name", "OurDream video")),
                tags=tags,
                categories=([character["mainCategory"]]
                            if character.get("mainCategory") else []),
                tag_metadata_available=isinstance(character.get("tags"), list),
                likes=int(character.get("likeCount", 0) or 0),
                likes_metadata_available=False,
                date=_date_value(character.get("createdAt", "")),
            ))
    return videos


def _video_objects_from_flight(page_html: str) -> list[dict]:
    decoder = json.JSONDecoder()
    objects = []
    marker = '{"@type":"VideoObject"'
    for match in re.finditer(r"self\.__next_f\.push\(", page_html):
        try:
            call, _ = decoder.raw_decode(page_html, match.end())
        except json.JSONDecodeError:
            continue
        if not isinstance(call, list) or len(call) < 2 or not isinstance(call[1], str):
            continue
        payload = call[1]
        position = 0
        while True:
            position = payload.find(marker, position)
            if position < 0:
                break
            try:
                item, end = decoder.raw_decode(payload, position)
            except json.JSONDecodeError:
                position += len(marker)
                continue
            if isinstance(item, dict) and item.get("@type") == "VideoObject":
                objects.append(item)
            position = end
    return objects


def parse_video_library_page(
    page_html: str, category_slug: str, page: int = 1
) -> tuple[list[Video], str]:
    if not re.fullmatch(r"[a-z0-9-]+", str(category_slug or "")):
        return [], ""

    videos = []
    seen = set()
    for item in _video_objects_from_flight(page_html):
        page_url = str(item.get("url") or "")
        preview_url = str(item.get("thumbnailUrl") or "")
        if not page_url.startswith(f"{SITE}/video/") or not preview_url.startswith(
            "https://static.ourdream.ai/"
        ):
            continue
        if page_url in seen:
            continue
        seen.add(page_url)
        title = str(item.get("name") or "OurDream video").strip()
        title = re.sub(r"^ourdream\s*\|\s*", "", title, flags=re.IGNORECASE)
        videos.append(Video(
            site="ourdream",
            page_url=page_url,
            preview_url=preview_url,
            title=title,
            categories=[category_slug],
            date=_date_value(item.get("uploadDate", "")),
            tag_metadata_available=False,
        ))

    next_page = int(page) + 1
    next_link = re.compile(
        rf"/videos/{re.escape(category_slug)}\?page={next_page}(?:[^0-9]|$)"
    )
    next_cursor = str(next_page) if next_link.search(page_html) else ""
    return videos, next_cursor


def encode_video_library_cursor(states: dict[str, tuple[int, int]]) -> str:
    categories = {}
    for slug, state in states.items():
        if slug not in VIDEO_CATEGORY_SLUGS or not isinstance(state, (tuple, list)) or len(state) != 2:
            continue
        try:
            page, offset = int(state[0]), int(state[1])
        except (TypeError, ValueError):
            continue
        if page >= 0 and offset >= 0:
            categories[slug] = {"page": page, "offset": offset}
    if not any(value["page"] > 0 for value in categories.values()):
        return ""
    return json.dumps({"categories": categories}, separators=(",", ":"), sort_keys=True)


def build_video_library_requests(
    categories: list[str], cursor: str = ""
) -> list[tuple[str, int, int]]:
    states = {}
    if cursor:
        try:
            payload = json.loads(cursor)
            raw_states = payload.get("categories", {}) if isinstance(payload, dict) else {}
            if isinstance(raw_states, dict):
                states = raw_states
        except (json.JSONDecodeError, TypeError):
            states = {}

    requests = []
    for slug in dict.fromkeys(str(value).strip() for value in categories or []):
        if slug not in VIDEO_CATEGORY_SLUGS:
            continue
        state = states.get(slug, {})
        if not isinstance(state, dict):
            state = {}
        try:
            page = int(state.get("page", 1))
            offset = int(state.get("offset", 0))
        except (TypeError, ValueError):
            page, offset = 1, 0
        if page > 0 and offset >= 0:
            requests.append((slug, page, offset))
    return requests


def advance_video_library_cursor(
    requests: list[tuple[str, int, int]], page_sizes: dict[str, int],
    next_pages: dict[str, int], emitted: dict[str, int],
) -> str:
    states = {}
    for slug, page, offset in requests:
        next_offset = offset + max(0, int(emitted.get(slug, 0)))
        page_size = max(0, int(page_sizes.get(slug, 0)))
        next_page = max(0, int(next_pages.get(slug, 0)))
        if next_offset < page_size:
            states[slug] = (page, next_offset)
        elif next_page:
            states[slug] = (next_page, 0)
        else:
            states[slug] = (0, 0)
    return encode_video_library_cursor(states)


def interleave_video_batches(
    batches: list[tuple[str, list]], limit: int = 30
) -> tuple[list, dict[str, int]]:
    queues = [(key, list(values)) for key, values in batches if values]
    selected, emitted = [], {}
    limit = max(0, int(limit))
    while queues and len(selected) < limit:
        remaining = []
        for key, values in queues:
            if values and len(selected) < limit:
                selected.append(values.pop(0))
                emitted[key] = emitted.get(key, 0) + 1
            if values:
                remaining.append((key, values))
        queues = remaining
    return selected, emitted


def build_ourdream_query_plan(
    tags: list[str], filters: dict, cursor: str = ""
) -> tuple[bool, list[tuple[str, int, int]]]:
    categories = list(filters.get("categories", []) or [])
    try:
        min_likes = int(filters.get("min_likes", 0) or 0)
    except (TypeError, ValueError):
        min_likes = 0
    has_unverifiable_category_filters = bool(
        filters.get("excluded_tags") or min_likes > 0
    )
    use_explore = not categories or bool(tags) or has_unverifiable_category_filters
    category_requests = []
    if categories and not has_unverifiable_category_filters:
        category_requests = build_video_library_requests(categories, cursor)
    return use_explore, category_requests


def catalog_tags_from_weekly_counts(counts: dict[str, int] | None) -> list[tuple[str, int, int]]:
    if not counts:
        return []
    ranked = sorted(counts, key=lambda tag: counts[tag], reverse=True)
    return [(tag, int(counts[tag]), position) for position, tag in enumerate(ranked)]


def catalog_categories_from_weekly_records(
    videos_by_category: dict[str, list[Video]], today: datetime.date | None = None,
) -> list[tuple[str, int, int]]:
    today = today or datetime.date.today()
    first_day = today - datetime.timedelta(days=6)
    counts = {}
    for category in VIDEO_CATEGORY_SLUGS:
        urls = set()
        for video in (videos_by_category or {}).get(category, []):
            if not video.page_url or not video.date:
                continue
            try:
                uploaded = datetime.date.fromisoformat(str(video.date)[:10])
            except ValueError:
                continue
            if first_day <= uploaded <= today:
                urls.add(video.page_url)
        counts[category] = len(urls)

    ranked = sorted(counts, key=lambda category: (-counts[category], category))
    return [(category, counts[category], position)
            for position, category in enumerate(ranked)]


class OurDreamParser(BaseParser):
    site = "ourdream"
    # Public Explore HTML is usable; its UI pagination and sort controls do not expose
    # a stable public cursor or a documented sort parameter.
    capabilities = {
        "tags": "client", "and_or": "client", "exclusions": "client",
        "date": "client", "min_likes": "client", "categories": "client",
        "order": False, "supported_orders": [], "cursor": "client",
    }

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Referer": f"{SITE}/",
        })

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        use_explore, category_requests = build_ourdream_query_plan(tags, filters, cursor)
        batches = []
        page_sizes, next_pages = {}, {}
        async with self._client() as client:
            if use_explore:
                response = await client.get(SITE + "/", params=build_params(tags, filters, cursor))
                response.raise_for_status()
                batches.append(("__explore__", parse_explore_videos(response.text)[:30]))

            async def fetch_category(request):
                slug, page, offset = request
                params = {"page": page} if page > 1 else None
                response = await client.get(f"{SITE}/videos/{slug}", params=params)
                response.raise_for_status()
                videos, next_cursor = parse_video_library_page(response.text, slug, page)
                return slug, page, offset, videos, int(next_cursor or 0)

            category_pages = await asyncio.gather(
                *(fetch_category(request) for request in category_requests)
            )

        for slug, page, offset, videos, next_page in category_pages:
            page_sizes[slug] = len(videos)
            next_pages[slug] = next_page
            batches.append((slug, videos[offset:]))

        limit = min(30, max(0, int(filters.get("limit", 30) or 0)))
        candidates, emitted = interleave_video_batches(batches, limit)
        next_cursor = advance_video_library_cursor(
            category_requests, page_sizes, next_pages, emitted
        )
        return SearchResult(candidates, next_cursor)

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        # Explore SSR is a changing page sample, not a seven-day population count.
        return catalog_tags_from_weekly_counts(None)

    async def fetch_catalog_categories(self) -> list[tuple[str, int, int]]:
        today = datetime.date.today()
        first_day = today - datetime.timedelta(days=6)
        semaphore = asyncio.Semaphore(4)

        async with self._client() as client:
            async def inspect(category: str) -> tuple[str, list[Video]]:
                page = 1
                pages_checked = 0
                videos_by_url = {}
                while page and pages_checked < 100:
                    params = {"page": page} if page > 1 else None
                    async with semaphore:
                        response = await client.get(
                            f"{SITE}/videos/{category}", params=params
                        )
                    response.raise_for_status()
                    videos, next_cursor = parse_video_library_page(
                        response.text, category, page
                    )
                    pages_checked += 1
                    for video in videos:
                        if video.page_url:
                            if not video.date:
                                raise RuntimeError(
                                    f"OurDream category {category} returned a video without uploadDate"
                                )
                            videos_by_url[video.page_url] = video

                    dates = [datetime.date.fromisoformat(video.date[:10])
                             for video in videos if video.date]
                    oldest_on_page = min(dates, default=None)
                    if not next_cursor or (oldest_on_page and oldest_on_page < first_day):
                        break
                    page = int(next_cursor)
                else:
                    raise RuntimeError(
                        f"OurDream category {category} exceeded the 100-page catalog limit"
                    )
                return category, list(videos_by_url.values())

            results = await asyncio.gather(*(
                inspect(category) for category in sorted(VIDEO_CATEGORY_SLUGS)
            ))

        videos_by_category = dict(results)
        if not any(videos_by_category.values()):
            raise RuntimeError("OurDream category pages returned no parseable videos")
        return catalog_categories_from_weekly_records(videos_by_category, today)
