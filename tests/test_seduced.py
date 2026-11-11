from parsers.seduced import (CATEGORIES, SeducedParser, _after_cursor, _matches,
                             derive_tags, object_id_date, parse_compilation,
                             parse_generation)
from parsers.base import Video


def test_object_id_date_decodes_creation_time():
    # The leading 4 bytes of a Mongo ObjectId are a unix timestamp.
    assert object_id_date("6abf6c8a1e00fbec92787173") == "2026-10-02"


def test_object_id_date_rejects_non_object_ids():
    assert object_id_date("") == ""
    assert object_id_date("not-an-id") == ""
    assert object_id_date("6abf6c8a1e00fbec") == ""


def test_derive_tags_matches_prompt_vocabulary():
    assert derive_tags("a woman performing oral sex, cum on her face") == [
        "ai-cumshot"]
    assert "ai-bbc-porn" in derive_tags("bbc interracial scene with a black man")
    assert derive_tags("a calm landscape at sunset") == []


def test_derive_tags_deduplicates_slugs():
    tags = derive_tags("cumshot cum finish")
    assert tags.count("ai-cumshot") == 1


def test_parse_generation_maps_direct_video_fields():
    v = parse_generation({
        "_id": "6abf6c8a1e00fbec92787173",
        "prompt_original": "A woman spitting on a man's penis",
        "model": "Animate V4.2 (+Audio)",
        "media_url": "https://media.seduced.com/abc/xyz.mp4",
        "likesCount": 7,
        "type": "IMG2VID",
    })
    assert v.site == "seduced"
    assert v.file_url == "https://media.seduced.com/abc/xyz.mp4"
    assert v.page_url == "https://www.seduced.com/gen/6abf6c8a1e00fbec92787173"
    assert v.likes == 7
    assert v.date == "2026-10-02"


def test_parse_generation_drops_non_video_media():
    v = parse_generation({"_id": "6abf6c8a1e00fbec92787173",
                          "media_url": "https://media.seduced.com/abc/a.jpg"})
    assert v.file_url == ""


def test_parse_generation_survives_empty_item():
    assert parse_generation({}).site == "seduced"
    assert parse_generation(None).file_url == ""


def test_parse_compilation_joins_relative_href():
    v = parse_compilation({"id": "69e4dd6c751261f1b247f759",
                           "url": "https://media.seduced.com/u/c.mp4",
                           "poster": "https://media.seduced.com/u/t.jpg",
                           "href": "/gen/69e4dd6c751261f1b247f759"})
    assert v.page_url == "https://www.seduced.com/gen/69e4dd6c751261f1b247f759"
    assert v.preview_url.endswith("t.jpg")


def test_cursor_walks_backwards_through_the_feed():
    vids = [Video(site="seduced", file_url="a.mp4",
                  page_url="https://www.seduced.com/gen/6abf6c8a1e00fbec92787173"),
            Video(site="seduced", file_url="b.mp4",
                  page_url="https://www.seduced.com/gen/6abd938cb1f6609fa88a7f76")]
    assert _after_cursor(vids, "") == vids
    assert _after_cursor(vids, "6abf6c8a1e00fbec92787173") == vids[1:]


def test_matches_or_and_modes():
    v = Video(site="seduced", tags=["ai-anal", "ai-cumshot"])
    assert _matches(v, ["ai-anal"], "or")
    assert not _matches(v, ["ai-anal", "ai-milf"], "and")
    assert _matches(v, ["ai-anal", "ai-cumshot"], "and")
    assert _matches(v, [], "or")


def test_matches_ignores_separator_style():
    v = Video(site="seduced", tags=["ai-bbc-porn"])
    assert _matches(v, ["BBC"], "or")
    assert _matches(v, ["ai bbc porn"], "or")
    assert not _matches(v, ["ai-milf"], "or")


def test_catalog_categories_are_unique():
    assert len(CATEGORIES) == len(set(CATEGORIES))
    assert all(c and c == c.lower() for c in CATEGORIES)


def test_discover_params_force_video_only():
    # image=false is the only thing that keeps TXT2IMG (.webp) rows out of the feed.
    p = SeducedParser(cookies={"__Secure-next-auth.session-token": "x"})._discover_params({}, "")
    assert p["image"] == "false" and p["video"] == "true"
    assert p["pagination"] == "cursor" and p["pageParam"] == "0"


def test_discover_params_map_order_to_section():
    mk = lambda o: SeducedParser(cookies={})._discover_params({"order": o}, "")
    assert mk("score")["section"] == "hot"
    assert mk("recent")["section"] == "new"
    assert mk("upvotes")["section"] == "liked"


def test_discover_params_send_query_for_and_or_modes():
    mk = lambda tags, mode: SeducedParser(cookies={})._discover_params(
        {"tags": tags, "match_mode": mode}, "")["query"]
    assert mk(["milf", "anal"], "or") == "milf, anal"
    assert mk(["milf", "anal"], "and") == "milf anal"
    assert mk([], "or") == ""


def test_parser_detects_authenticated_session():
    assert SeducedParser(cookies={"__Secure-next-auth.session-token": "x"}).authenticated
    assert not SeducedParser(cookies={}).authenticated


def test_cursor_capability_is_false_because_discover_cannot_paginate():
    # pageParam 0/1/2 return the same ten rows and 3+ return none.
    assert SeducedParser.capabilities["cursor"] is False


def test_current_bot_modes_use_verified_seduced_sections_and_periods():
    parser = SeducedParser(cookies={})
    expected = {
        "new": ("new", None),
        "top_day": ("liked", "week"),  # closest accepted window; day returned HTTP 400
        "top_week": ("liked", "week"),
        "top_month": ("liked", "month"),
        "hottest": ("hot", None),
        "most_liked": ("liked", "all-time"),
        "trending": ("hot", None),
    }
    for order, (section, period) in expected.items():
        params = parser._discover_params({"order": order}, "")
        assert params["section"] == section
        assert params.get("period") == period
    assert "top_day" in parser.capabilities["approximate_orders"]


def test_unavailable_category_likes_and_weekly_counts_are_not_advertised():
    import asyncio

    parser = SeducedParser(cookies={})
    assert parser.capabilities["categories"] is False
    assert parser.capabilities["min_likes"] is False
    assert asyncio.run(parser.fetch_catalog_tags()) == []


def test_public_feed_yields_all_available_candidates_up_to_requested_limit(monkeypatch):
    import asyncio
    import httpx

    feed = [
        {"_id": f"{0x6ABF0000 + i:08x}{i:016x}",
         "media_url": f"https://media.seduced.com/feed/{i}.mp4",
         "prompt_original": "adult video", "type": "IMG2VID"}
        for i in range(10)
    ]
    compilations = [
        {"id": f"{0x69E40000 + i:08x}{i:016x}",
         "url": f"https://media.seduced.com/compilation/{i}.mp4",
         "href": f"/gen/{0x69E40000 + i:08x}{i:016x}"}
        for i in range(4)
    ]

    async def handler(request):
        if request.url.path == "/api/generations/feed":
            return httpx.Response(200, json=feed)
        if request.url.path == "/api/landing/compilation-preview":
            return httpx.Response(200, json=compilations)
        return httpx.Response(404)

    parser = SeducedParser(cookies={})
    monkeypatch.setattr(parser, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))
    result = asyncio.run(parser.search([], {"limit": 30}, ""))
    assert len(result.videos) == 14
    assert len({video.file_url for video in result.videos}) == 14
    assert result.next_cursor == ""
    assert len(asyncio.run(parser.search([], {"limit": 6}, "")).videos) == 6


def test_authenticated_search_unions_single_tag_queries_and_exposes_matching_labels(monkeypatch):
    import asyncio
    import httpx
    from services.search_pipeline import filter_candidates

    rows_by_query = {
        "anal": [{"_id": "6abf6c8a1e00fbec92787173",
                  "media_url": "https://media.seduced.com/video/anal.mp4",
                  "prompt_original": "adult anal scene", "type": "IMG2VID"}],
        "milf": [{"_id": "6abf6c8a1e00fbec92787174",
                  "media_url": "https://media.seduced.com/video/milf.mp4",
                  "prompt_original": "adult milf scene", "type": "IMG2VID"}],
    }

    async def handler(request):
        return httpx.Response(200, json=rows_by_query.get(request.url.params.get("query"), []))

    parser = SeducedParser(cookies={"__Secure-next-auth.session-token": "test"})
    monkeypatch.setattr(parser, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))
    filters = {"tags": ["anal", "milf"], "match_mode": "or", "order": "new", "limit": 30}
    result = asyncio.run(parser.search(["anal", "milf"], filters, ""))
    assert {video.file_url for video in result.videos} == {
        "https://media.seduced.com/video/anal.mp4",
        "https://media.seduced.com/video/milf.mp4",
    }
    assert all(video.tag_metadata_available is False for video in result.videos)
    selected, reason = filter_candidates(result.videos, filters)
    assert reason == ""
    assert len(selected) == 2


def test_derive_tags_does_not_match_words_inside_unrelated_words():
    assert "ai-gay-porn" not in derive_tags("adult female portrait")
    assert "ai-cumshot" not in derive_tags("circumstances in a landscape")
