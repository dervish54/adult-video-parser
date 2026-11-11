from datetime import date

from bot.wizard import ALL_SOURCES, PARSERS
from parsers.fapify import (
    FAPIFY_TAGS,
    FapifyParser,
    build_params,
    catalog_tags_from_weekly_records,
    category_name_for_order,
    encode_cursor,
    parse_categories,
    parse_cursor,
    parse_video,
)


def _video_record(**overrides):
    record = {
        "_id": "collection-1",
        "name": "Deep Throat",
        "status": "COMPLETED",
        "isPublic": True,
        "model": "model-1",
        "keywords": ["Blowjob", "Handjob"],
        "categories": [{"name": "Trending", "priority": 2}],
        "publishedAt": "2026-10-02T12:00:00Z",
        "createdAt": "2026-10-02T12:00:00Z",
        "input": {
            "image": {
                "resizedImage": {
                    "url": "https://cdn.example/input.webp?token=redacted",
                    "width": 512,
                    "height": 763,
                }
            }
        },
        "output": {
            "type": "VIDEO",
            "resolution": "HIGH",
            "fps": 45,
            "videoDuration": 5,
            "video": {
                "url": "https://cdn.example/video.mp4?token=redacted",
                "posterUrl": "https://cdn.example/poster.webp?token=redacted",
            },
        },
    }
    record.update(overrides)
    return record


def test_api_categories_and_sort_aliases_match_the_live_contract():
    categories = parse_categories({
        "data": [
            {"_id": "trending-id", "name": "Trending"},
            {"_id": "new-id", "name": "New"},
            {"_id": "favorites-id", "name": "Most Favorited"},
            {"_id": "rated-id", "name": "Top Rated"},
        ]
    })

    assert categories == {
        "trending": "trending-id",
        "new": "new-id",
        "most favorited": "favorites-id",
        "top rated": "rated-id",
    }
    assert category_name_for_order("new") == "New"
    assert category_name_for_order("hottest") == "Trending"
    assert category_name_for_order("top_week") == "Most Favorited"
    assert category_name_for_order("most_liked") == "Most Favorited"


def test_build_params_uses_api_page_search_and_single_keyword_fields():
    assert build_params(2, {"search": "Deep Throat"}, keyword="Blowjob") == {
        "page": 2,
        "search": "Deep Throat",
        "keyword": "Blowjob",
    }
    assert build_params(1, {}) == {"page": 1}
    assert build_params(1, {}, keyword="BIZARRE")["keyword"] == "Disturbing"


def test_parse_video_maps_verified_public_mp4_and_leaves_output_orientation_unknown():
    video = parse_video(_video_record())

    assert video.site == "fapify"
    assert video.file_url == "https://cdn.example/video.mp4?token=redacted"
    assert video.preview_url == "https://cdn.example/poster.webp?token=redacted"
    assert video.title == "Deep Throat"
    assert video.tags == ["Blowjob", "Handjob"]
    assert video.categories == []
    assert video.likes == 0
    assert video.date == "2026-10-02"
    assert video.width is None and video.height is None
    assert video.tag_metadata_available is True


def test_parse_video_distinguishes_empty_keywords_from_missing_metadata():
    assert parse_video(_video_record(keywords=[])).tag_metadata_available is True

    record = _video_record()
    record.pop("keywords")
    assert parse_video(record).tag_metadata_available is False


def test_parse_video_rejects_nonvideo_private_incomplete_and_underage_labelled_records():
    assert parse_video(_video_record(output={"type": "IMAGE"})) is None
    assert parse_video(_video_record(isPublic=False)) is None
    assert parse_video(_video_record(status="FAILED")) is None
    assert parse_video(_video_record(keywords=["Teen"])) is None
    assert parse_video(_video_record(name="Underage character")) is None


def test_cursor_round_trips_page_and_offset_without_skipping_page_remainders():
    assert parse_cursor("") == (1, 0)
    assert parse_cursor(encode_cursor(2, 10)) == (2, 10)
    assert parse_cursor("invalid") == (1, 0)


def test_weekly_catalog_counts_keywords_from_public_video_records_only():
    records = [
        _video_record(keywords=["Blowjob", "Bizarre"]),
        _video_record(
            _id="old",
            publishedAt="2026-09-26T12:00:00Z",
            createdAt="2026-09-26T12:00:00Z",
            keywords=["BDSM"],
        ),
        _video_record(_id="still", output={"type": "IMAGE"}, keywords=["Ass"]),
    ]

    rows = catalog_tags_from_weekly_records(records, date(2026, 9, 27), date(2026, 10, 3))
    counts = {tag: count for tag, count, _position in rows}

    assert len(rows) == len(FAPIFY_TAGS)
    assert counts["Blowjob"] == 1
    assert counts["BIZARRE"] == 1
    assert counts["BDSM"] == 0
    assert counts["Ass"] == 0


def test_fapify_is_registered_and_marks_filters_the_api_cannot_verify():
    parser = PARSERS["fapify"]
    assert "fapify" in ALL_SOURCES
    assert isinstance(parser, FapifyParser)
    assert parser.capabilities["categories"] is False
    assert parser.capabilities["min_likes"] is False
    assert parser.capabilities["cursor"] is True
    assert parser.capabilities["approximate_orders"]["top_week"] == "Most Favorited (no period filter)"
