from pathlib import Path
import json
from datetime import date

import parsers.ourdream as ourdream
from bot.wizard import PARSERS
from parsers.base import Video
from parsers.ourdream import (build_params, parse_explore_videos,
                              catalog_tags_from_weekly_counts)


FIXTURE = Path(__file__).parent / "fixtures" / "ourdream_explore_shell.html"


def test_parse_explore_videos_maps_server_rendered_character_records():
    videos = parse_explore_videos(FIXTURE.read_text(encoding="utf-8"))

    assert len(videos) == 2
    assert videos[0].site == "ourdream"
    assert videos[0].file_url == "https://vid.ourdream.ai/ec410d64-8a58-46a2-b0ff-ef32098fe1f7"
    assert videos[0].page_url == "https://ourdream.ai/c/gina-bellandi-HU657kYN3w"
    assert videos[0].title == "Gina: The Shameless Karen"
    assert videos[0].tags == ["MILF", "Busty", "Adult"]
    assert videos[0].tag_metadata_available is True
    assert videos[0].likes == 258
    assert videos[0].date == "2026-09-30"
    assert videos[0].preview_url.startswith("https://img.ourdream.ai/thumb/")


def test_parse_explore_videos_skips_records_without_verified_video_urls():
    html = '<script>self.__next_f.push([1,"64:{\\"typesenseInitial\\":{\\"characters\\":[{\\"displayId\\":\\"still-only\\",\\"displayImageUrls\\":[\\"https://img.ourdream.ai/thumb/a\\"]}]}}"])</script>'

    assert parse_explore_videos(html) == []


def test_explore_ssr_does_not_claim_unverified_server_side_filters():
    assert build_params(["MILF"], {"order": "top_week"}) == {}
    assert build_params(["MILF", "Asian"], {"order": "new"}) == {}


def test_ourdream_is_registered_as_a_search_source():
    assert "ourdream" in PARSERS


def test_parse_explore_videos_excludes_underage_or_teen_tagged_records():
    initial = {"typesenseInitial": {"characters": [
        {"displayId": "underage", "name": "Underage", "age": 17,
         "displayImageUrls": ["https://vid.ourdream.ai/11111111-1111-1111-1111-111111111111"]},
        {"displayId": "teen-tagged", "name": "Teen role", "age": 22,
         "tags": ["Teen"], "displayImageUrls": [
             "https://vid.ourdream.ai/22222222-2222-2222-2222-222222222222"]},
    ]}}
    flight_payload = "64:" + json.dumps(initial, separators=(",", ":"))
    html = '<script>self.__next_f.push(' + json.dumps([1, flight_payload]) + ")</script>"

    assert parse_explore_videos(html) == []


def test_ourdream_does_not_publish_snapshot_tags_as_weekly_catalog_counts():
    assert catalog_tags_from_weekly_counts(None) == []
    assert catalog_tags_from_weekly_counts({}) == []


def test_weekly_category_catalog_counts_unique_videos_and_keeps_zeroes():
    count_categories = getattr(ourdream, "catalog_categories_from_weekly_records", None)
    assert callable(count_categories), "the OurDream weekly category catalog is missing"

    categories = count_categories({
        "ai-anal-porn": [
            Video(site="ourdream", page_url="https://ourdream.ai/video/a",
                  date="2026-10-03"),
            Video(site="ourdream", page_url="https://ourdream.ai/video/a",
                  date="2026-10-03"),
            Video(site="ourdream", page_url="https://ourdream.ai/video/old",
                  date="2026-09-26"),
            Video(site="ourdream", page_url="https://ourdream.ai/video/future",
                  date="2026-10-04"),
        ],
        "ai-anime-porn": [
            Video(site="ourdream", page_url="https://ourdream.ai/video/b",
                  date="2026-09-27"),
        ],
    }, today=date(2026, 10, 3))

    counts = {category: count for category, count, _position in categories}
    assert len(categories) == len(ourdream.VIDEO_CATEGORY_SLUGS)
    assert counts["ai-anal-porn"] == 1
    assert counts["ai-anime-porn"] == 1
    assert counts["ai-bbw-porn"] == 0
    assert [category for category, _, _ in categories[:2]] == [
        "ai-anal-porn", "ai-anime-porn",
    ]


def test_video_library_page_maps_public_video_objects_without_claiming_full_file_access():
    parse_page = getattr(ourdream, "parse_video_library_page", None)
    assert parse_page is not None, "the public video-library parser is missing"

    videos, next_cursor = parse_page(
        (Path(__file__).parent / "fixtures" / "ourdream_video_category_ai_anime.html")
        .read_text(encoding="utf-8"),
        "ai-anime-porn",
        page=1,
    )

    assert len(videos) == 21
    assert videos[0].site == "ourdream"
    assert videos[0].file_url == ""
    assert videos[0].page_url == "https://ourdream.ai/video/260929_v15min_anime_momo_pastel_16x9"
    assert videos[0].preview_url == (
        "https://static.ourdream.ai/cdn-cgi/image/format=auto,q=90,width=360/"
        "dream-studio/outputs/thumbnails/260929_v15min_anime_momo_pastel_clean.jpg"
    )
    assert videos[0].title == "Pastel Anime Girl Fucked On Her Soft Pink Bedroom Floor"
    assert videos[0].date == "2026-10-02"
    assert videos[0].categories == ["ai-anime-porn"]
    assert videos[0].tag_metadata_available is False
    assert next_cursor == "2"


def test_video_library_request_plan_uses_category_pages_and_keeps_independent_cursors():
    plan = getattr(ourdream, "build_video_library_requests", None)
    encode = getattr(ourdream, "encode_video_library_cursor", None)
    assert plan is not None, "the video-library request planner is missing"
    assert encode is not None, "the per-category cursor encoder is missing"

    assert plan(["ai-anime-porn", "realistic-ai-porn"]) == [
        ("ai-anime-porn", 1, 0),
        ("realistic-ai-porn", 1, 0),
    ]
    cursor = encode({"ai-anime-porn": (2, 0), "realistic-ai-porn": (3, 0)})
    assert plan(["ai-anime-porn", "realistic-ai-porn"], cursor) == [
        ("ai-anime-porn", 2, 0),
        ("realistic-ai-porn", 3, 0),
    ]


def test_video_library_request_plan_ignores_invalid_and_unselected_cursor_categories():
    plan = getattr(ourdream, "build_video_library_requests", None)
    encode = getattr(ourdream, "encode_video_library_cursor", None)
    assert plan is not None, "the video-library request planner is missing"
    assert encode is not None, "the per-category cursor encoder is missing"

    cursor = encode({"ai-anime-porn": (2, 0), "not-a-real-category": (8, 0)})
    assert plan(["ai-anime-porn", "https://attacker.invalid/"], cursor) == [
        ("ai-anime-porn", 2, 0),
    ]


def test_video_library_cursor_keeps_unreturned_items_before_advancing_page():
    advance = getattr(ourdream, "advance_video_library_cursor", None)
    plan = getattr(ourdream, "build_video_library_requests", None)
    assert advance is not None, "the category cursor advancement helper is missing"
    assert plan is not None, "the video-library request planner is missing"

    first_page = plan(["ai-anime-porn"])
    cursor = advance(first_page, {"ai-anime-porn": 21}, {"ai-anime-porn": 2},
                     {"ai-anime-porn": 15})
    assert plan(["ai-anime-porn"], cursor) == [("ai-anime-porn", 1, 15)]

    cursor = advance(first_page, {"ai-anime-porn": 21}, {"ai-anime-porn": 2},
                     {"ai-anime-porn": 21})
    assert plan(["ai-anime-porn"], cursor) == [("ai-anime-porn", 2, 0)]


def test_video_library_query_plan_combines_tag_and_category_search_safely():
    build_plan = getattr(ourdream, "build_ourdream_query_plan", None)
    assert build_plan is not None, "the OurDream query planner is missing"

    use_explore, pages = build_plan(["MILF"], {"categories": ["ai-anime-porn"]})
    assert use_explore is True
    assert pages == [("ai-anime-porn", 1, 0)]

    use_explore, pages = build_plan([], {"categories": ["ai-anime-porn"]})
    assert use_explore is False
    assert pages == [("ai-anime-porn", 1, 0)]

    use_explore, pages = build_plan([], {
        "categories": ["ai-anime-porn"], "excluded_tags": ["BDSM"]
    })
    assert use_explore is True
    assert pages == []


def test_video_search_interleaves_category_batches_and_tracks_cursor_consumption():
    interleave = getattr(ourdream, "interleave_video_batches", None)
    assert interleave is not None, "the per-category round-robin merge is missing"

    videos, emitted = interleave([
        ("ai-anime-porn", ["anime-1", "anime-2", "anime-3"]),
        ("realistic-ai-porn", ["realistic-1", "realistic-2"]),
    ], limit=3)

    assert videos == ["anime-1", "realistic-1", "anime-2"]
    assert emitted == {"ai-anime-porn": 2, "realistic-ai-porn": 1}
