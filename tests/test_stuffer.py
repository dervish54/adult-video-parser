import datetime

from parsers.stuffer import (StufferParser, build_params, build_request_plan,
                             file_url_from_thumbnail, page_from_cursor,
                             parse_detail_likes, parse_detail_prompt, parse_item,
                             tag_catalog_from_weekly_counts,
                             item_matches_site_filters)
from services.search_pipeline import filter_candidates


def test_server_tag_query_survives_bot_value_filter():
    item = {"id": 42, "prompt": "((hyper thick hips))", "image":
            "https://stuffer.ai/video/sample.mp4", "upvotes": 1}
    video = parse_item(item, matched_tag="hyper")
    filtered, reason = filter_candidates(
        [video], {"tags": ["hyper"], "limit": 30}, max_results=10)
    assert reason == ""
    assert filtered == [video]
    assert "hyper" in video.tags


def test_file_url_from_thumbnail():
    thumb = "https://stufferai.com/video-thumbnail/stuffer.ai-20260104-abc-thumb.mp4"
    assert file_url_from_thumbnail(thumb) == "https://stufferai.com/video/stuffer.ai-20260104-abc.mp4"
    assert file_url_from_thumbnail("https://x/img.jpg") == ""
    assert file_url_from_thumbnail("") == ""


def test_build_params_maps_filters():
    f = {"order": "score", "min_likes": 50,
         "date_from": "2026-09-01", "date_to": "2026-09-10"}
    p = build_params(["bbw"], f, 100)
    assert p["query"] == "bbw"
    assert p["mediaType"] == "videos"
    assert p["sort"] == "score"
    assert p["minUpvotes"] == "50"
    assert p["startMs"].isdigit() and p["endMs"].isdigit()


def test_build_params_order_fallback():
    assert build_params([], {"order": "nonsense"}, 10)["sort"] == "score"
    assert build_params([], {"order": "views"}, 10)["sort"] == "views"


def test_build_params_maps_stuffer_specific_filters():
    params = build_params(["goth"], {
        "order": "trending", "min_likes": 5, "min_views": 100,
        "min_duration": 2, "max_duration": 12, "model_id": 17,
        "username": "creator",
    }, 30)
    assert params["sort"] == "views"
    assert params["minUpvotes"] == "5"
    assert params["minViews"] == "100"
    assert params["minDuration"] == "2"
    assert params["maxDuration"] == "12"
    assert params["modelId"] == "17"
    assert params["username"] == "creator"


def test_request_plan_uses_recent_feed_without_an_empty_search_query():
    plan = build_request_plan([], {"order": "new", "limit": 30})
    assert plan["skip_reason"] == ""
    assert plan["requests"] == [
        {"kind": "recent", "path": "/recent-images", "params": {"show": "videos"}}
    ]


def test_request_plan_preserves_site_model_filter_on_top_feeds():
    plan = build_request_plan([], {"order": "top_day", "model_id": 17})
    assert plan["requests"][0]["params"]["model"] == "17"


def test_request_plan_reports_guest_only_filter_as_unavailable():
    plan = build_request_plan([], {"order": "top_day", "only_mine": True})
    assert plan["requests"] == []
    assert "only mine" in plan["skip_reason"].casefold()


def test_top_feed_filters_use_available_metadata_and_report_missing_values():
    item = {"views": 200, "duration": 5, "username": "Creator"}
    assert item_matches_site_filters(item, {
        "min_views": 100, "min_duration": 2, "max_duration": 8,
        "username": "creator",
    }) is True
    assert item_matches_site_filters(item, {"min_views": 500}) is False
    assert item_matches_site_filters({}, {"min_views": 1}) is None


def test_request_plan_maps_generic_modes_to_stuffer_feeds_and_categories():
    plan = build_request_plan(
        ["goth", "solo"],
        {"order": "top_week", "tags": ["goth", "solo"],
         "categories": ["SBBW"], "match_mode": "or", "limit": 30},
    )
    tag_requests = [r for r in plan["requests"] if r["kind"] == "tag"]
    category_requests = [r for r in plan["requests"] if r["kind"] == "category"]
    assert [r["params"]["query"] for r in tag_requests] == ["goth", "solo"]
    assert category_requests == [{
        "kind": "category", "path": "/top-images",
        "params": {"hours": "336", "mediaType": "videos", "include": "sbbw"},
        "category": "SBBW",
    }]
    assert plan["week_approximation"] == "2 weeks"


def test_request_plan_fetches_excluded_categories_for_membership_checks():
    plan = build_request_plan(
        ["goth"],
        {"order": "top_day", "tags": ["goth"], "excluded_categories": ["Furry"]},
    )
    assert plan["membership_requests"] == [{
        "kind": "excluded_category", "path": "/top-images",
        "params": {"hours": "24", "mediaType": "videos", "include": "fur"},
        "category": "Furry",
    }]


def test_request_plan_reports_category_filter_that_new_feed_cannot_verify():
    plan = build_request_plan(
        [], {"order": "new", "categories": ["Furry"]}
    )
    assert plan["requests"] == []
    assert "category" in plan["skip_reason"].lower()


def test_cursor_pagination_uses_candidate_limit_and_stable_offsets():
    items = list(range(65))
    first, next_cursor = page_from_cursor(items, "", 30)
    second, next_cursor_2 = page_from_cursor(items, next_cursor, 30)
    third, end_cursor = page_from_cursor(items, next_cursor_2, 30)
    assert first == list(range(30))
    assert second == list(range(30, 60))
    assert third == list(range(60, 65))
    assert end_cursor == ""


def test_detail_prompt_is_unescaped_and_used_as_tag_metadata():
    html = '<p class="infop" id="prompt-42">goth &amp; solo, long_hair</p>'
    prompt = parse_detail_prompt(html, 42)
    assert prompt == "goth & solo, long_hair"
    video = parse_item({"id": 42, "image": "https://stuffer.ai/video/x.mp4",
                        "thumbnail": "https://stuffer.ai/video-thumbnail/x-thumb.mp4"},
                       prompt=prompt, categories=["Furry"])
    assert video.file_url == "https://stuffer.ai/video/x.mp4"
    assert video.tags == ["goth & solo", "long_hair"]
    assert video.categories == ["Furry"]
    assert video.tag_metadata_available is True


def test_detail_likes_and_weekly_catalog_counts_are_mapped():
    html = '<button class="upvoteButton" id="upvoteButton-42"><i></i> (<span>17</span>)</button>'
    assert parse_detail_likes(html, 42) == 17
    rows = [("goth", 1000, 0), ("solo", 700, 1), ("rare", 5, 2)]
    assert tag_catalog_from_weekly_counts(rows, {"goth": 21, "solo": 4}) == [
        ("goth", 21, 0), ("solo", 4, 1), ("rare", 0, 2),
    ]


def test_parse_item():
    item = {"id": 42, "thumbnail": "https://stuffer.ai/video-thumbnail/x-thumb.mp4",
            "upvotes": 12, "views": 88, "duration": 5, "username": "creator",
            "prompt": "a, b"}
    v = parse_item(item)
    assert v.site == "stuffer"
    assert v.file_url == "https://stuffer.ai/video/x.mp4"
    assert v.page_url == "https://stuffer.ai/I/42"
    assert v.likes == 12
    assert v.tags == ["a", "b"]
    assert v.views == 88
    assert v.duration == 5
    assert v.username == "creator"
