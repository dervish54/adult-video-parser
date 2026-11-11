"""Seduced public video feed and session-backed Discover search.

The public feed and landing compilation return direct CDN MP4s. The existing
user session also opens Discover, where hot/new/liked and text search work.
Neither surface has verified continuation pagination. The site category pages
are editorial landing pages, not video category assignments.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from parsers.base import BaseParser, SearchResult, Video

API_FEED = "https://www.seduced.com/api/generations/feed"
API_COMPILATION = "https://www.seduced.com/api/landing/compilation-preview"
API_DISCOVER = "https://www.seduced.com/api/generations/discover"
SITE = "https://www.seduced.com"
COOKIE_PATH = Path("data/seduced_cookies.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# The Discover query shape was captured from the site UI. image=false is
# required to keep the New section video-only.
DISCOVER_TOGGLES = ("nsfw", "video", "normal", "expanded", "upscaled", "realistic")
SECTION_MAP = {"score": "hot", "upvotes": "liked", "recent": "new",
               "favcount": "liked", "curated": "showcase-candidates", "date": "new",
               "new": "new", "top_day": "liked", "top_week": "liked",
               "top_month": "liked", "hottest": "hot",
               "most_liked": "liked", "trending": "hot"}
PERIOD_MAP = {"top_day": "week", "top_week": "week",
              "top_month": "month", "most_liked": "all-time"}


def load_cookies(path: Path = COOKIE_PATH) -> dict:
    if not Path(path).exists():
        return {}
    return {c["name"]: c["value"] for c in json.loads(Path(path).read_text(encoding="utf-8"))}

CATEGORIES = [
    "ai-pornstar", "ai-nudes", "ai-bimbo-generator", "big-boobs-ai",
    "trans-girl-porn-generator", "sissy-porn", "ai-goon-porn",
    "futanari-porn-generator", "ai-blowjob", "ai-bbc-porn",
    "ai-generated-interracial-porn", "ai-bukkake", "ai-facial", "ai-anal",
    "ai-gay-porn", "femboy-ai", "ai-porn-video-generator", "ai-hentai",
    "ai-anime-porn", "ai-3d-porn", "chav-porn", "ai-asian-porn", "ai-milf",
    "ai-granny-porn-generator", "indian-ai-porn", "latina-ai-porn",
    "ai-ahegao", "hardcore-porn", "ai-feet", "ai-lesbian",
    "bbw-ai-porn", "ai-brunette", "ai-blonde-generator", "ebony-ai-porn",
    "femdom-ai", "lewd-ai-art-generator", "ai-pawg", "ai-bdsm",
    "ai-cosplay-porn", "ai-pussy", "ai-mature-porn", "ai-japanese-porn",
    "ai-bondage-porn", "ai-cumshot", "nsfw-ai-generator", "succubus-ai-porn",
    "tiktok-porn", "ai-girlfriend",
]

# Words actually looked for in prompt/model text. "ai-porn-video-generator"
# and "ai-girl-generator" describe the product, not the content, and are
# dropped; the rest are what a person means when they search these terms.
MATCH_WORDS = [
    ("ai-pornstar", "pornstar"), ("ai-nudes", "nude"), ("ai-lesbian", "lesbian"),
    ("ai-facial", "facial"), ("ai-bukkake", "bukkake"), ("ai-blowjob", "blowjob"),
    ("ai-bbc-porn", "bbc"), ("ai-anal", "anal"), ("ai-bdsm", "bdsm"),
    ("ai-bondage-porn", "bondage"), ("ai-bdsm", "bondage"),
    ("ai-cosplay-porn", "cosplay"), ("ai-goon-porn", "goon"),
    ("ai-pawg", "pawg"), ("ai-pussy", "pussy"), ("ai-ahegao", "ahegao"),
    ("ai-feet", "feet"), ("ai-facial", "footjob"), ("ai-asian-porn", "asian"),
    ("latina-ai-porn", "latina"), ("ebony-ai-porn", "ebony"),
    ("ai-milf", "milf"), ("ai-mature-porn", "mature"),
    ("ai-granny-porn-generator", "granny"), ("ai-granny-porn-generator", "old woman"),
    ("bbw-ai-porn", "bbw"), ("ai-brunette", "brunette"),
    ("ai-blonde-generator", "blonde"), ("ai-japanese-porn", "japanese"),
    ("ai-3d-porn", "3d"), ("ai-anime-porn", "anime"), ("ai-hentai", "hentai"),
    ("ai-gay-porn", "gay"), ("ai-gay-porn", "male"), ("femboy-ai", "femboy"),
    ("ai-milf", "mature woman"), ("sissy-porn", "sissy"),
    ("futanari-porn-generator", "futanari"),
    ("trans-girl-porn-generator", "trans"), ("femdom-ai", "femdom"),
    ("ai-generated-interracial-porn", "interracial"),
    ("ai-generated-interracial-porn", "black man"),
    ("ai-generated-interracial-porn", "white woman"),
    ("ai-cumshot", "cumshot"), ("ai-cumshot", "cum"), ("hardcore-porn", "hardcore"),
    ("chav-porn", "chav"), ("indian-ai-porn", "indian"),
    ("ai-bimbo-generator", "bimbo"), ("ai-girlfriend", "girlfriend"),
    ("succubus-ai-porn", "succubus"), ("tiktok-porn", "tiktok"),
    ("nsfw-ai-generator", "nsfw"), ("ai-bimbo-generator", "big boobs"),
    ("big-boobs-ai", "big boobs"), ("big-boobs-ai", "big breasts"),
]


def object_id_date(gid: str) -> str:
    """Date from a Mongo ObjectId's leading 4 bytes; "" when not one."""
    if not re.fullmatch(r"[0-9a-f]{24}", gid or ""):
        return ""
    return datetime.fromtimestamp(int(gid[:8], 16), tz=timezone.utc).strftime("%Y-%m-%d")


def derive_tags(text: str) -> list[str]:
    """Category slugs whose vocabulary appears in `text`."""
    out = []
    for slug, word in MATCH_WORDS:
        if _contains_phrase(text, word) and slug not in out:
            out.append(slug)
    return out


def _contains_phrase(text: str, phrase: str) -> bool:
    hay = re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()
    needle = re.sub(r"[^a-z0-9]+", " ", (phrase or "").casefold()).strip()
    return bool(needle and f" {needle} " in f" {hay} ")


def _query_term(label: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "", (label or "").casefold())
    for slug, word in MATCH_WORDS:
        if normalized == re.sub(r"[^a-z0-9]+", "", slug.casefold()):
            return word
    return re.sub(r"[_-]+", " ", str(label or "")).strip()


def _search_aliases(text: str) -> list[str]:
    aliases: list[str] = []
    for _, word in MATCH_WORDS:
        if _contains_phrase(text, word):
            for alias in (word, *word.split()):
                if alias not in aliases:
                    aliases.append(alias)
    return aliases


def parse_generation(item: dict) -> Video:
    """One row of /api/generations/feed."""
    if not isinstance(item, dict):
        return Video(site="seduced")
    gid = item.get("_id") or ""
    media = item.get("media_url") or ""
    prompt = (item.get("prompt_original") or "").strip()
    model = (item.get("model") or "").strip()
    text = " ".join([prompt, model])
    return Video(
        site="seduced",
        file_url=media if media.lower().split("?")[0].endswith(".mp4") else "",
        page_url=f"{SITE}/gen/{gid}" if gid else SITE,
        preview_url="",
        title=(prompt[:80] or model or "seduced video"),
        tags=list(dict.fromkeys(derive_tags(text) + _search_aliases(text))),
        tag_metadata_available=False,
        likes=int(item.get("likesCount") or 0),
        likes_metadata_available=(
            "likesCount" in item and item.get("likesCount") is not None
        ),
        date=object_id_date(gid),
    )


def parse_compilation(item: dict) -> Video:
    """One row of /api/landing/compilation-preview."""
    if not isinstance(item, dict):
        return Video(site="seduced")
    cid = item.get("id") or ""
    url = item.get("url") or ""
    href = item.get("href") or (f"/gen/{cid}" if cid else "")
    return Video(
        site="seduced",
        file_url=url if url.lower().split("?")[0].endswith(".mp4") else "",
        page_url=f"{SITE}{href}" if href.startswith("/") else (href or SITE),
        preview_url=item.get("poster") or "",
        title="Seduced compilation",
        tags=[],
        tag_metadata_available=False,
        likes=0,
        likes_metadata_available=False,
        date=object_id_date(cid),
    )


def _after_cursor(videos: list[Video], cursor: str) -> list[Video]:
    """Keep only ids older than the cursor id; the feed is newest-first."""
    if not cursor:
        return videos
    kept = []
    for v in videos:
        gid = v.page_url.rsplit("/", 1)[-1]
        if gid and gid < cursor:
            kept.append(v)
    return kept


def _norm(text: str) -> str:
    """Collapse separators so `ai-anal`, `ai anal` and `AI_Anal` compare equal."""
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _matches(video: Video, wanted: list[str], mode: str) -> bool:
    hay = [_norm(t) for t in video.tags]
    if not wanted:
        return True
    hit = lambda w: any(w == t or w in t for t in hay)
    if mode == "and":
        return all(hit(_norm(w)) for w in wanted)
    return any(hit(_norm(w)) for w in wanted)


class SeducedParser(BaseParser):
    site = "seduced"
    capabilities = {"tags": "server", "and_or": "client", "exclusions": False,
                    "date": "client", "min_likes": False, "categories": False,
                    "order": True, "cursor": False,
                    "supported_orders": ["new", "top_week", "top_month", "hottest", "most_liked"],
                    "approximate_orders": {"top_day": "Top Week (one-week window)"}}

    def __init__(self, timeout: float = 10.0, cookies: dict = None):
        self.timeout = timeout
        self._cookies = cookies if cookies is not None else load_cookies()

    @property
    def authenticated(self) -> bool:
        return bool(self._cookies.get("__Secure-next-auth.session-token"))

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout, headers={
            "User-Agent": UA,
            "Accept": "application/json",
            "Origin": SITE,
            "Referer": f"{SITE}/discover",
        }, cookies=self._cookies, follow_redirects=True)

    def _discover_params(self, filters: dict, cursor: str) -> dict:
        """Query shape captured from the live site, not guessed."""
        params = {
            "query": "",
            "section": SECTION_MAP.get(filters.get("order", "score"), "hot"),
            "pageParam": cursor or "0",
            "pagination": "cursor",
            "categories": "",
            "extensionsSelected": "",
            "modality": "standard",
            # image=false is what actually restricts the feed to video: with it
            # true, `section=new` returns TXT2IMG rows (.webp) and nothing else.
            "image": "false",
            "video": "true",
            "normal": "true",
            "expanded": "true",
            "nsfw": "true",
            "upscaled": "true",
            "realistic": "true",
            "anime": "true",
        }
        period = PERIOD_MAP.get(filters.get("order"))
        if period:
            params["period"] = period
        # query= is the site's own search; send only what the user asked for.
        wanted = [_query_term(str(t).strip()) for t in (filters.get("tags") or [])
                  if str(t).strip()]
        if wanted:
            params["query"] = ", ".join(wanted) if filters.get("match_mode") == "or" else " ".join(wanted)
        return params

    async def _discover(self, client: httpx.AsyncClient, filters: dict, cursor: str) -> list[Video]:
        r = await client.get(API_DISCOVER, params=self._discover_params(filters, cursor))
        r.raise_for_status()
        out = []
        wanted = list(filters.get("tags") or [])
        single_label = str(wanted[0]) if len(wanted) == 1 else ""
        single_term = _query_term(single_label) if single_label else ""
        for item in r.json() or []:
            if single_term and not _contains_phrase(
                " ".join((str(item.get("prompt_original") or ""),
                          str(item.get("model") or ""))), single_term
            ):
                continue
            v = parse_generation(item)
            if v.file_url:
                if single_label and single_label not in v.tags:
                    v.tags.append(single_label)
                out.append(v)
        return out

    async def _public_feed(self, client: httpx.AsyncClient) -> list[Video]:
        videos: list[Video] = []
        r = await client.get(API_FEED)
        r.raise_for_status()
        for item in r.json() or []:
            videos.append(parse_generation(item))
        try:
            r = await client.get(API_COMPILATION)
            if r.status_code == 200:
                for item in r.json() or []:
                    videos.append(parse_compilation(item))
        except httpx.HTTPError:
            pass
        return [v for v in videos if v.file_url]

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        filters = dict(filters or {})
        filters["tags"] = [t for t in (tags or []) if not str(t).startswith("-")]
        limit = max(0, min(30, int(filters.get("limit", 30))))
        if not limit:
            return SearchResult(videos=[], next_cursor="")
        async with self._client() as client:
            if self.authenticated:
                wanted = list(dict.fromkeys(filters["tags"]))
                if not wanted:
                    videos = await self._discover(client, filters, str(cursor or ""))
                else:
                    batches = []
                    for tag in wanted:
                        term_filters = {**filters, "tags": [tag]}
                        batch = await self._discover(client, term_filters, str(cursor or ""))
                        batches.append(batch)
                        if filters.get("match_mode", "or") != "and" and len({
                            v.file_url for page in batches for v in page
                        }) >= limit:
                            break
                    if filters.get("match_mode", "or") == "and":
                        common = ({v.file_url for v in batches[0]} if batches else set())
                        for batch in batches[1:]:
                            common &= {v.file_url for v in batch}
                        videos = [v for v in batches[0] if v.file_url in common] if batches else []
                    else:
                        videos = [v for batch in batches for v in batch]
            else:
                videos = await self._public_feed(client)
                videos = _after_cursor(videos, str(cursor or ""))

        seen, unique = set(), []
        for v in videos:
            key = v.file_url or v.page_url
            if key not in seen:
                seen.add(key)
                unique.append(v)
        videos = unique

        excluded = {_norm(t) for t in (filters.get("excluded") or [])}
        if excluded:
            videos = [v for v in videos
                      if not any(e in _norm(t) for t in v.tags for e in excluded)]
        if not self.authenticated:
            wanted = filters["tags"]
            if wanted:
                videos = [v for v in videos
                          if _matches(v, wanted, filters.get("match_mode", "or"))]

        min_likes = filters.get("min_likes")
        if min_likes:
            videos = [v for v in videos if v.likes >= int(min_likes)]
        date_from = filters.get("date_from")
        if date_from:
            videos = [v for v in videos if v.date and v.date >= date_from]

        page = videos[:limit]
        # discover does NOT paginate: pageParam=0,1,2 return the identical ten
        # rows and 3+ return none, so there is no honest next page to hand out.
        # `More` stays disabled for this source rather than repeating page 1.
        return SearchResult(videos=page, next_cursor="")

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        # The 48 public landing topics are not assigned to individual videos,
        # and the available feed cannot provide a complete weekly count.
        return []
