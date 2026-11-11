import asyncio
from urllib.parse import urlparse

import httpx

from parsers.base import BaseParser, SearchResult, Video


SITE = "https://goloveai.com"
API = "https://api.golove.ai"
PUBLIC_CDN_HOSTS = {"cdn.golove.ai", "cdn-public.golove.ai"}
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36"
DISALLOWED_TAGS = {"teen", "underage", "minor", "child"}


def _as_query_value(value):
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(item) for item in value)
    return str(value)


def build_params(tags: list[str], filters: dict) -> dict:
    """Build the public character-list request from the observed app contract."""
    params = {"minAge": str(max(18, int(filters.get("min_age", 18) or 18)))}
    if tags:
        params["tags"] = ",".join(
            str(tag).strip().casefold() for tag in tags if str(tag).strip()
        )
    for key in ("gender", "style", "visibility", "max_age", "name", "scope", "view"):
        if filters.get(key) not in (None, ""):
            api_key = {"max_age": "maxAge"}.get(key, key)
            params[api_key] = _as_query_value(filters[key])
    return params


def candidate_page(records: list[dict], cursor: str = "", limit: int = 30) -> tuple[list[dict], str]:
    try:
        offset = max(0, int(cursor or 0))
    except (TypeError, ValueError):
        offset = 0
    size = min(30, max(0, int(limit)))
    page = list(records or [])[offset:offset + size]
    next_offset = offset + len(page)
    next_cursor = str(next_offset) if next_offset < len(records or []) else ""
    return page, next_cursor


def _profile_tags(profile: dict) -> list[str]:
    raw = profile.get("tags", {}) or {}
    if isinstance(raw, dict):
        values = raw.get("EXPLORE", []) or []
    else:
        values = raw
    return [str(value).strip() for value in values if str(value).strip()]


def _public_mp4(value: str) -> bool:
    try:
        parsed = urlparse(str(value or ""))
    except ValueError:
        return False
    return (parsed.scheme == "https" and parsed.hostname in PUBLIC_CDN_HOSTS
            and parsed.path.casefold().endswith(".mp4"))


def parse_character_video(profile: dict) -> Video | None:
    try:
        age = int(profile.get("age"))
    except (TypeError, ValueError):
        return None
    if age < 18:
        return None
    tags = _profile_tags(profile)
    if any(tag.casefold() in DISALLOWED_TAGS for tag in tags):
        return None
    file_url = str(profile.get("video_avatar_url", "") or "")
    username = str(profile.get("username", "") or "").strip()
    if not username or not _public_mp4(file_url):
        return None
    avatar_url = str(profile.get("avatar_url", "") or "")
    return Video(
        site="goloveai",
        file_url=file_url,
        page_url=f"{SITE}/chat/@{username}",
        preview_url=avatar_url,
        title=str(profile.get("name", "GoLove video preview")),
        tags=tags,
        tag_metadata_available=(
            isinstance(profile.get("tags"), list) or
            (isinstance(profile.get("tags"), dict) and
             isinstance(profile["tags"].get("EXPLORE"), list))
        ),
        likes=0,
        date="",
    )


def parse_profiles(profiles: list) -> list[Video]:
    videos = []
    for profile in profiles or []:
        if isinstance(profile, Video):
            videos.append(profile)
            continue
        if not isinstance(profile, dict):
            continue
        video = parse_character_video(profile)
        if video:
            videos.append(video)
    return videos


class GoLoveAIParser(BaseParser):
    site = "goloveai"
    # Public Explore API supplies OR tag filtering. Its direct avatar previews are
    # public; album files, likes, aggregate categories, and list-level order are not.
    capabilities = {
        "tags": "server", "and_or": "server", "exclusions": "client",
        "date": False, "min_likes": False, "categories": False,
        "order": False, "supported_orders": [], "cursor": "client",
    }

    def __init__(self, timeout: float = 10.0, profile_concurrency: int = 6):
        self.timeout = timeout
        self.profile_concurrency = max(1, int(profile_concurrency))

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        limit = min(30, max(0, int(filters.get("limit", 30))))
        params = build_params(tags, filters)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers=headers) as client:
            response = await client.get(f"{API}/character/list", params=params)
            response.raise_for_status()
            records = response.json()
            page, next_cursor = candidate_page(records, cursor, limit)
            semaphore = asyncio.Semaphore(self.profile_concurrency)

            async def fetch_profile(record: dict):
                username = str(record.get("username", "") or "").strip()
                if not username:
                    return None
                async with semaphore:
                    result = await client.get(f"{API}/character/by-username/{username}")
                    result.raise_for_status()
                    return parse_character_video(result.json())

            profiles = await asyncio.gather(
                *(fetch_profile(record) for record in page), return_exceptions=True)
        return SearchResult(videos=parse_profiles(profiles), next_cursor=next_cursor)

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        # The site exposes tags on individual profiles, but no weekly video-tag
        # counts. Do not invent population values for the shared ranked catalog.
        return []
