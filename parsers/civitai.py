"""civitai.com — public REST API at /api/v1/images (developer.civitai.com).

The site's own feed (`/api/trpc/image.getInfinite`) is unusable for an adult
source: whatever you send for `nsfw`, it only ever hands back `nsfwLevel` 1-2
(None/Suggestive). The documented REST endpoint reaches the full range — ask
for `browsingLevel=-1` and real `X`-rated videos come back — and it needs no
account at all. Anonymous requests were measured returning byte-identical id
sets to a Bearer-token request, so a token is optional (set CIVITAI_API_TOKEN
if you ever want one).

Tag *names* still have to come from the internal endpoint (`tag.getAll`),
because `/api/v1/tags` only lists model tags, not image tags. That call works
anonymously as long as a real browser User-Agent is sent.

Multi-tag filtering on `/api/v1/images` is not trustworthy — `tags=2086,5183`
returned a set that was neither the AND nor the OR of the single-tag queries
and changed with paging. So one request is issued per tag and the AND/OR is
resolved on the client by intersecting/merging image ids.
"""
import asyncio
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from parsers.base import BaseParser, SearchResult, Video

API_URL = "https://civitai.com/api/v1/images"
TAG_URL = "https://civitai.com/api/trpc/tag.getAll"
OG_URL = "https://civitai.com/api/og?type=image&id={post_id}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PAGE_LIMIT = 50
# The bot requests up to 30 candidates and renders up to 10 after filtering.
PAGE_SIZE = 30
# One request per tag; the fan-out has to stay inside the bot's per-source
# timeout, and past a handful of tags the AND intersection is empty anyway.
MAX_TAG_QUERIES = 6
# The feed is intermittently overloaded (HTTP 503) — retry before giving up.
API_ATTEMPTS = 3

# Server-side date buckets; the bot's Today/7d/30d presets map onto these.
PERIOD_MAP = {
    "today": "Day",
    "1d": "Day",
    "7d": "Week",
    "30d": "Month",
    "90d": "Month",
    "year": "Year",
    "any": "AllTime",
}
# The bot's order values are aibooru-flavoured; map the ones that exist here.
ORDER_MAP = {
    "new": "Newest",
    "score": "Most Reactions",
    "upvotes": "Most Reactions",
    "favcount": "Most Collected",
    "curated": "Most Reactions",
    "recent": "Newest",
    "date": "Newest",
    "random": "Random",
}
ORDER_PERIOD_MAP = {
    "top_day": "Day",
    "top_week": "Week",
    "top_month": "Month",
}
# Smallest server bucket that still covers a given number of days.
PERIOD_BY_DAYS = ((1, "Day"), (7, "Week"), (31, "Month"), (366, "Year"))
DATE_PRESET_DAYS = {"today": 0, "1d": 0, "7d": 6, "30d": 29, "90d": 89}


def date_window_days(filters: dict, today: date | None = None) -> int | None:
    """How far back results may reach. None means "no cutoff"."""
    filters = filters or {}
    if filters.get("date_from"):
        try:
            days = (today or date.today()) - datetime.strptime(
                str(filters["date_from"]), "%Y-%m-%d").date()
        except ValueError:
            days = None
        if days is not None:
            return max(days.days, 0)
    return DATE_PRESET_DAYS.get(filters.get("date_preset", ""))


def period_for(days: int | None) -> str:
    if days is None:
        return "AllTime"
    for cap, period in PERIOD_BY_DAYS:
        if days <= cap:
            return period
    return "AllTime"


def parse_item(raw: dict, tags: list | None = None) -> Video:
    """One `/api/v1/images` entry → Video. `tags` are the names we searched."""
    post_id = raw.get("id")
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    prompt = str(meta.get("prompt") or "")
    likes = stats.get("likeCount")
    return Video(
        site="civitai",
        file_url=str(raw.get("url") or ""),
        page_url=f"https://civitai.com/images/{post_id}" if post_id else "",
        preview_url=OG_URL.format(post_id=post_id) if post_id else "",
        title=prompt[:80] or f"civitai #{post_id}",
        tags=list(tags or []),
        likes=likes if isinstance(likes, int) else 0,
        likes_metadata_available=("likeCount" in stats and isinstance(likes, int)),
        date=str(raw.get("createdAt") or ""),
    )


def is_usable(raw: dict) -> bool:
    """Blocked items are served with a working URL but must not be shown."""
    return (isinstance(raw, dict)
            and raw.get("nsfwLevel") != "Blocked"
            and bool(raw.get("url"))
            and raw.get("type") == "video")


def within_window(raw: dict, days: int | None, today: date | None = None) -> bool:
    """The server buckets are coarse; `period` alone can hand back older rows."""
    if days is None:
        return True
    stamp = str(raw.get("createdAt") or "")
    try:
        created = datetime.fromisoformat(stamp.replace("Z", "+00:00")).date()
    except ValueError:
        return False
    return created >= (today or date.today()) - timedelta(days=days)


def encode_cursor(state: dict) -> str:
    """Per-tag paging state in one opaque string.

    The server cursor only advances a whole page, but a tag whose window holds
    fewer than `limit` videos never gets a `nextCursor` at all — its tail would
    be unreachable. So each tag also carries how many already-shown items of
    its current page to skip.
    """
    return json.dumps(state, separators=(",", ":"), sort_keys=True)


def decode_cursor(cursor: str) -> dict:
    """-> {tag key: {"c": server cursor, "s": items of that page to skip}}"""
    if not cursor:
        return {}
    try:
        data = json.loads(cursor)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        if isinstance(value, str):          # cursors written by older builds
            value = {"c": value, "s": 0}
        if isinstance(value, dict):
            skip = value.get("s")
            out[str(key)] = {"c": str(value.get("c") or ""),
                             "s": skip if isinstance(skip, int) and skip > 0 else 0}
    return out


def merge_pages(pages: list[list[tuple]], and_mode: bool) -> list[tuple]:
    """pages[i] is the result list for the i-th tag; "" tag = unfiltered feed.

    Returns (raw, tags) pairs. OR keeps first-seen order and unions the tags a
    video was found under; AND keeps only videos every query returned.
    """
    if not pages:
        return []
    if and_mode and len(pages) > 1:
        common = None
        for page in pages:
            ids = {raw.get("id") for raw, _ in page}
            common = ids if common is None else (common & ids)
        keep = common or set()
        merged = []
        for raw, names in pages[0]:
            if raw.get("id") in keep:
                merged.append((raw, list(names)))
        return merged
    merged, seen = [], {}
    for page in pages:
        for raw, names in page:
            key = raw.get("id")
            if key in seen:
                for name in names:
                    if name not in seen[key][1]:
                        seen[key][1].append(name)
                continue
            seen[key] = [raw, list(names)]
            merged.append((raw, seen[key][1]))
    return merged


class CivitaiParser(BaseParser):
    site = "civitai"
    capabilities = {"tags": True, "and_or": "client", "exclusions": "client",
                    "date": True, "min_likes": True, "order": True,
                    "supported_orders": ["new", "top_day", "top_week", "top_month"],
                    "cursor": True}

    def __init__(self, timeout: float = 10.0, token: str | None = None):
        self.timeout = timeout
        self._token = token if token is not None else os.environ.get("CIVITAI_API_TOKEN", "")
        self._tag_cache: dict[str, int] | None = None

    def _client(self) -> httpx.AsyncClient:
        headers = {"User-Agent": UA, "Referer": "https://civitai.com/",
                   "Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return httpx.AsyncClient(timeout=self.timeout, headers=headers, follow_redirects=True)

    async def _get_json(self, client: httpx.AsyncClient, url: str, **kwargs) -> dict:
        last = None
        for attempt in range(API_ATTEMPTS):
            r = await client.get(url, **kwargs)
            if r.status_code == 200:
                return r.json()
            if r.status_code not in (429, 500, 502, 503, 504):
                r.raise_for_status()
            last = r
            await asyncio.sleep(0.4 * (attempt + 1))
        last.raise_for_status()

    async def _tag_ids(self, client: httpx.AsyncClient, tags: list[str]) -> dict[int, str]:
        """Resolve tag names to numeric ids; `/api/v1/images` only takes ids."""
        if self._tag_cache is None:
            self._tag_cache = {}
        found: dict[int, str] = {}
        for name in tags:
            name = str(name).strip()
            if not name:
                continue
            if name in self._tag_cache:
                found[self._tag_cache[name]] = name
                continue
            body = await self._post_tags(client, name)
            hit = next((i for i in body if i.get("name", "").lower() == name.lower()), None)
            if hit:
                self._tag_cache[name] = hit["id"]
                found[hit["id"]] = hit["name"]
        return found

    async def _post_tags(self, client: httpx.AsyncClient, query: str, limit: int = 20) -> list:
        r = await client.post(TAG_URL, json={"json": {"query": query, "limit": limit,
                                                      "types": [], "nsfw": True}})
        if r.status_code != 200:
            return []
        data = r.json().get("result", {}).get("data")
        body = data.get("json", data) if isinstance(data, dict) else data
        items = body.get("items", body) if isinstance(body, dict) else body
        return [i for i in items if isinstance(i, dict)]

    async def _page(self, client: httpx.AsyncClient, tag_id: str, names: list[str],
                    period: str, sort: str, state: dict) -> tuple[list[tuple], dict]:
        """One API call. Returns the page's usable rows and the paging state
        that should follow them."""
        params = {"limit": PAGE_LIMIT, "sort": sort, "period": period, "type": "video",
                  "browsingLevel": -1, "withMeta": "true"}
        if tag_id:
            params["tags"] = tag_id
        if state.get("c"):
            params["cursor"] = state["c"]
        body = await self._get_json(client, API_URL, params=params)
        items = [i for i in body.get("items", []) if is_usable(i)]
        items = items[state.get("s", 0):]
        server_next = (body.get("metadata") or {}).get("nextCursor") or ""
        return [(raw, names) for raw in items], {"c": server_next, "s": 0, "left": len(items)}

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        filters = filters or {}
        candidate_limit = max(0, min(PAGE_SIZE, int(filters.get("limit", PAGE_SIZE))))
        excluded = {str(t).lower().replace("_", " ") for t in filters.get("excluded", [])}
        wanted = [str(t).strip() for t in (tags or [])
                  if not str(t).startswith("-")
                  and str(t).strip().lower().replace("_", " ") not in excluded]
        days = date_window_days(filters)
        order = str(filters.get("order", "new"))
        sort = ORDER_MAP.get(order, "Most Reactions")
        period = ORDER_PERIOD_MAP.get(order, period_for(days))
        min_likes = int(filters.get("min_likes") or 0)
        saved = decode_cursor(cursor)

        async with self._client() as client:
            id_map = await self._tag_ids(client, wanted[:MAX_TAG_QUERIES])
            keys = [str(i) for i in id_map] if id_map else [""]
            pages = await asyncio.gather(*(
                self._page(client, key, [id_map[int(key)]] if key else [], period,
                           sort, saved.get(key, {"c": "", "s": 0}))
                for key in keys))

        merged = merge_pages([items for items, _ in pages],
                             (filters.get("match_mode") == "and"))
        key_of = {name: str(tag_id) for tag_id, name in id_map.items()}
        videos, spent = [], {}
        for raw, names in merged:
            if len(videos) >= candidate_limit:
                break
            if not within_window(raw, days):
                continue
            video = parse_item(raw, names)
            if min_likes and video.likes < min_likes:
                continue
            videos.append(video)
            for name in names or [None]:
                key = key_of.get(name, "")
                spent[key] = spent.get(key, 0) + 1

        # Advance each tag by what the user has already been shown: onto the
        # next server page when its current one runs out, otherwise by a skip.
        state = {}
        for key, (_, nxt) in zip(keys, pages):
            used = spent.get(key, 0)
            if used >= nxt["left"] and nxt["c"]:
                state[key] = {"c": nxt["c"], "s": 0}
            elif used:
                state[key] = {"c": saved.get(key, {}).get("c", ""),
                              "s": saved.get(key, {}).get("s", 0) + used}
        return SearchResult(videos=videos[:candidate_limit], next_cursor=encode_cursor(state) if state else "")

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        """Prefix search is the only enumeration the site exposes (no paging).

        Seeds are pulled from a single-term query per popular stem so the daily
        catalog still ranks real tags rather than an arbitrary 200-slice.
        """
        seeds = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m",
                 "n", "o", "p", "q", "r", "s", "t", "u", "v", "w", "x", "y", "z",
                 "1", "2", "3"]
        found: dict[str, int] = {}
        async with self._client() as client:
            for seed in seeds:
                for item in await self._post_tags(client, seed, limit=200):
                    name = item.get("name")
                    if isinstance(name, str) and name.strip():
                        found.setdefault(name.strip(), len(found))
        return [(name, 0, pos) for name, pos in sorted(found.items(), key=lambda kv: kv[1])]
