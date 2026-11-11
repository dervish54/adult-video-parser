import asyncio
import csv
import datetime
import re
from html.parser import HTMLParser

import httpx

from parsers.base import BaseParser, SearchResult, Video

BASE = "https://stuffer.ai"
SEARCH_URL = BASE + "/search-images"
RECENT_URL = BASE + "/recent-images"
TOP_VIEWS_URL = BASE + "/top-images"
TOP_SCORE_URL = BASE + "/top-score-images"
CARD_RE = re.compile(r'href="(/I/[A-Za-z0-9]+)"')
THUMB_RE = re.compile(r'^(https://[^/]+)/video-thumbnail/(.+?)-thumb\.mp4$')
CATEGORY_NAMES = {"sbbw": "SBBW", "fur": "Furry", "furry": "Furry"}

# Stuffer exposes these video windows. Its nearest week/month windows are 2 weeks
# and 3 months, respectively.
ORDER_PROFILES = {
    "new": {"kind": "recent", "sort": "recent"},
    "top_day": {"kind": "score", "sort": "score", "hours": 24},
    "top_week": {"kind": "score", "sort": "score", "hours": 336,
                 "approximation": "2 weeks"},
    "top_month": {"kind": "score", "sort": "score", "hours": 2160,
                   "approximation": "3 months"},
    "hottest": {"kind": "score", "sort": "score", "hours": 3},
    "most_liked": {"kind": "score", "sort": "score", "hours": -1},
    "trending": {"kind": "views", "sort": "views", "hours": 336,
                 "approximation": "2 weeks"},
}

ORDER_MAP = {
    "new": "recent",
    "recent": "recent",
    "date": "recent",
    "top_day": "score",
    "top_week": "score",
    "top_month": "score",
    "hottest": "score",
    "most_liked": "score",
    "score": "score",
    "upvotes": "score",
    "favcount": "score",
    "rank": "score",
    "curated": "score",
    "trending": "views",
    "views": "views",
}


def _mode_profile(filters: dict) -> dict:
    order = str((filters or {}).get("order", "new") or "new").casefold()
    return ORDER_PROFILES.get(order, ORDER_PROFILES["new"])


def _canonical_categories(values: list) -> list[str]:
    seen, result = set(), []
    for value in values or []:
        key = str(value or "").strip().casefold().replace("_", " ").replace("-", " ")
        name = CATEGORY_NAMES.get(key)
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            result.append(name)
    return result


def _category_slug(name: str) -> str:
    return "sbbw" if name == "SBBW" else "fur"


def file_url_from_thumbnail(thumbnail: str) -> str:
    m = THUMB_RE.match(thumbnail or "")
    if not m:
        return ""
    host, stem = m.groups()
    return f"{host}/video/{stem}.mp4"


def parse_cards(html: str) -> list[Video]:
    # Static HTML is a JS shell; cards appear only in rendered DOM
    # (Playwright) or gallery API responses using the same /I/ links.
    seen, out = set(), []
    for m in CARD_RE.findall(html):
        if m not in seen:
            seen.add(m)
            out.append(Video(site="stuffer", page_url=BASE + m, title="stuffer"))
    return out


def _date_ms(value: str, end_of_day: bool = False) -> str:
    try:
        d = datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return ""
    hour, minute, second = (23, 59, 59) if end_of_day else (0, 0, 0)
    dt = datetime.datetime(d.year, d.month, d.day, hour, minute, second,
                           tzinfo=datetime.timezone.utc)
    return str(int(dt.timestamp() * 1000))


def _window_ms(hours: int) -> tuple[str, str]:
    end = datetime.datetime.now(datetime.timezone.utc)
    start = end - datetime.timedelta(hours=hours)
    return str(int(start.timestamp() * 1000)), str(int(end.timestamp() * 1000))


def build_params(tags: list[str], filters: dict, limit: int) -> dict:
    filters = filters or {}
    order = str(filters.get("order", "new") or "new").casefold()
    profile = _mode_profile(filters)
    params = {
        "query": " ".join(str(tag).strip() for tag in (tags or []) if str(tag).strip()),
        "mediaType": "videos",
        "limit": str(max(0, min(1000, int(limit or 0)))),
        "sort": ORDER_MAP.get(order, "score"),
    }
    if filters.get("min_likes"):
        params["minUpvotes"] = str(max(0, int(filters["min_likes"])))
    for key, api_key in (("min_views", "minViews"), ("min_duration", "minDuration"),
                         ("max_duration", "maxDuration")):
        value = filters.get(key)
        if value not in (None, ""):
            number = max(0, float(value))
            params[api_key] = str(int(number)) if number.is_integer() else str(number)
    model_id = filters.get("model_id", filters.get("modelId"))
    if model_id not in (None, "", "all"):
        params["modelId"] = str(model_id)
    username = str(filters.get("username") or "").strip()
    if username:
        params["username"] = username
    if filters.get("only_mine"):
        params["onlyMine"] = "true"

    start = _date_ms(filters.get("date_from", ""))
    end = _date_ms(filters.get("date_to", ""), end_of_day=True)
    if start or end:
        if start:
            params["startMs"] = start
        if end:
            params["endMs"] = end
    elif profile.get("hours", 0) > 0:
        params["startMs"], params["endMs"] = _window_ms(profile["hours"])
    return params


def _top_request(path: str, hours: int, category: str = "",
                 filters: dict | None = None) -> dict:
    params = {"hours": str(hours), "mediaType": "videos"}
    if category:
        params["include"] = _category_slug(category)
    model = (filters or {}).get("model_id", (filters or {}).get("model"))
    if model not in (None, "", "all"):
        params["model"] = str(model)
    request = {"path": path.removeprefix(BASE), "params": params}
    if category:
        request["category"] = category
    return request


def build_request_plan(tags: list[str], filters: dict) -> dict:
    """Build only requests whose video, category, and time semantics were verified."""
    filters = filters or {}
    order = str(filters.get("order", "new") or "new").casefold()
    profile = _mode_profile(filters)
    limit = max(0, min(30, int(filters.get("limit", 30) or 0)))
    selected_tags = [str(tag).strip() for tag in (filters.get("tags") or tags or [])
                     if str(tag).strip()]
    selected_categories = _canonical_categories(filters.get("categories", []))
    excluded_categories = _canonical_categories(
        filters.get("excluded_categories", [])
    )
    requests, membership_requests = [], []
    category_filter_active = bool(selected_categories or excluded_categories)

    if not limit:
        return {"requests": [], "membership_requests": [], "skip_reason": "",
                "week_approximation": ""}

    if filters.get("only_mine"):
        return {"requests": [], "membership_requests": [],
                "skip_reason": "Only mine requires a signed-in Stuffer profile",
                "week_approximation": ""}

    if category_filter_active and order == "new":
        return {
            "requests": [], "membership_requests": [],
            "skip_reason": "Stuffer cannot verify category filters in New or tag-search feeds",
            "week_approximation": "",
        }
    if category_filter_active and (filters.get("date_from") or filters.get("date_to")):
        return {
            "requests": [], "membership_requests": [],
            "skip_reason": "Stuffer category feeds cannot verify a custom date range",
            "week_approximation": "",
        }
    if excluded_categories and order == "most_liked":
        return {
            "requests": [], "membership_requests": [],
            "skip_reason": "Stuffer cannot verify excluded categories across its capped all-time feed",
            "week_approximation": "",
        }
    if order == "new" and not selected_tags and (filters.get("min_views") or filters.get("username")):
        return {"requests": [], "membership_requests": [],
                "skip_reason": "Stuffer recent feed cannot verify views or username filters",
                "week_approximation": ""}

    if selected_tags:
        queries = selected_tags
        if str(filters.get("match_mode", "or")).casefold() == "and":
            queries = [" ".join(selected_tags)]
        for query in queries:
            requests.append({
                "kind": "tag",
                "path": "/search-images",
                "params": build_params([query], filters, limit),
            })

    if selected_categories:
        # include=category is verified for /top-images, but /top-score-images
        # returned still-image rows when tested with video mode. Category results
        # therefore use the verified Top Viewed endpoint.
        for category in selected_categories:
            request = _top_request(TOP_VIEWS_URL, profile.get("hours", 336), category, filters)
            request["kind"] = "category"
            requests.append(request)

    if not selected_tags and not selected_categories:
        if profile["kind"] == "recent":
            requests.append({"kind": "recent", "path": "/recent-images",
                             "params": {"show": "videos"}})
        else:
            path = TOP_SCORE_URL if profile["kind"] == "score" else TOP_VIEWS_URL
            requests.append({"kind": "top", **_top_request(path, profile["hours"], filters=filters)})

    if excluded_categories:
        for category in excluded_categories:
            request = _top_request(TOP_VIEWS_URL, profile.get("hours", 336), category, filters)
            request["kind"] = "excluded_category"
            membership_requests.append(request)

    return {
        "requests": requests,
        "membership_requests": membership_requests,
        "skip_reason": "",
        "week_approximation": profile.get("approximation", ""),
        "category_sort_note": (
            "category results use Top Viewed; Stuffer's Top Rated video category feed was not verified"
            if selected_categories else ""
        ),
    }


def parse_item(item: dict, prompt: str | None = None,
               categories: list[str] | None = None,
               matched_tag: str = "") -> Video:
    item = item or {}
    item_id = item.get("id")
    raw_prompt = item.get("prompt") if prompt is None else prompt
    actual_prompt = str(raw_prompt or "").strip()
    thumbnail = str(item.get("thumbnail") or "")
    image = str(item.get("image") or "")
    likes_known = "upvotes" in item or "score" in item
    direct_video = image if image.casefold().split("?", 1)[0].endswith(".mp4") else ""
    duration = item.get("duration")
    try:
        duration = float(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        duration = None
    prompt_tags = [t.strip().lower() for t in re.split(r"[,\n]", actual_prompt) if t.strip()]
    if matched_tag and matched_tag.casefold() not in prompt_tags:
        prompt_tags.append(matched_tag.casefold())
    return Video(
        site="stuffer",
        file_url=direct_video or file_url_from_thumbnail(thumbnail),
        page_url=f"{BASE}/I/{item_id}" if item_id is not None else "",
        preview_url=thumbnail,
        title=actual_prompt[:80] or f"stuffer #{item_id}",
        tags=prompt_tags,
        likes=int(item.get("upvotes") or item.get("score") or 0),
        date=str(item.get("created_at", "")),
        categories=list(categories or []),
        tag_metadata_available=True if (prompt is not None or "prompt" in item) else None,
        likes_metadata_available=True if likes_known else None,
        views=int(item.get("views") or 0),
        views_metadata_available=(
            "views" in item and item.get("views") is not None
        ),
        duration=duration,
        username=str(item.get("username") or ""),
    )


def item_matches_site_filters(item: dict, filters: dict) -> bool | None:
    """Return None when a top/recent response lacks data for an active filter."""
    for filter_key, item_key, comparison in (
        ("min_views", "views", lambda value, limit: value >= limit),
        ("min_duration", "duration", lambda value, limit: value >= limit),
        ("max_duration", "duration", lambda value, limit: value <= limit),
    ):
        limit = (filters or {}).get(filter_key)
        if limit in (None, ""):
            continue
        value = (item or {}).get(item_key)
        if value in (None, ""):
            return None
        try:
            if not comparison(float(value), float(limit)):
                return False
        except (TypeError, ValueError):
            return None

    username = str((filters or {}).get("username") or "").strip()
    if username:
        value = str((item or {}).get("username") or "").strip()
        if not value:
            return None
        if value.casefold() != username.casefold():
            return False
    return True


class _PromptExtractor(HTMLParser):
    def __init__(self, video_id):
        super().__init__(convert_charrefs=True)
        self.prompt_id = f"prompt-{video_id}"
        self.active = False
        self.found = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "p" and dict(attrs).get("id") == self.prompt_id:
            self.active = True
            self.found = True

    def handle_endtag(self, tag):
        if self.active and tag == "p":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def parse_detail_prompt(html: str, video_id) -> str | None:
    parser = _PromptExtractor(video_id)
    parser.feed(html or "")
    if not parser.found:
        return None
    return " ".join(" ".join(parser.parts).split())


def parse_detail_likes(html: str, video_id) -> int | None:
    match = re.search(
        rf'<button[^>]*id="upvoteButton-{re.escape(str(video_id))}"[^>]*>'
        rf'.*?<span>\s*(\d+)\s*</span>', html or "", re.IGNORECASE | re.DOTALL,
    )
    return int(match.group(1)) if match else None


def page_from_cursor(items: list, cursor: str, limit: int) -> tuple[list, str]:
    try:
        offset = max(0, int(cursor or 0))
    except (TypeError, ValueError):
        offset = 0
    page_size = max(0, int(limit or 0))
    page = list(items or [])[offset:offset + page_size]
    next_offset = offset + len(page)
    return page, str(next_offset) if next_offset < len(items or []) else ""


def tag_catalog_from_weekly_counts(records: list[tuple[str, int, int]],
                                   weekly_counts: dict[str, int]) -> list[tuple[str, int, int]]:
    ranked = [
        (str(tag), max(0, int(weekly_counts.get(str(tag), 0) or 0)), int(position))
        for tag, _all_time_count, position in records
    ]
    ranked.sort(key=lambda row: (-row[1], row[2]))
    return [(tag, count, position) for position, (tag, count, _old_position) in enumerate(ranked)]


def _video_sort_key(video: Video, order: str):
    try:
        date = datetime.datetime.fromisoformat(str(video.date).replace("Z", "+00:00"))
        if date.tzinfo is None:
            date = date.replace(tzinfo=datetime.timezone.utc)
        stamp = date.timestamp()
    except (TypeError, ValueError, OverflowError):
        stamp = 0.0
    if order == "trending":
        return (video.views, stamp)
    if order in {"top_day", "top_week", "top_month", "hottest", "most_liked", "score"}:
        return (video.likes, stamp)
    return (stamp, video.views)


class StufferParser(BaseParser):
    site = "stuffer"
    capabilities = {
        "tags": "server", "and_or": "server", "exclusions": "client",
        "categories": "server", "date": "server", "min_likes": "server",
        "order": "server", "cursor": True, "format": "client",
        "supported_orders": ["new", "top_day", "hottest", "most_liked"],
        "approximate_orders": {
            "top_week": "2 weeks", "top_month": "3 months", "trending": "2 weeks",
        },
        "category_sort_note": "category results use Top Viewed",
    }

    def __init__(self, timeout: float = 10.0, page_limit: int = 200):
        self.timeout = timeout
        self.page_limit = min(1000, max(30, int(page_limit)))

    async def _request_rows(self, client: httpx.AsyncClient, request: dict) -> list[dict]:
        response = await client.get(BASE + request["path"], params=request["params"])
        response.raise_for_status()
        payload = response.json()
        return list(payload.get("images") or payload.get("results") or [])

    async def _hydrate_required_metadata(self, client: httpx.AsyncClient,
                                         videos: list[Video], filters: dict) -> str:
        need_tags = bool(filters.get("excluded_tags") or filters.get("excluded"))
        need_likes = bool(int(filters.get("min_likes", 0) or 0))
        targets = [video for video in videos if (
            (need_tags and video.tag_metadata_available is not True) or
            (need_likes and video.likes_metadata_available is not True)
        )]
        if not targets:
            return ""

        async def fetch_detail(video):
            response = await client.get(video.page_url)
            response.raise_for_status()
            prompt = parse_detail_prompt(response.text, video.page_url.rsplit("/", 1)[-1])
            video_id = video.page_url.rsplit("/", 1)[-1]
            likes = parse_detail_likes(response.text, video_id)
            if need_tags and prompt is None:
                return False
            if need_likes and likes is None:
                return False
            if prompt is not None:
                video.tags = [t.strip().lower() for t in re.split(r"[,\n]", prompt) if t.strip()]
                video.tag_metadata_available = True
            if likes is not None:
                video.likes = likes
                video.likes_metadata_available = True
            return True

        semaphore = asyncio.Semaphore(5)

        async def limited_fetch(video):
            async with semaphore:
                return await fetch_detail(video)

        results = await asyncio.gather(
            *(limited_fetch(video) for video in targets), return_exceptions=True
        )
        if not all(result is True for result in results):
            missing = "tag exclusions" if need_tags else "minimum likes"
            return f"could not verify {missing} for Stuffer video candidates"
        return ""

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        filters = dict(filters or {})
        plan = build_request_plan(tags, filters)
        if plan["skip_reason"]:
            return SearchResult([], skip_reason=plan["skip_reason"])
        if not plan["requests"]:
            return SearchResult([])

        videos_by_id = {}
        excluded_ids = set()
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0"}) as client:
            for request in plan["requests"]:
                for item in await self._request_rows(client, request):
                    if request["kind"] != "tag":
                        matches = item_matches_site_filters(item, filters)
                        if matches is None:
                            return SearchResult([], skip_reason=(
                                "Stuffer feed did not return metadata for an active site filter"
                            ))
                        if not matches:
                            continue
                    item_id = str(item.get("id") or "")
                    if not item_id:
                        continue
                    category = request.get("category")
                    video = parse_item(
                        item, categories=[category] if category else [],
                        matched_tag=(str(request["params"].get("query") or "")
                                     if request["kind"] == "tag" else ""),
                    )
                    if not video.file_url:
                        continue
                    existing = videos_by_id.get(item_id)
                    if existing is None:
                        videos_by_id[item_id] = video
                    else:
                        if video.tags:
                            existing.tags = video.tags
                            existing.tag_metadata_available = video.tag_metadata_available
                        if video.categories:
                            existing.categories = list(dict.fromkeys(existing.categories + video.categories))
                        if video.likes_metadata_available:
                            existing.likes = video.likes
                            existing.likes_metadata_available = True
                        if video.views:
                            existing.views = video.views

            for request in plan["membership_requests"]:
                for item in await self._request_rows(client, request):
                    if item.get("id") is not None:
                        excluded_ids.add(str(item["id"]))

            candidates = [video for key, video in videos_by_id.items()
                          if key not in excluded_ids]

        order = str(filters.get("order", "new") or "new").casefold()
        candidates.sort(key=lambda video: _video_sort_key(video, order), reverse=True)
        limit = max(0, min(30, int(filters.get("limit", 30) or 0)))
        page, next_cursor = page_from_cursor(candidates, cursor, limit)
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0"}) as client:
            note = await self._hydrate_required_metadata(client, page, filters)
            if note:
                return SearchResult([], skip_reason=note)

        excluded_tags = filters.get("excluded_tags") or filters.get("excluded") or []
        blocked = {str(value).casefold().replace("_", " ").strip()
                   for value in excluded_tags if str(value).strip()}
        if blocked:
            page = [video for video in page if not any(
                tag.casefold().replace("_", " ").strip() in blocked for tag in video.tags
            )]

        return SearchResult(videos=page, next_cursor=next_cursor,
                            notes=[plan["category_sort_note"]] if plan["category_sort_note"] else [])

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = await c.get(BASE + "/tag_autocomplete.csv")
            r.raise_for_status()
            out = []
            for pos, parts in enumerate(csv.reader(r.text.splitlines())):
                if not parts or not parts[0].strip():
                    continue
                count = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                out.append((parts[0].strip(), count, pos))
            most_populated = sorted(out, key=lambda row: (-row[1], row[2]))[:30]
            today = datetime.date.today()
            filters = {
                "order": "new",
                "date_from": (today - datetime.timedelta(days=6)).isoformat(),
                "date_to": today.isoformat(),
            }
            weekly_counts = {}
            for tag, _all_time_count, _position in most_populated:
                response = await c.get(
                    SEARCH_URL,
                    params=build_params([tag], filters, 200),
                )
                response.raise_for_status()
                weekly_counts[tag] = len(response.json().get("results") or [])
        if not out:
            return []
        return tag_catalog_from_weekly_counts(out, weekly_counts)

    async def fetch_catalog_categories(self) -> list[tuple[str, int, int]]:
        # The API exposes a 2-week category window, not an exact 7-day counter.
        counts = {}
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as client:
            for position, category in enumerate(("SBBW", "Furry")):
                request = _top_request(TOP_VIEWS_URL, 336, category)
                rows = await self._request_rows(client, request)
                counts[category] = len(rows)
        return [(category, counts[category], position)
                for position, category in enumerate(("SBBW", "Furry"))]
