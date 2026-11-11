import parsers.createporn as createporn
from parsers.createporn import GENRES, ORDER_MAP, parse_series, slugify

SERIES = {
    "_id": "6ab3961937f97f8842836df2",
    "title": "Hold the Pose",
    "synopsis": "Her morning yoga turns into something else.",
    "genres": ["erotic_couplings", "fetish"],
    "styleName": "Realistic X V4",
    "viewCount": 23137,
    "likeCount": 293,
    "createdAt": "2026-09-23T09:11:29.151Z",
    "coverImage": "https://cdn2.createporn.com/6abf87cd.jpg",
}


def test_parse_series_builds_card_without_file_url():
    v = parse_series(SERIES)
    # the public API withholds media, so this is a card-mode result
    assert v.file_url == ""
    assert v.page_url.endswith("/video/6ab3961937f97f8842836df2/hold-the-pose")
    assert v.preview_url == "https://cdn2.createporn.com/6abf87cd.jpg"
    assert v.likes == 293 and v.date.startswith("2026-09-23")


def test_parse_series_normalises_underscores_and_keeps_style():
    v = parse_series(SERIES)
    assert "erotic couplings" in v.tags and "Realistic X V4" in v.tags


def test_parse_series_falls_back_to_title_when_no_synopsis():
    v = parse_series({**SERIES, "synopsis": ""})
    assert v.title == "Hold the Pose"


def test_parse_series_survives_missing_id():
    v = parse_series({"title": "No Id"})
    assert v.page_url == "https://www.createporn.com"
    assert v.file_url == ""


def test_parse_series_tolerates_non_dict():
    assert parse_series(None).site == "createporn"


def test_slugify_matches_site_urls():
    assert slugify("Hold the Pose") == "hold-the-pose"
    assert slugify("The Silver Aegis!") == "the-silver-aegis"
    assert slugify("") == ""


def test_order_map_only_uses_server_accepted_values():
    accepted = {"new", "most_watched", "most_liked", "most_saved", "most_commented"}
    assert set(ORDER_MAP.values()) <= accepted
    assert ORDER_MAP["score"] == "most_watched"
    assert ORDER_MAP["recent"] == "new"


def test_genres_are_unique_and_normalised_source():
    assert len(GENRES) == len(set(GENRES))
    assert "erotic_couplings" in GENRES


def test_extract_episode_video_url_reads_public_json_ld_content_url():
    extract = getattr(createporn, "extract_episode_video_url", None)
    assert callable(extract), "Createporn needs to resolve media from the public watch page"

    html = ('<script type="application/ld+json">'
            '{"@type":"VideoObject","contentUrl":"https://cdn8.createporn.com/episode.mp4"}'
            '</script>')
    assert extract(html) == "https://cdn8.createporn.com/episode.mp4"


def test_extract_episode_video_url_reads_next_rendered_video_fallback():
    extract = getattr(createporn, "extract_episode_video_url", None)
    assert callable(extract), "Createporn needs to resolve media from the public watch page"

    html = '<script>self.__next_f.push([1,"{\\"renderedVideo\\":\\"https://cdn8.createporn.com/next.mp4\\"}"])</script>'
    assert extract(html) == "https://cdn8.createporn.com/next.mp4"


def test_parse_episode_builds_playable_video_with_series_taxonomy():
    parse = getattr(createporn, "parse_episode", None)
    assert callable(parse), "Createporn search results must be episode videos, not series cards"

    episode = {
        "_id": "episode-7", "series": "series-9", "title": "Trial One",
        "number": 1, "description": "An episode", "likes": 17, "views": 93,
        "createdAt": "2026-10-02T18:00:00.000Z",
        "renderedAt": "2026-10-02T18:01:00.000Z", "duration": 63.3,
        "thumbnail": "https://cdn2.createporn.com/episode.jpg",
        "paywalled": False, "locked": False,
    }
    watch_html = ('<script type="application/ld+json">'
                  '{"@type":"VideoObject","contentUrl":"https://cdn8.createporn.com/episode-7.mp4"}'
                  '</script>')

    video = parse(episode, SERIES, watch_html)

    assert video.file_url == "https://cdn8.createporn.com/episode-7.mp4"
    assert video.page_url == "https://www.createporn.com/video/watch/episode-7?series=6ab3961937f97f8842836df2"
    assert video.preview_url == "https://cdn2.createporn.com/episode.jpg"
    assert video.title == "Trial One"
    assert video.tags == ["Realistic X V4"]
    assert video.categories == ["erotic_couplings", "fetish"]
    assert video.likes == 17 and video.views == 93 and video.duration == 63.3


def test_parse_episode_does_not_claim_tag_metadata_from_genres_alone():
    episode = {"_id": "episode-7", "series": "series-9", "locked": False}

    video = createporn.parse_episode(episode, {**SERIES, "styleName": ""})

    assert video.tags == []
    assert video.categories == ["erotic_couplings", "fetish"]
    assert video.tag_metadata_available is False


def test_parse_episode_skips_locked_or_paywalled_media():
    parse = getattr(createporn, "parse_episode", None)
    assert callable(parse), "Createporn must not return videos that require payment or ownership"

    episode = {"_id": "paid-1", "series": "series-9", "paywalled": True,
               "locked": False, "thumbnail": "https://cdn2.createporn.com/paid.jpg"}
    assert parse(episode, SERIES, "") is None


def test_build_request_plan_uses_exact_week_feed_and_cursor_page():
    build = getattr(createporn, "build_request_plan", None)
    assert callable(build), "Createporn needs an explicit mapping from bot modes to site feeds"

    plan = build([], {"order": "top_week"}, page=3)

    assert plan == {
        "endpoint": "https://api.createporn.com/movie/public/feed",
        "params": {"page": 3, "limit": 30, "type": "most_watched", "window": "top7"},
        "notes": [],
    }


def test_build_request_plan_does_not_and_filter_an_or_selection():
    build = getattr(createporn, "build_request_plan", None)
    assert callable(build), "Createporn needs an explicit mapping from bot modes to site feeds"

    plan = build(["Realistic X V4"], {
        "order": "new", "tags": ["Realistic X V4"], "categories": ["drama", "romance"],
    }, page=2)

    assert plan["endpoint"] == "https://api.createporn.com/movie/public/search"
    assert plan["params"] == {"page": 2, "limit": 30, "sort": "new"}


def test_build_request_plan_keeps_tag_argument_in_the_or_selection():
    build = getattr(createporn, "build_request_plan", None)
    assert callable(build)

    plan = build(["Anime"], {
        "order": "new", "tags": ["Realistic X V4"], "categories": [],
    }, page=1)

    assert "style" not in plan["params"]
    assert "genre" not in plan["params"]


def test_build_request_plan_does_not_confuse_same_name_tag_and_category():
    build = getattr(createporn, "build_request_plan", None)
    assert callable(build)

    plan = build(["drama"], {
        "order": "new", "tags": ["drama"], "categories": ["drama"],
    }, page=1)

    assert "style" not in plan["params"]
    assert "genre" not in plan["params"]


def test_build_request_plan_maps_month_likes_and_approximate_daily_sort():
    build = getattr(createporn, "build_request_plan", None)
    assert callable(build), "Createporn needs an explicit mapping from bot modes to site feeds"

    month = build([], {"order": "top_month"}, page=1)
    likes = build([], {"order": "most_liked"}, page=1)
    day = build([], {"order": "top_day"}, page=1)

    assert month["params"]["sort"] == "top1"
    assert likes["params"]["type"] == "most_liked"
    assert likes["params"]["window"] == "top15"
    assert likes["notes"]
    assert day["params"]["sort"] == "hot"
    assert day["notes"]


def test_sort_approximations_are_available_for_the_confirmation_summary():
    approximations = createporn.CreatepornParser.capabilities.get("approximate_orders", {})

    assert "top_day" in approximations and "Hot" in approximations["top_day"]
    assert "most_liked" in approximations and "15" in approximations["most_liked"]
    assert "trending" in approximations and "Hot" in approximations["trending"]


def test_weekly_catalog_counts_count_episode_genres_and_styles_in_local_calendar_window():
    count = getattr(createporn, "weekly_catalog_counts", None)
    assert callable(count), "Createporn catalog must rank taxonomy by a seven-day episode window"

    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime(2026, 10, 3, 11, 9, tzinfo=ZoneInfo("Europe/Moscow"))
    series_episodes = [
        ({"genres": ["drama", "romance"], "styleName": "Realistic X V4"}, [
            {"renderedAt": "2026-09-27T00:00:00+03:00"},
            {"renderedAt": "2026-10-03T10:00:00+03:00"},
            {"renderedAt": "2026-09-26T23:59:59+03:00"},
        ]),
        ({"genres": ["drama"], "styleName": "Anime"}, [
            {"renderedAt": "2026-10-01T12:00:00+03:00"},
        ]),
    ]

    tags, categories = count(series_episodes, now)

    assert tags == {"Realistic X V4": 2, "Anime": 1}
    assert categories["drama"] == 3
    assert categories["romance"] == 2


def test_episode_ranking_keeps_parent_series_feed_order():
    order = getattr(createporn, "order_episode_groups", None)
    assert callable(order), "episode ranking must preserve the source's parent-series order"

    rows = [
        ({"_id": "series-ranked-first"}, [
            {"_id": "episode-low", "views": 10},
            {"_id": "episode-high", "views": 50},
        ]),
        ({"_id": "series-ranked-second"}, [
            {"_id": "episode-highest", "views": 1000},
        ]),
    ]

    ranked = order(rows, "top_week")

    assert [series["_id"] for series, _ in ranked] == [
        "series-ranked-first", "series-ranked-second",
    ]
    assert [episode["_id"] for episode in ranked[0][1]] == [
        "episode-high", "episode-low",
    ]


def test_episode_ranking_uses_likes_within_top_month_series():
    order = getattr(createporn, "order_episode_groups", None)
    assert callable(order)

    rows = [({"_id": "top1-series"}, [
        {"_id": "less-liked", "likes": 5},
        {"_id": "more-liked", "likes": 25},
    ])]

    ranked = order(rows, "top_month")

    assert [episode["_id"] for episode in ranked[0][1]] == [
        "more-liked", "less-liked",
    ]


def test_legacy_excluded_filter_blocks_matching_episode_tag_or_category():
    match = getattr(createporn, "_matches_value_filters", None)
    assert callable(match)
    video = createporn.parse_episode({
        "_id": "episode-7", "series": "series-9", "paywalled": False, "locked": False,
    }, SERIES)

    assert not match(video, {"excluded": ["fetish"]}, [])
    assert not match(video, {"excluded": ["Realistic X V4"]}, [])


def test_episode_filters_support_and_mode_and_inclusive_date_bounds():
    match = getattr(createporn, "_matches_value_filters", None)
    assert callable(match)
    episode = {
        "_id": "episode-7", "series": "series-9", "renderedAt": "2026-10-02T18:01:00Z",
        "paywalled": False, "locked": False,
    }
    video = createporn.parse_episode(episode, SERIES)

    assert not match(video, {
        "tags": ["Realistic X V4"], "categories": ["drama"], "match_mode": "and",
    }, [])
    assert match(video, {
        "tags": ["Realistic X V4"], "categories": ["fetish"], "match_mode": "and",
        "date_from": "2026-10-01", "date_to": "2026-10-02",
    }, [])
    assert not match(video, {"date_from": "2026-10-03"}, [])
    assert not match(video, {"date_to": "2026-10-01"}, [])


def test_date_preset_bounds_match_the_bot_calendar_windows():
    bounds = getattr(createporn, "date_bounds_for_preset", None)
    assert callable(bounds), "Createporn must honor date_preset when it arrives without expanded bounds"
    from datetime import date

    today = date(2026, 10, 3)

    assert bounds("today", today) == ("2026-10-03", "2026-10-03")
    assert bounds("7d", today) == ("2026-09-26", "2026-10-03")
    assert bounds("30d", today) == ("2026-09-03", "2026-10-03")
    assert bounds("any", today) == ("", "")


def test_episode_matcher_applies_date_preset_without_explicit_bounds():
    match = getattr(createporn, "_matches_value_filters", None)
    assert callable(match)
    from datetime import datetime, timedelta

    today = datetime.now(createporn.LOCAL_TZ).date()
    current = createporn.Video(site="createporn", date=today.isoformat())
    previous = createporn.Video(site="createporn", date=(today - timedelta(days=1)).isoformat())

    assert match(current, {"date_preset": "today"}, [])
    assert not match(previous, {"date_preset": "today"}, [])


def test_date_filter_uses_moscow_calendar_date_for_utc_episode_timestamp():
    match = getattr(createporn, "_matches_value_filters", None)
    bounds = getattr(createporn, "date_bounds_for_preset", None)
    assert callable(match) and callable(bounds)
    from datetime import date

    video = createporn.Video(site="createporn", date="2026-10-02T21:30:00Z")
    start, end = bounds("today", date(2026, 10, 3))

    assert match(video, {"date_from": start, "date_to": end}, [])


def test_failed_episode_requests_do_not_discard_successful_series():
    keep_successes = getattr(createporn, "discard_failed_episode_groups", None)
    assert callable(keep_successes), "a failed episode list must not abort successful series results"
    first = ({"_id": "series-1"}, [{"_id": "episode-1"}])
    second = ({"_id": "series-2"}, [{"_id": "episode-2"}])

    rows, failures = keep_successes([first, RuntimeError("temporary API error"), second])

    assert rows == [first, second]
    assert failures == 1
