import asyncio

import pytest

from parsers.civitai_red import (
    API_URL,
    CATEGORY_IDS,
    CivitaiRedParser,
    build_params,
    is_usable,
    has_browsing_level,
    parse_item,
    parse_tag_payload,
)


RAW = {
    "id": 144187140,
    "url": "https://image.civitai.com/test/video.mp4",
    "type": "video",
    "nsfwLevel": "Mature",
    "browsingLevel": 4,
    "createdAt": "2026-10-05T17:33:00.000Z",
    "width": 1280,
    "height": 720,
    "stats": {"likeCount": 12},
    "meta": {"prompt": "A mature video"},
}


class _Response:
    def __init__(self, body=None, status=200, headers=None):
        self._body = body or {}
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.replies.pop(0)


def _tag_response(items):
    return {
        "result": {"data": {"json": {
            "items": items, "currentPage": 1, "pageSize": 200,
            "totalItems": 0, "totalPages": 1,
        }}}
    }


def _image_response(items, cursor=""):
    return _Response({"items": items, "metadata": {"nextCursor": cursor}})


def test_parse_item_keeps_direct_video_and_available_metadata_only():
    video = parse_item(RAW, tags=["nude"], categories=["ANIME"])

    assert video.site == "civitai_red"
    assert video.file_url == RAW["url"]
    assert video.page_url == "https://civitai.red/images/144187140"
    assert video.tags == ["nude"]
    assert video.categories == ["ANIME"]
    assert video.likes == 12
    assert (video.width, video.height) == (1280, 720)
    assert video.tag_metadata_available is False
    assert video.likes_metadata_available is True


def test_parse_item_uses_the_api_thumbnail_instead_of_the_generic_og_card():
    thumbnail = "https://image.civitai.com/thumbs/record-1.jpeg"
    video = parse_item(dict(RAW, thumbnail={"url": thumbnail, "width": 640, "height": 336}))

    assert video.preview_url == thumbnail


def test_only_adult_video_records_are_usable():
    assert is_usable(RAW) is True
    assert is_usable(dict(RAW, type="image")) is False
    assert is_usable(dict(RAW, nsfwLevel="None", browsingLevel=1)) is False
    assert is_usable(dict(RAW, nsfwLevel="Blocked")) is False
    assert is_usable(dict(RAW, url="")) is False


def test_build_params_maps_weekly_order_and_category_id():
    params = build_params({"order": "top_week"}, tag_ids=[4], cursor="c1", limit=100)

    assert params == {
        "limit": 30,
        "sort": "Most Reactions",
        "period": "Week",
        "type": "video",
        "browsingLevel": 16,
        "tags": "4",
        "cursor": "c1",
    }
    assert len(CATEGORY_IDS) == 22
    assert CATEGORY_IDS["ANIME"] == 4


def test_build_params_restricts_results_to_xxx_rating():
    assert build_params({"order": "new"})["browsingLevel"] == 16


def test_xxx_level_check_accepts_composite_bitmask_values():
    assert has_browsing_level({"browsingLevel": 48}, 16) is True
    assert has_browsing_level({"browsingLevel": 4}, 16) is False


def test_all_bot_sort_modes_map_to_verified_or_disclosed_api_modes():
    assert build_params({"order": "new"})["sort"] == "Newest"
    assert build_params({"order": "top_day"})["period"] == "Day"
    assert build_params({"order": "top_week"})["period"] == "Week"
    assert build_params({"order": "top_month"})["period"] == "Month"
    assert build_params({"order": "hottest"})["period"] == "Day"
    assert build_params({"order": "trending"})["period"] == "Week"
    assert build_params({"order": "most_liked"})["sort"] == "Most Reactions"
    assert CivitaiRedParser.capabilities["approximate_orders"] == {
        "hottest": "Most Reactions за день",
        "trending": "Most Reactions за неделю",
        "most_liked": "Most Reactions; сортировка не только по лайкам",
    }


def test_parse_tag_payload_reads_red_trpc_shape():
    tags = parse_tag_payload(_tag_response([
        {"id": 304, "name": "nude", "isCategory": False},
    ]))

    assert tags == [{"id": 304, "name": "nude", "isCategory": False}]


def test_search_queries_category_and_checks_permanent_loli_block():
    client = _Client([
        _image_response([RAW], cursor="next-main"),
        _Response(_tag_response([{"id": 900, "name": "loli girl", "isCategory": False}])),
        _Response(_tag_response([])),
        _Response(_tag_response([])),
        _image_response([]),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)

    result = asyncio.run(parser.search([], {"categories": ["ANIME"], "order": "top_week"}))

    assert len(result.videos) == 1
    assert result.videos[0].categories == ["ANIME"]
    assert result.videos[0].page_url == "https://civitai.red/images/144187140"
    assert result.videos[0].tag_metadata_available is False
    assert result.next_cursor == "next-main"
    image_calls = [call for call in client.calls if call[1] == API_URL]
    assert [call[2]["params"]["tags"] for call in image_calls] == ["4", "900"]
    assert all(call[2]["params"]["browsingLevel"] == 16 for call in image_calls)


def test_search_honors_candidate_limit():
    other = dict(RAW, id=10, url="https://image.civitai.com/test/10.mp4")
    client = _Client([
        _image_response([RAW, other]),
        _Response(_tag_response([{"id": 900, "name": "loli girl", "isCategory": False}])),
        _Response(_tag_response([])),
        _Response(_tag_response([])),
        _image_response([]),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)

    result = asyncio.run(parser.search([], {"order": "new", "limit": 1}))

    assert len(result.videos) == 1
    main_request = next(call for call in client.calls
                        if call[1] == API_URL and call[2]["params"].get("tags") is None)
    assert main_request[2]["params"]["limit"] == 1


def test_search_drops_a_candidate_found_by_loli_tag_query():
    blocked = dict(RAW, id=8, url="https://image.civitai.com/test/loli.mp4")
    client = _Client([
        _image_response([blocked]),
        _Response(_tag_response([{"id": 900, "name": "loli girl", "isCategory": False}])),
        _Response(_tag_response([])),
        _Response(_tag_response([])),
        _image_response([blocked]),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)

    result = asyncio.run(parser.search([], {"order": "new"}))

    assert result.videos == []
    assert result.next_cursor == ""


def test_tag_search_resolves_a_name_to_api_id_and_labels_the_match():
    client = _Client([
        _Response(_tag_response([{"id": 304, "name": "nude", "isCategory": False}])),
        _image_response([RAW]),
        _Response(_tag_response([{"id": 900, "name": "loli girl", "isCategory": False}])),
        _Response(_tag_response([])),
        _Response(_tag_response([])),
        _image_response([]),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)

    result = asyncio.run(parser.search([], {"tags": ["nude"], "order": "new"}))

    assert [video.tags for video in result.videos] == [["nude"]]
    assert [call[2]["params"]["tags"] for call in client.calls
            if call[1] == API_URL] == ["304", "900"]


def test_search_fails_closed_when_loli_tag_catalog_is_unavailable():
    client = _Client([
        _image_response([RAW]),
        _Response(_tag_response([])),
        _Response(_tag_response([])),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)

    result = asyncio.run(parser.search([], {"order": "new"}))

    assert result.videos == []
    assert "permanent loli tag block" in result.skip_reason


def test_loli_tag_catalog_collects_ids_until_two_pages_add_no_new_ids():
    client = _Client([
        _Response(_tag_response([
            {"id": 900, "name": "loli girl"},
            {"id": 901, "name": "loli pose"},
        ])),
        _Response(_tag_response([{"id": 902, "name": "loli variant"}])),
        _Response(_tag_response([{"id": 900, "name": "loli girl"}])),
        _Response(_tag_response([{"id": 901, "name": "loli pose"}])),
    ])
    parser = CivitaiRedParser(token="")

    ids = asyncio.run(parser._loli_tag_ids(client))

    assert ids == [900, 901, 902]
    pages = [call[2]["json"]["json"]["page"] for call in client.calls]
    assert pages == [1, 2, 3, 4]


def test_loli_tag_catalog_fails_closed_when_page_limit_is_reached(monkeypatch):
    import parsers.civitai_red as civitai_red

    monkeypatch.setattr(civitai_red, "MAX_LOLI_TAG_PAGES", 3)
    client = _Client([
        _Response(_tag_response([{"id": 900, "name": "loli one"}])),
        _Response(_tag_response([{"id": 901, "name": "loli two"}])),
        _Response(_tag_response([{"id": 902, "name": "loli three"}])),
    ])
    parser = CivitaiRedParser(token="")

    with pytest.raises(RuntimeError, match="pagination limit"):
        asyncio.run(parser._loli_tag_ids(client))


def test_loli_tag_catalog_fails_closed_when_api_repeats_a_page():
    repeated = _tag_response([{"id": 900, "name": "loli girl"}])
    client = _Client([
        _Response(repeated),
        _Response(repeated),
    ])
    parser = CivitaiRedParser(token="")

    with pytest.raises(RuntimeError, match="repeated page"):
        asyncio.run(parser._loli_tag_ids(client))


def test_search_skips_when_disabled_tags_cannot_be_checked():
    parser = CivitaiRedParser(token="")

    result = asyncio.run(parser.search([], {"excluded_tags": ["loli"]}))

    assert result.videos == []
    assert "tag metadata unavailable" in result.skip_reason


def test_request_retries_transient_status_with_retry_after_and_jitter(monkeypatch):
    client = _Client([
        _Response(status=503, headers={"Retry-After": "2"}),
        _Response({"items": []}),
    ])
    parser = CivitaiRedParser(token="")
    delays = []

    async def record_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(parser, "_sleep", record_sleep)
    monkeypatch.setattr("parsers.civitai_red.random.uniform", lambda low, high: high)

    result = asyncio.run(parser._request_json(client, "GET", API_URL))

    assert result == {"items": []}
    assert len(client.calls) == 2
    assert len(delays) == 2
    assert 2.0 <= delays[0] <= 2.5
    assert 0.05 <= delays[1] <= 0.55


def test_tag_catalog_marks_unavailable_video_counts_as_unknown(monkeypatch):
    import parsers.civitai_red as civitai_red

    client = _Client([
        _Response(_tag_response([{"id": 304, "name": "nude", "isCategory": False}])),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)
    monkeypatch.setattr(civitai_red, "TAG_SEEDS", ["n"])

    result = asyncio.run(parser.fetch_catalog_tags())

    assert result == [("nude", None, 0)]


def test_category_catalog_counts_unique_weekly_adult_videos(monkeypatch):
    import parsers.civitai_red as civitai_red

    second = dict(RAW, id=9, url="https://image.civitai.com/test/9.mp4")
    client = _Client([
        _image_response([RAW, RAW], cursor="next"),
        _image_response([RAW, second]),
    ])
    parser = CivitaiRedParser(token="")
    parser._client = lambda: _NullContext(client)
    monkeypatch.setattr(civitai_red, "CATEGORY_IDS", {"ANIME": 4})

    result = asyncio.run(parser.fetch_catalog_categories())

    assert result == [("ANIME", 2, 0)]
    params = client.calls[0][2]["params"]
    assert params["period"] == "Week"
    assert params["tags"] == "4"
    assert params["limit"] == civitai_red.CATALOG_PAGE_SIZE
    assert client.calls[1][2]["params"]["cursor"] == "next"


def test_loli_block_fails_closed_on_full_page_without_cursor():
    rows = [dict(RAW, id=index + 1) for index in range(100)]
    client = _Client([_image_response(rows)])
    parser = CivitaiRedParser(token="")

    with pytest.raises(RuntimeError, match="may be truncated"):
        asyncio.run(parser._blocked_video_ids(client, {"order": "new"}, [900]))


class _NullContext:
    def __init__(self, client):
        self.client = client

    async def __aenter__(self):
        return self.client

    async def __aexit__(self, *exc):
        return False
