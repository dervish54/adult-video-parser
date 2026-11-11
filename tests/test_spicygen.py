from datetime import date, datetime, timezone

from parsers.base import Video
from parsers.spicygen import (
    build_request,
    catalog_tags_from_api,
    decode_cursor,
    encode_cursor,
    extract_videos,
    filter_videos,
    parse_video,
    sort_for_order,
    weekly_counts_from_records,
)


def _raw_video(**changes):
    item = {
        "id": "video-1",
        "slug": "adult-video",
        "seoTitle": "Adult video",
        "tags": ["18+", "Anime", "Naked"],
        "isNsfw": True,
        "isLandscape": False,
        "thumbnailUrl": "https://cdn.example/thumb.jpg",
        "secureUrl": "https://cdn.example/video.mp4",
        "createdAt": "2026-10-02T12:00:00Z",
        "likes": 12,
    }
    item.update(changes)
    return item


def test_sort_mapping_uses_site_sort_or_documented_new_feed_approximation():
    assert sort_for_order("new") == "new"
    assert sort_for_order("trending") == "trending"
    assert sort_for_order("hottest") == "trending"
    assert sort_for_order("most_liked") == "popular"
    assert sort_for_order("top_day") == "new"
    assert sort_for_order("top_week") == "new"
    assert sort_for_order("top_month") == "new"


def test_request_sends_tag_or_search_adult_gate_sort_and_cap():
    payload = build_request(
        ["Anime", "Blowjob"],
        {"tags": ["Anime", "Blowjob"], "order": "trending", "limit": 99},
        ["seen-1", "seen-2"],
    )

    assert payload == {
        "tags": ["Anime", "Blowjob"],
        "limit": 30,
        "excludeIds": ["seen-1", "seen-2"],
        "nsfw": True,
        "sort": "trending",
    }


def test_cursor_round_trip_preserves_seen_video_ids():
    cursor = encode_cursor(["a", "b"])

    assert decode_cursor(cursor) == ["a", "b"]
    assert decode_cursor("") == []
    assert decode_cursor("not-a-valid-cursor") == []


def test_extract_videos_reads_api_list_and_has_more_flag():
    rows, has_more = extract_videos({"videos": [_raw_video()], "hasMore": True})

    assert rows[0]["id"] == "video-1"
    assert has_more is True


def test_parse_video_requires_explicit_nsfw_and_18_plus_tag():
    assert parse_video(_raw_video()) is not None
    assert parse_video(_raw_video(isNsfw=False)) is None
    assert parse_video(_raw_video(tags=["Naked"], isNsfw=True)) is None


def test_parse_video_maps_direct_media_tags_date_and_orientation_metadata():
    video = parse_video(_raw_video())

    assert video == Video(
        site="spicygen",
        file_url="https://cdn.example/video.mp4",
        page_url="https://www.spicygen.ai/",
        preview_url="https://cdn.example/thumb.jpg",
        title="Adult video",
        tags=["18+", "Anime", "Naked"],
        likes=12,
        date="2026-10-02T12:00:00Z",
        width=None,
        height=None,
        tag_metadata_available=True,
        likes_metadata_available=True,
        is_landscape=False,
    )


def test_tag_filters_use_or_and_exclusions_and_min_likes():
    videos = [
        Video(site="spicygen", tags=["18+", "Anime"], likes=8),
        Video(site="spicygen", tags=["18+", "Blowjob"], likes=9),
        Video(site="spicygen", tags=["18+", "Anime", "Naked"], likes=50),
        Video(site="spicygen", tags=["18+", "Naked"], likes=100),
    ]

    result = filter_videos(
        videos,
        {"tags": ["Anime", "Blowjob"], "excluded_tags": ["Naked"], "min_likes": 8},
        now=datetime(2026, 10, 3, tzinfo=timezone.utc),
    )

    assert result == videos[:2]


def test_top_week_filters_old_records_then_sorts_by_likes():
    videos = [
        Video(site="spicygen", tags=["18+"], likes=8, date="2026-10-01T00:00:00Z"),
        Video(site="spicygen", tags=["18+"], likes=20, date="2026-09-30T00:00:00Z"),
        Video(site="spicygen", tags=["18+"], likes=100, date="2026-09-20T00:00:00Z"),
    ]

    result = filter_videos(
        videos,
        {"order": "top_week"},
        now=datetime(2026, 10, 3, tzinfo=timezone.utc),
    )

    assert result == [videos[1], videos[0]]


def test_weekly_counts_use_seven_local_calendar_days_and_api_catalog_order():
    records = [
        {"createdAt": "2026-09-26T21:00:00Z", "tags": ["18+", "Naked"], "isNsfw": True},
        {"createdAt": "2026-10-02T12:00:00Z", "tags": ["18+", "Anime"], "isNsfw": True},
        {"createdAt": "2026-09-26T20:59:59Z", "tags": ["Too old"], "isNsfw": True},
    ]
    counts = weekly_counts_from_records(records, today=date(2026, 10, 3))
    catalog = catalog_tags_from_api(
        [
            {"tag": "Naked", "count": 50, "isNsfw": True},
            {"tag": "18+", "count": 100, "isNsfw": True},
            {"tag": "Anime", "count": 20, "isNsfw": True},
            {"tag": "SFW tag", "count": 500, "isNsfw": False},
        ],
        counts,
    )

    assert counts == {"18+": 2, "Naked": 1, "Anime": 1}
    assert catalog == [("18+", 2, 0), ("Naked", 1, 1), ("Anime", 1, 2)]


def test_spicygen_is_registered_after_pornalchemy():
    from bot.wizard import ALL_SOURCES, PARSERS

    assert PARSERS["spicygen"].site == "spicygen"
    assert PARSERS["spicygen"].capabilities["format"] == "client"
    assert PARSERS["spicygen"].capabilities["categories"] is False
    assert ALL_SOURCES.index("spicygen") == ALL_SOURCES.index("pornalchemy") + 1
