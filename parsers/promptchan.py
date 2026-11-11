import re

import httpx

from parsers.base import BaseParser, SearchResult, Video

BASE = "https://promptchan.com"
CARD_RE = re.compile(r'href="((?:/image|/create|/gallery)/[^"]+)"')
STUB_REASON = (
    "NSFW video feed requires sign-up and Safe Mode changes; public API only documents generation."
)


def parse_cards(html: str) -> list[Video]:
    # /explore is a JS SPA shell; cards appear only in rendered DOM
    # (Playwright) or intercepted explore XHR payloads.
    seen, out = set(), []
    for m in CARD_RE.findall(html):
        if m not in seen:
            seen.add(m)
            out.append(Video(site="promptchan", page_url=BASE + m, title="promptchan"))
    return out


class PromptchanParser(BaseParser):
    # Explicit disabled stub: keep this parser out of PARSERS until public NSFW
    # video records and safe access to their frames are verified.
    site = "promptchan"
    stub_reason = STUB_REASON
    capabilities = {"tags": False, "and_or": False, "exclusions": False, "date": False, "min_likes": False, "order": False, "cursor": False}

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    async def search(self, tags, filters, cursor: str = "") -> SearchResult:
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = await c.get(BASE + "/explore")
            r.raise_for_status()
            return SearchResult(videos=parse_cards(r.text)[:5])
