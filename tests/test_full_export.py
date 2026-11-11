import asyncio

from parsers.base import Video
from parsers.base import SearchResult


class PagingParser:
    capabilities = {"categories": True}

    def __init__(self, pages):
        self.pages = pages
        self.cursors = []
        self.request_filters = []

    async def search(self, tags, filters, cursor):
        self.cursors.append(cursor)
        self.request_filters.append(dict(filters))
        response = self.pages(cursor)
        if isinstance(response, Exception):
            raise response
        return response


def _filters(sources):
    return {"sources": sources, "order": "new", "tags": [], "categories": [],
            "excluded_tags": [], "excluded_categories": [], "format": "any",
            "min_likes": 0, "limit": 9}


def _collect(parsers, filters, **kwargs):
    from services.full_export import collect_full_export

    async def no_sleep(_seconds):
        return None

    kwargs.setdefault("sleep", no_sleep)
    return asyncio.run(collect_full_export(
        parsers, filters, excluded_urls=set(),
        category_support={site: True for site in parsers}, **kwargs))


def test_known_zero_likes_keep_priority_over_views():
    from services.full_export import source_metric

    video = Video(site="x", likes=0, likes_metadata_available=True,
                  views=100, views_metadata_available=True)

    assert source_metric([video]) == "likes"


def test_unknown_likes_fall_back_to_available_views():
    from services.full_export import source_metric

    video = Video(site="x", likes=0, likes_metadata_available=False,
                  views=100, views_metadata_available=True)

    assert source_metric([video]) == "views"


def test_downloads_are_last_metric_fallback():
    from services.full_export import source_metric

    video = Video(site="x", likes_metadata_available=False,
                  views_metadata_available=False, downloads=13,
                  downloads_metadata_available=True)

    assert source_metric([video]) == "downloads"


def test_ranked_metrics_put_unknown_values_last_and_preserve_ties():
    from services.full_export import sort_by_source_metric

    videos = [
        Video(site="x", page_url="unknown", likes=0,
              likes_metadata_available=False),
        Video(site="x", page_url="first", likes=8,
              likes_metadata_available=True),
        Video(site="x", page_url="tied", likes=8,
              likes_metadata_available=True),
    ]

    assert [video.page_url for video in sort_by_source_metric(videos, "likes")] == [
        "first", "tied", "unknown",
    ]


def test_collect_caps_at_500_and_requests_30_candidates_without_mutating_filters():
    parser = PagingParser(lambda cursor: SearchResult(
        [Video(site="x", page_url=f"https://x/{int(cursor or 0) * 30 + i}",
               likes=i, likes_metadata_available=True) for i in range(30)],
        next_cursor=str(int(cursor or 0) + 1)))
    filters = _filters(["x"])

    result = _collect({"x": parser}, filters)

    assert len(result.videos_by_source["x"]) == 500
    assert result.completion_by_source["x"] == "limit"
    assert all(request["limit"] == 30 for request in parser.request_filters)
    assert filters["limit"] == 9
    assert result.metric_by_source["x"] == "likes"


def test_empty_filtered_page_does_not_end_feed_before_next_cursor():
    parser = PagingParser(lambda cursor: (
        SearchResult([Video(site="x", page_url="https://x/blocked", tags=["loli"],
                            tag_metadata_available=True)], "next")
        if not cursor else SearchResult([
            Video(site="x", page_url="https://x/allowed", tags=["adult"],
                  likes=5, likes_metadata_available=True,
                  tag_metadata_available=True)
        ])
    ))

    result = _collect({"x": parser}, _filters(["x"]))

    assert [video.page_url for video in result.videos_by_source["x"]] == [
        "https://x/allowed"
    ]
    assert result.completion_by_source["x"] == "complete"
    assert parser.cursors == ["", "next"]


def test_cursor_cycle_marks_source_partial_and_stops_repeated_requests():
    parser = PagingParser(lambda cursor: SearchResult(
        [Video(site="x", page_url=f"https://x/{len(cursor)}-{cursor}")],
        next_cursor={"": "A", "A": "B", "B": "A"}[cursor]))

    result = _collect({"x": parser}, _filters(["x"]))

    assert parser.cursors == ["", "A", "B"]
    assert result.completion_by_source["x"] == "partial"


def test_duplicate_urls_are_removed_across_source_pages_and_sources():
    shared = Video(site="first", page_url="https://x/shared")
    first = PagingParser(lambda cursor: SearchResult([shared], "next") if not cursor
                         else SearchResult([Video(site="first", page_url="https://x/first")]))
    second = PagingParser(lambda _cursor: SearchResult([
        Video(site="second", page_url="https://x/shared"),
        Video(site="second", page_url="https://x/second"),
    ]))

    result = _collect({"first": first, "second": second},
                      _filters(["second", "first"]))

    assert [video.page_url for video in result.videos_by_source["first"]] == [
        "https://x/shared", "https://x/first"
    ]
    assert [video.page_url for video in result.videos_by_source["second"]] == [
        "https://x/second"
    ]


def test_later_page_error_keeps_prior_results_and_marks_partial():
    parser = PagingParser(lambda cursor: SearchResult([
        Video(site="x", page_url="https://x/first")
    ], "next") if not cursor else RuntimeError("network failure"))

    result = _collect({"x": parser}, _filters(["x"]))

    assert [video.page_url for video in result.videos_by_source["x"]] == [
        "https://x/first"
    ]
    assert result.completion_by_source["x"] == "partial"
    assert "x" in result.errors


def test_full_export_reports_page_progress_without_changing_result_order():
    from services.full_export import collect_full_export

    progress = []

    async def no_sleep(_seconds):
        return None

    async def receive_progress(value):
        progress.append(value)

    parser = PagingParser(lambda cursor: SearchResult([
        Video(site="x", page_url=f"https://x/{cursor or '1'}")
    ], "next") if not cursor else SearchResult([
        Video(site="x", page_url="https://x/2")
    ]))
    result = asyncio.run(collect_full_export(
        {"x": parser}, _filters(["x"]), excluded_urls=set(),
        category_support={"x": True}, sleep=no_sleep,
        progress_callback=receive_progress,
    ))

    assert [item["page"] for item in progress] == [1, 2]
    assert [item["count"] for item in progress] == [1, 2]
    assert [video.page_url for video in result.videos_by_source["x"]] == [
        "https://x/1", "https://x/2",
    ]
