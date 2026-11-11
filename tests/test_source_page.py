import asyncio

from parsers.base import SearchResult, Video


class FakeParser:
    capabilities = {"categories": True}

    def __init__(self, result):
        self.result = result
        self.calls = []

    async def search(self, tags, filters, cursor):
        self.calls.append((tags, filters, cursor))
        return self.result


def test_source_page_returns_filtered_candidate_limit_and_cursor():
    from services.source_page import fetch_source_page

    parser = FakeParser(SearchResult([
        Video(site="x", page_url=f"https://x/{index}", tags=["allowed"],
              tag_metadata_available=True)
        for index in range(35)
    ], next_cursor="next-page", notes=["source note"]))
    filters = {"limit": 30, "format": "any", "tags": ["allowed"],
               "categories": [], "excluded_tags": [], "excluded_categories": [],
               "match_mode": "or", "min_likes": 0}

    result = asyncio.run(fetch_source_page(
        parser, ["allowed"], filters, "start", excluded_urls=set(),
        category_supported=True))

    assert len(result.videos) == 30
    assert result.next_cursor == "next-page"
    assert result.notes == ["source note"]
    assert parser.calls[0][2] == "start"


def test_fully_filtered_page_keeps_next_cursor_for_export_pagination():
    from services.source_page import fetch_source_page

    parser = FakeParser(SearchResult([
        Video(site="x", page_url="https://x/loli", tags=["loli"],
              tag_metadata_available=True),
    ], next_cursor="page-2"))

    result = asyncio.run(fetch_source_page(
        parser, [], {"limit": 30, "format": "any"}, "page-1",
        excluded_urls=set(), category_supported=True))

    assert result.videos == []
    assert result.next_cursor == "page-2"


def test_previous_history_excludes_candidate_before_page_limit():
    from services.source_page import fetch_source_page

    videos = [Video(site="x", page_url=f"https://x/{index}") for index in range(12)]
    parser = FakeParser(SearchResult(videos, next_cursor="next"))

    result = asyncio.run(fetch_source_page(
        parser, [], {"limit": 30, "format": "any"}, "",
        excluded_urls={"https://x/0", "https://x/1"}, category_supported=True))

    assert [video.page_url for video in result.videos] == [
        f"https://x/{index}" for index in range(2, 12)
    ]


def test_unknown_orientation_is_kept_when_requested_format_cannot_be_proven():
    from services.source_page import fetch_source_page

    video = Video(site="x", page_url="https://x/unknown")
    parser = FakeParser(SearchResult([video]))

    result = asyncio.run(fetch_source_page(
        parser, [], {"limit": 30, "format": "vertical"}, "",
        excluded_urls=set(), category_supported=True))

    assert result.videos == [video]


def test_active_unverifiable_category_filter_skips_source():
    from services.source_page import fetch_source_page

    parser = FakeParser(SearchResult([Video(site="x", page_url="https://x/1")]))
    parser.capabilities = {"categories": False}

    result = asyncio.run(fetch_source_page(
        parser, [], {"limit": 30, "format": "any", "categories": ["anime"],
                     "tags": [], "excluded_categories": []}, "",
        excluded_urls=set(), category_supported=False))

    assert result.videos == []
    assert "category filter unsupported" in result.skip_reason
    assert parser.calls == []
