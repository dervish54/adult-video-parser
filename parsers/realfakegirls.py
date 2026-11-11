import re

import httpx

from parsers.base import BaseParser, SearchResult, Video
from services import rfg_auth

BASE = "https://nsfw.realfakegirls.com"
FEED_URL = BASE + "/api/feed"
CARD_RE = re.compile(r'<(?:video|source)[^>]+src="([^"]+)"')

# The site is images-only: cards ship a signed CDN url as preview plus the
# post page. Cards satisfy the "card link + preview + metadata" mode.
VIEW_ORDER = {"score": "top", "upvotes": "top", "views": "fresh", "date": "fresh", "recent": "fresh"}


def parse_cards(html: str) -> list[Video]:
    # Tag pages gate media behind login; anonymous/gated HTML has no

    seen, out = set(), []
    for m in CARD_RE.findall(html):
        if m not in seen:
            seen.add(m)
            out.append(Video(site="realfakegirls", file_url=m, page_url=m, title="realfakegirls"))
    return out


def parse_post(p: dict, tag: str = "") -> Video:
    slug = str(p.get("slug") or "")
    tags = [str(t).lower() for t in p.get("tags", [])]
    anchor = tag if tag in tags else (tags[0] if tags else "nsfw")
    return Video(
        site="realfakegirls",
        file_url="",
        page_url=f"{BASE}/{anchor}?open={slug}#feed" if slug else BASE,
        preview_url=p.get("mediaUrl", ""),
        title=(p.get("caption") or "realfakegirls").strip() or "realfakegirls",
        tags=tags,
        likes=int(p.get("upvoteCount") or p.get("voteScore") or 0),
        likes_metadata_available=(
            ("upvoteCount" in p and p.get("upvoteCount") is not None)
            or ("voteScore" in p and p.get("voteScore") is not None)
        ),
        date=str(p.get("publishedAt", "")),
    )


class RealfakegirlsParser(BaseParser):
    site = "realfakegirls"
    capabilities = {"tags": True, "and_or": False, "exclusions": "client",
                    "date": False, "min_likes": "client", "order": False, "cursor": True}

    def __init__(self, timeout: float = 10.0, email: str = "", mail_provider: str = "guerrillamail",
                 mail_sid: str = "", mail_password: str = ""):
        self.timeout = timeout
        self.email = email
        self.mail_provider = mail_provider
        self.mail_sid = mail_sid
        self.mail_password = mail_password
        self._cookies: dict = {}

    def _client(self) -> httpx.AsyncClient:
        if not self._cookies:
            self._cookies = rfg_auth.ensure_cookies(
                self.email, self.mail_provider, self.mail_sid, self.mail_password)
        return httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"},
                                 cookies=self._cookies, follow_redirects=True)

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        # one tag per request; multiple tags are intersected client-side
        tag = (tags or ["nsfw"])[0]
        offset = int(cursor) if str(cursor).isdigit() else 0
        # the feed returns a single post per offset; loop to fill a page
        posts, has_more, next_offset = [], True, offset
        async with self._client() as c:
            while len(posts) < 5 and has_more:
                r = await c.get(FEED_URL, params={"feed": "tag", "tag": tag, "offset": str(next_offset)})
                r.raise_for_status()
                data = r.json()
                posts.extend(data.get("posts", []))
                has_more = bool(data.get("hasMore"))
                next_offset = int(data.get("nextOffset") or next_offset + 1)
        videos = [parse_post(p, tag) for p in posts]
        if filters.get("min_likes"):
            videos = [v for v in videos if v.likes >= int(filters["min_likes"])]
        if len(tags) > 1 and filters.get("match_mode") == "and":
            want = {t.lower() for t in tags[1:]}
            videos = [v for v in videos if want <= set(v.tags)]
        elif len(tags) > 1:
            want = {t.lower() for t in tags[1:]}
            extra = [v for v in videos if want & set(v.tags)]
            videos = videos or extra
        next_cursor = str(next_offset) if has_more else ""
        return SearchResult(videos=videos[:5], next_cursor=next_cursor)

    async def fetch_catalog_tags(self) -> list[tuple[str, int, int]]:
        async with self._client() as c:
            r = await c.get(BASE + "/")
            r.raise_for_status()
        # tag directory: <a href="https://nsfw.realfakegirls.com/<tag>">… "N this week"
        card_re = re.compile(
            r'href="https://nsfw\.realfakegirls\.com/([a-z0-9_-]+)"(.*?)</a>', re.S)
        seen, out = set(), []
        for pos, (tag, body) in enumerate(card_re.findall(r.text)):
            if tag in seen:
                continue
            seen.add(tag)
            m = re.search(r'(\d+)<!--\s*-->\s*this week', body)
            count = int(m.group(1)) if m else 0
            out.append((tag, count, pos))
        return out
