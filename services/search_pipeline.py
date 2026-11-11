from services.search_preferences import matches_values
from services.video_format import matches_format
from dataclasses import asdict

from parsers.base import Video


HARD_BLOCKED_TAGS = frozenset({"loli"})


def has_hard_blocked_tag(video) -> bool:
    tags = video.get("tags", []) if isinstance(video, dict) else getattr(video, "tags", [])
    for tag in tags or []:
        value = str(tag).strip().casefold()
        if value in HARD_BLOCKED_TAGS:
            return True
        label, separator, facet_value = value.partition(":")
        if (separator and label.strip() == "tags"
                and facet_value.strip() in HARD_BLOCKED_TAGS):
            return True
    return False


def select_search_sources(parsers: dict, requested_sources: list[str],
                          filters: dict, more: bool = False,
                          cursors: dict | None = None,
                          pending: dict | None = None) -> tuple[list[str], list[str]]:
    selected, skipped = [], []
    for site in requested_sources:
        parser = parsers.get(site)
        if parser is None:
            continue
        capabilities = getattr(parser, "capabilities", {}) or {}
        if more and pending is not None and (pending.get(site) or {}).get("videos"):
            selected.append(site)
            continue
        if more and cursors is not None and not cursors.get(site):
            continue
        if more and capabilities.get("cursor") is False:
            skipped.append(f"{site}: cursor pagination unsupported")
            continue
        selected.append(site)
    return selected, skipped


def advance_cursor(cursors: dict, site: str, next_cursor: str) -> dict:
    updated = dict(cursors or {})
    if next_cursor:
        updated[site] = next_cursor
    else:
        updated.pop(site, None)
    return updated


def split_pending_page(videos: list, next_cursor: str, page_size: int = 10) -> tuple[list, dict]:
    page = list(videos[:page_size])
    pending = {
        "videos": [asdict(video) for video in videos[page_size:]],
        "next_cursor": next_cursor or "",
    }
    return page, pending


def drain_pending_page(pending: dict, page_size: int = 10,
                      excluded_urls: set[str] | None = None) -> tuple[list, dict]:
    excluded_urls = excluded_urls or set()
    rows = [row for row in (pending.get("videos") or [])
            if not has_hard_blocked_tag(row)
            and result_url_key(row) not in excluded_urls]
    page = [Video(**row) for row in rows[:page_size]]
    return page, {
        "videos": rows[page_size:],
        "next_cursor": str(pending.get("next_cursor") or ""),
    }


def result_url_key(video) -> str:
    """Return the stable URL used to identify one creative in user history."""
    if isinstance(video, dict):
        return str(video.get("page_url") or video.get("file_url") or
                   video.get("preview_url") or "")
    return str(getattr(video, "page_url", "") or
               getattr(video, "file_url", "") or
               getattr(video, "preview_url", "") or "")


def filter_candidates(videos: list, filters: dict, orientation_by_url: dict | None = None,
                      max_results: int = 10,
                      excluded_urls: set[str] | None = None) -> tuple[list, str]:
    excluded_urls = excluded_urls or set()
    candidates = list(videos or [])[:max(0, int(filters.get("limit", 30)))]
    candidates = [video for video in candidates
                  if not has_hard_blocked_tag(video)
                  and result_url_key(video) not in excluded_urls]
    has_value_filter = bool(
        filters.get("tags") or filters.get("categories") or
        filters.get("excluded_tags") or filters.get("excluded_categories")
    )
    if filters.get("excluded_tags") and candidates and any(
        getattr(video, "tag_metadata_available", None) is not True
        for video in candidates
    ):
        return [], "tag metadata unavailable; source skipped"
    if has_value_filter and candidates and not any(
        getattr(video, "tags", None) or getattr(video, "categories", None)
        for video in candidates
    ) and not all(getattr(video, "tag_metadata_available", None) is True
                  for video in candidates):
        return [], "tag/category metadata unavailable; source skipped"

    orientations = orientation_by_url or {}
    result, seen = [], set()
    min_likes = max(0, int(filters.get("min_likes", 0) or 0))
    for video in candidates:
        if has_value_filter and not matches_values(
            getattr(video, "tags", []), getattr(video, "categories", []), filters
        ):
            continue
        if min_likes and int(getattr(video, "likes", 0) or 0) < min_likes:
            continue
        media_url = getattr(video, "file_url", "")
        page_url = getattr(video, "page_url", "")
        identity = media_url or page_url or getattr(video, "preview_url", "")
        if not identity:
            identity = f"{getattr(video, 'site', '')}:{getattr(video, 'title', '')}"
        if identity in seen:
            continue
        preview = orientations.get(media_url) or orientations.get(page_url)
        if not matches_format(video, filters.get("format", "any"), preview):
            continue
        seen.add(identity)
        result.append(video)
        if len(result) >= max_results:
            break
    return result, ""


def group_by_source(pages: dict[str, list], source_order: list[str]) -> list:
    ordered, seen = [], set()
    for site in source_order:
        for video in pages.get(site, []):
            identity = (getattr(video, "file_url", "") or
                        getattr(video, "page_url", "") or
                        getattr(video, "preview_url", ""))
            if not identity:
                identity = f"{getattr(video, 'site', site)}:{getattr(video, 'title', '')}"
            if identity in seen:
                continue
            seen.add(identity)
            ordered.append(video)
    return ordered


def dedupe_new_results(videos: list, seen_urls: list[str], max_seen: int = 1000) -> tuple[list, list[str]]:
    seen = set(seen_urls or [])
    updated = list(seen_urls or [])
    fresh = []
    for video in videos:
        identity = (getattr(video, "file_url", "") or
                    getattr(video, "page_url", "") or
                    getattr(video, "preview_url", ""))
        if not identity:
            identity = f"{getattr(video, 'site', '')}:{getattr(video, 'title', '')}"
        if identity in seen:
            continue
        seen.add(identity)
        updated.append(identity)
        fresh.append(video)
    return fresh, updated[-max_seen:]
