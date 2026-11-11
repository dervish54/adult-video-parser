import re

import httpx

from parsers.base import BaseParser, SearchResult, Video

BASE = "https://generatedgallery.com/"
CARD_RE = re.compile(r'href="(/image/[^"]+)"')


def parse_cards(html: str) -> list[Video]:
    seen, out = set(), []
    for m in CARD_RE.findall(html):
        if m not in seen:
            seen.add(m)
            out.append(Video(site="generatedgallery", page_url=BASE.rstrip("/") + m, title="generatedgallery"))
    return out


class GeneratedgalleryParser(BaseParser):
    site = "generatedgallery"
    capabilities = {"tags": False, "and_or": False, "exclusions": "client", "date": False, "min_likes": False, "order": False, "cursor": False}

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        params = {"view": filters.get("view", "trending"), "media": "video"}
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = await c.get(BASE, params=params)
            r.raise_for_status()
            return SearchResult(videos=parse_cards(r.text)[:5])
