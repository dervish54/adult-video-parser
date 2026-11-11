from parsers.base import Video

VIDEO_EXTS = (".mp4", ".webm")


def is_valid(v: Video) -> bool:
    if v.file_url and v.file_url.lower().split("?")[0].endswith(VIDEO_EXTS):
        return True
    return bool(v.page_url and v.preview_url)


def dedupe(videos: list[Video]) -> list[Video]:
    seen, out = set(), []
    for v in videos:
        key = (v.file_url or v.page_url).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(v)
    return out


def filter_excluded(videos: list[Video], excluded: list) -> list[Video]:
    blocked = {str(t).lower() for t in excluded}
    if not blocked:
        return videos
    return [v for v in videos if not (set(t.lower() for t in v.tags) & blocked)]


async def check_links(videos: list[Video], timeout: float = 8.0) -> list[Video]:
    """HTTP-validate the shown links: HEAD 200 + video content-type for files."""
    import httpx

    async def ok(v: Video) -> bool:
        url = v.file_url or v.page_url
        if not url:
            return False
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                         headers={"User-Agent": "Mozilla/5.0"}) as c:
                r = await c.head(url)
                if r.status_code >= 400:
                    r = await c.get(url, headers={"Range": "bytes=0-0"})
                if r.status_code >= 400:
                    return False
                if v.file_url:
                    ct = r.headers.get("content-type", "")
                    return "video" in ct or "octet-stream" in ct
                return True
        except httpx.HTTPError:
            return False

    import asyncio
    results = await asyncio.gather(*(ok(v) for v in videos))
    return [v for v, good in zip(videos, results) if good]
