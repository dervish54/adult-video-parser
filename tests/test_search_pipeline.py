from parsers.base import Video
from services.search_pipeline import (dedupe_new_results, filter_candidates,
                                      group_by_source, select_search_sources,
                                      advance_cursor, split_pending_page,
                                      drain_pending_page, result_url_key)


def test_candidates_apply_or_filters_blacklists_likes_and_dedupe():
    videos = [
        Video(site="x", page_url="https://x/1", tags=["MILF"], likes=20,
              tag_metadata_available=True),
        Video(site="x", page_url="https://x/2", categories=["Anime"], likes=20,
              tag_metadata_available=True),
        Video(site="x", page_url="https://x/3", tags=["MILF", "Teen"], likes=20,
              tag_metadata_available=True),
        Video(site="x", page_url="https://x/4", tags=["MILF"], likes=2,
              tag_metadata_available=True),
        Video(site="x", page_url="https://x/1", tags=["MILF"], likes=20,
              tag_metadata_available=True),
    ]
    filters = {
        "tags": ["MILF"],
        "categories": ["Anime"],
        "excluded_tags": ["Teen"],
        "excluded_categories": [],
        "min_likes": 10,
        "format": "any",
        "limit": 30,
    }

    result, reason = filter_candidates(videos, filters)

    assert reason == ""
    assert [video.page_url for video in result] == ["https://x/1", "https://x/2"]


def test_permanent_loli_tag_block_applies_without_user_filters_and_ignores_case():
    blocked = Video(site="test", page_url="https://site.test/loli", tags=["LoLi"])
    facet_blocked = Video(site="test", page_url="https://site.test/facet-loli",
                          tags=["Tags: LoLi"])
    allowed = Video(site="test", page_url="https://site.test/other", tags=["MILF"])

    result, reason = filter_candidates([blocked, facet_blocked, allowed], {"limit": 30})

    assert reason == ""
    assert result == [allowed]


def test_permanent_loli_block_matches_the_tag_not_a_substring():
    similar = Video(site="test", page_url="https://site.test/similar", tags=["loli_futa"])
    facet_similar = Video(site="test", page_url="https://site.test/facet-similar",
                          tags=["Tags: loli_futa"])

    result, _ = filter_candidates([similar, facet_similar], {"limit": 30})

    assert result == [similar, facet_similar]


def test_more_discards_loli_from_a_saved_pending_page():
    pending = {
        "videos": [
            {"site": "test", "page_url": "https://site.test/loli", "tags": ["loli"]},
            {"site": "test", "page_url": "https://site.test/ok", "tags": ["MILF"]},
        ],
        "next_cursor": "page-2",
    }

    page, rest = drain_pending_page(pending)

    assert [video.page_url for video in page] == ["https://site.test/ok"]
    assert rest["videos"] == []
    assert rest["next_cursor"] == "page-2"


def test_candidates_are_capped_at_30_then_at_10_results_per_source():
    videos = [Video(site="x", page_url=f"https://x/{n}", tags=["MILF"], likes=50)
              for n in range(40)]

    result, reason = filter_candidates(videos, {
        "tags": ["MILF"], "categories": [], "min_likes": 0,
        "format": "any", "limit": 30,
    })

    assert reason == ""
    assert [video.page_url for video in result] == [f"https://x/{n}" for n in range(10)]


def test_previously_shown_urls_are_removed_before_the_ten_result_limit():
    old = [Video(site="x", page_url=f"https://x/old-{n}") for n in range(12)]
    fresh = [Video(site="x", page_url=f"https://x/new-{n}") for n in range(12)]
    previous_urls = {video.page_url for video in old}

    result, reason = filter_candidates(
        old + fresh, {"limit": 30}, max_results=10,
        excluded_urls=previous_urls,
    )

    assert reason == ""
    assert [video.page_url for video in result] == [
        f"https://x/new-{n}" for n in range(10)
    ]


def test_pending_page_skips_previously_shown_before_taking_ten():
    old = [Video(site="x", page_url=f"https://x/old-{n}") for n in range(12)]
    fresh = [Video(site="x", page_url=f"https://x/new-{n}") for n in range(12)]
    _, pending = split_pending_page(old + fresh, "page-2", page_size=0)

    page, rest = drain_pending_page(
        pending, excluded_urls={video.page_url for video in old}
    )

    assert [video.page_url for video in page] == [
        f"https://x/new-{n}" for n in range(10)
    ]
    assert [row["page_url"] for row in rest["videos"]] == [
        "https://x/new-10", "https://x/new-11"
    ]
    assert rest["next_cursor"] == "page-2"


def test_result_history_key_prefers_stable_video_page_url():
    video = Video(site="x", file_url="https://cdn.test/video.mp4?token=short-lived",
                  page_url="https://x/video/123")

    assert result_url_key(video) == "https://x/video/123"


def test_source_is_skipped_when_active_tag_filter_cannot_be_checked():
    videos = [Video(site="x", page_url="https://x/1", title="No tag metadata")]

    result, reason = filter_candidates(videos, {
        "tags": ["MILF"], "categories": [], "min_likes": 0,
        "format": "any", "limit": 30,
    })

    assert result == []
    assert "tag/category metadata" in reason


def test_verified_empty_tag_metadata_is_filtered_without_skipping_source():
    videos = [Video(site="x", page_url="https://x/1", tags=[],
                    tag_metadata_available=True)]

    result, reason = filter_candidates(videos, {
        "tags": ["MILF"], "categories": [], "min_likes": 0,
        "format": "any", "limit": 30,
    })

    assert result == []
    assert reason == ""


def test_category_match_does_not_bypass_unverifiable_tag_blacklist():
    videos = [Video(site="x", page_url="https://x/1", categories=["Anime"],
                    tag_metadata_available=False)]

    result, reason = filter_candidates(videos, {
        "tags": [], "categories": ["Anime"], "excluded_tags": ["Teen"],
        "excluded_categories": [], "min_likes": 0, "format": "any", "limit": 30,
    })

    assert result == []
    assert reason == "tag metadata unavailable; source skipped"


def test_nonempty_partial_tag_list_does_not_verify_tag_blacklist():
    videos = [Video(site="x", page_url="https://x/1", tags=["MILF"],
                    categories=["Anime"])]

    result, reason = filter_candidates(videos, {
        "tags": [], "categories": ["Anime"], "excluded_tags": ["Teen"],
        "excluded_categories": [], "min_likes": 0, "format": "any", "limit": 30,
    })

    assert result == []
    assert reason == "tag metadata unavailable; source skipped"


def test_format_filter_keeps_unknown_orientation_and_uses_preview_dimensions():
    horizontal = Video(site="x", page_url="https://x/1", width=1920, height=1080)
    vertical = Video(site="x", page_url="https://x/2", width=720, height=1280)
    unknown = Video(site="x", page_url="https://x/3")

    result, reason = filter_candidates([horizontal, vertical, unknown], {
        "tags": [], "categories": [], "min_likes": 0,
        "format": "horizontal", "limit": 30,
    })

    assert reason == ""
    assert [video.page_url for video in result] == ["https://x/1", "https://x/3"]


def test_results_are_grouped_by_source_in_registry_order_and_deduplicated():
    pages = {
        "civitai": [Video(site="civitai", page_url="https://x/shared"),
                    Video(site="civitai", page_url="https://x/c")],
        "aibooru": [Video(site="aibooru", page_url="https://x/a"),
                    Video(site="aibooru", page_url="https://x/shared")],
    }

    result = group_by_source(pages, ["aibooru", "civitai"])

    assert [(video.site, video.page_url) for video in result] == [
        ("aibooru", "https://x/a"),
        ("aibooru", "https://x/shared"),
        ("civitai", "https://x/c"),
    ]


def test_previous_pages_are_deduplicated_by_media_or_page_url():
    videos = [
        Video(site="x", file_url="https://cdn/video.mp4", page_url="https://x/1"),
        Video(site="x", page_url="https://x/2"),
    ]

    result, seen = dedupe_new_results(videos, ["https://cdn/video.mp4"])

    assert [video.page_url for video in result] == ["https://x/2"]
    assert seen == ["https://cdn/video.mp4", "https://x/2"]


def test_more_skips_sources_without_cursor_and_reports_the_reason():
    parsers = {
        "a": type("Parser", (), {"capabilities": {"cursor": True}})(),
        "b": type("Parser", (), {"capabilities": {"cursor": False}})(),
    }

    selected, skipped = select_search_sources(parsers, ["a", "b"], {}, more=True)

    assert selected == ["a"]
    assert skipped == ["b: cursor pagination unsupported"]


def test_cursor_is_removed_when_source_reaches_the_end():
    updated = advance_cursor({"aibooru": "20", "goloveai": "30"}, "goloveai", "")

    assert updated == {"aibooru": "20"}


def test_thirty_candidates_are_delivered_ten_at_a_time_without_loss():
    videos = [Video(site="x", page_url=f"https://x/{n}") for n in range(23)]
    first, pending = split_pending_page(videos, "page-2")
    second, pending = drain_pending_page(pending)
    third, pending = drain_pending_page(pending)

    assert [len(first), len(second), len(third)] == [10, 10, 3]
    assert [video.page_url for video in first + second + third] == [
        video.page_url for video in videos
    ]
    assert pending["videos"] == []
    assert pending["next_cursor"] == "page-2"


def test_more_uses_pending_page_even_without_parser_cursor_and_skips_exhausted():
    parsers = {
        "pending": type("Parser", (), {"capabilities": {"cursor": False}})(),
        "exhausted": type("Parser", (), {"capabilities": {"cursor": True}})(),
        "next": type("Parser", (), {"capabilities": {"cursor": True}})(),
    }
    selected, skipped = select_search_sources(
        parsers, list(parsers), {}, more=True,
        cursors={"next": "page-2"}, pending={"pending": {"videos": [{"site": "pending"}]}}
    )

    assert selected == ["pending", "next"]
    assert skipped == []
