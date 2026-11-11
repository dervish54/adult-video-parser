import asyncio
from datetime import date

from parsers.civitai import (ORDER_MAP, PERIOD_MAP, CivitaiParser, date_window_days,
                             decode_cursor, encode_cursor, is_usable, merge_pages,
                             parse_item, period_for, within_window)

RAW = {
    "id": 126088598,
    "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/fb43cf75-997b-427b-8838-923e37c0aeab/original=true/fb43cf75-997b-427b-8838-923e37c0aeab.mp4",
    "nsfwLevel": "X",
    "browsingLevel": 16,
    "type": "video",
    "createdAt": "2026-10-01T09:13:37.704Z",
    "postId": 25883911,
    "stats": {"likeCount": 68, "heartCount": 62, "commentCount": 2},
    "meta": {"prompt": "a woman lying on her back, explicit"},
    "username": "Civitaiwolfxx",
}
OTHER = dict(RAW, id=99, url="https://image.civitai.com/x/other.mp4")
# Ids `tag.getAll` really returns, so the stubs below mirror the live lookup.
TAG_IDS = {"anal": 2086, "blowjob": 5183}


def test_parse_item_maps_url_page_preview_and_real_like_count():
    v = parse_item(RAW, ["anal"])
    assert v.site == "civitai"
    assert v.file_url == RAW["url"] and v.file_url.endswith(".mp4")
    assert v.page_url == "https://civitai.com/images/126088598"
    assert v.preview_url == "https://civitai.com/api/og?type=image&id=126088598"
    assert v.likes == 68
    assert v.date == "2026-10-01T09:13:37.704Z"
    assert v.tags == ["anal"]


def test_parse_item_survives_missing_stats_and_meta():
    v = parse_item({"id": 7, "url": "u"})
    assert v.likes == 0 and v.title == "civitai #7" and v.date == ""


def test_blocked_items_are_dropped_even_though_the_url_works():
    # browsingLevel 32 rows come back with a playable URL but are moderated.
    blocked = dict(RAW, nsfwLevel="Blocked", browsingLevel=32)
    assert is_usable(RAW) is True
    assert is_usable(blocked) is False


def test_non_video_rows_are_dropped():
    assert is_usable(dict(RAW, type="image")) is False
    assert is_usable(dict(RAW, url="")) is False


def test_period_map_covers_bot_presets():
    for preset in ("today", "7d", "30d", "any"):
        assert preset in PERIOD_MAP


def test_period_for_picks_the_smallest_bucket_that_covers_the_window():
    assert period_for(0) == "Day"
    assert period_for(6) == "Week"
    assert period_for(29) == "Month"
    assert period_for(365) == "Year"
    assert period_for(None) == "AllTime"


def test_date_window_days_reads_preset_and_explicit_from():
    assert date_window_days({"date_preset": "7d"}) == 6
    assert date_window_days({"date_preset": "any"}) is None
    assert date_window_days({}, today=date(2026, 10, 2)) is None
    assert date_window_days({"date_from": "2026-09-25"}, today=date(2026, 10, 2)) == 7


def test_order_map_uses_server_side_sort_values():
    assert ORDER_MAP["score"] == "Most Reactions"
    assert ORDER_MAP["recent"] == "Newest"
    assert ORDER_MAP["favcount"] == "Most Collected"


def test_within_window_rejects_rows_the_period_bucket_let_through():
    today = date(2026, 10, 2)
    stale = dict(RAW, createdAt="2025-01-01T00:00:00.000Z")
    assert within_window(RAW, 6, today) is True
    assert within_window(stale, 6, today) is False
    assert within_window(stale, None, today) is True
    assert within_window(dict(RAW, createdAt=""), 6, today) is False


def test_merge_pages_or_unions_tags_and_keeps_first_seen_order():
    a = [({"id": 1}, ["anal"]), ({"id": 2}, ["anal"])]
    b = [({"id": 2}, ["blowjob"]), ({"id": 3}, ["blowjob"])]
    merged = merge_pages([a, b], and_mode=False)
    assert [raw["id"] for raw, _ in merged] == [1, 2, 3]
    assert merged[1][1] == ["anal", "blowjob"]


def test_merge_pages_and_keeps_only_videos_every_tag_returned():
    a = [({"id": 1}, ["anal"]), ({"id": 2}, ["anal"])]
    b = [({"id": 2}, ["blowjob"]), ({"id": 3}, ["blowjob"])]
    merged = merge_pages([a, b], and_mode=True)
    assert [raw["id"] for raw, _ in merged] == [2]


def test_merge_pages_and_with_disjoint_tags_is_empty():
    pages = [[({"id": 1}, ["anal"])], [({"id": 2}, ["blowjob"])]]
    assert merge_pages(pages, and_mode=True) == []


def test_cursor_roundtrip_keeps_one_entry_per_tag():
    saved = encode_cursor({"2086": {"c": "100|1770910540469", "s": 0}})
    assert decode_cursor(saved) == {"2086": {"c": "100|1770910540469", "s": 0}}
    assert decode_cursor("") == {}
    assert decode_cursor("garbage") == {}


def test_cursor_still_reads_the_plain_string_form():
    # Sessions written before the skip offset existed must keep working.
    assert decode_cursor(encode_cursor({"2086": "100|1"})) == {"2086": {"c": "100|1", "s": 0}}


class _Resp:
    def __init__(self, body):
        self._body = body
        self.status_code = 200

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


class _StubClient:
    """Stands in for httpx.AsyncClient; records requests, replays fixtures.

    Fixtures are keyed by the tag id sent ("" = unfiltered feed), optionally
    suffixed with the cursor so a paging test can hand out a second page.
    """

    def __init__(self, pages: dict):
        self.pages = pages
        self.calls: list[dict] = []

    async def get(self, url, params=None, **kw):
        params = params or {}
        self.calls.append(params)
        if not url.endswith("/images"):
            return _Resp({})
        key = params.get("tags", "")
        if params.get("cursor"):
            key = f"{key}@{params['cursor']}"
        return _Resp(self.pages.get(key, {"items": []}))


class _NullCtx:
    def __init__(self, client):
        self.client = client

    async def __aenter__(self):
        return self.client

    async def __aexit__(self, *exc):
        return False


def _parser_with(client):
    p = CivitaiParser(token="")
    p._client = lambda: _NullCtx(client)
    p.asked_tags: list = []

    async def ids(_client, tags):
        p.asked_tags.append(list(tags))
        return {i: n for n, i in TAG_IDS.items() if n in tags}

    p._tag_ids = ids
    return p


def _freeze_fixture_week(monkeypatch):
    from datetime import date
    import parsers.civitai as module
    class FixtureDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 10, 5)
    monkeypatch.setattr(module, "date", FixtureDate)


def test_search_sends_browsing_level_minus_one_and_video_type(monkeypatch):
    _freeze_fixture_week(monkeypatch)
    client = _StubClient({"": {"items": [RAW], "metadata": {"nextCursor": "100|1"}}})
    res = asyncio.run(_parser_with(client).search([], {"date_preset": "7d"}))
    sent = client.calls[0]
    assert sent["browsingLevel"] == -1
    assert sent["type"] == "video"
    assert sent["period"] == "Week"
    assert len(res.videos) == 1
    assert decode_cursor(res.next_cursor) == {"": {"c": "100|1", "s": 0}}


def test_new_requests_newest_api_sort():
    client = _StubClient({"": {"items": [RAW]}})
    asyncio.run(_parser_with(client).search([], {"order": "new", "limit": 30}))
    assert client.calls[0]["sort"] == "Newest"


def test_search_returns_thirty_candidates_for_bot_and_preserves_tail():
    rows = [dict(RAW, id=n, url=f"https://image.civitai.com/x/{n}.mp4")
            for n in range(1, 36)]
    client = _StubClient({"": {"items": rows}})
    result = asyncio.run(_parser_with(client).search([], {"order": "new", "limit": 30}))
    assert len(result.videos) == 30
    assert [int(v.page_url.rsplit("/", 1)[-1]) for v in result.videos] == list(range(1, 31))
    assert decode_cursor(result.next_cursor) == {"": {"c": "", "s": 30}}


def test_search_asks_the_api_once_per_tag_and_intersects_for_and_mode():
    client = _StubClient({"2086": {"items": [RAW]}, "5183": {"items": [RAW, OTHER]}})
    res = asyncio.run(_parser_with(client).search(["anal", "blowjob"],
                                                  {"match_mode": "and"}))
    assert {c.get("tags") for c in client.calls} == {"2086", "5183"}
    assert [v.page_url for v in res.videos] == ["https://civitai.com/images/126088598"]


def test_search_merges_pages_for_or_mode_and_unions_matched_tags():
    client = _StubClient({"2086": {"items": [RAW]}, "5183": {"items": [OTHER, RAW]}})
    res = asyncio.run(_parser_with(client).search(["anal", "blowjob"], {}))
    assert len(res.videos) == 2
    assert sorted(res.videos[0].tags) == ["anal", "blowjob"]


def test_search_resumes_each_tag_from_its_own_saved_cursor():
    client = _StubClient({"": {"items": []}, "@100|1": {"items": [OTHER]}})
    saved = encode_cursor({"": {"c": "100|1", "s": 0}})
    res = asyncio.run(_parser_with(client).search([], {}, saved))
    assert client.calls[0]["cursor"] == "100|1"
    assert [v.page_url for v in res.videos] == ["https://civitai.com/images/99"]


def test_search_drops_excluded_tags_before_resolving_them():
    client = _StubClient({"": {"items": [RAW]}})
    parser = _parser_with(client)
    res = asyncio.run(parser.search(["anal"], {"excluded": ["anal"]}))
    assert parser.asked_tags == [[]]
    assert client.calls[0].get("tags") is None
    assert res.videos[0].tags == []


def test_search_applies_min_likes_on_top_of_the_feed():
    quiet = dict(RAW, id=1, stats={"likeCount": 3})
    client = _StubClient({"": {"items": [quiet, RAW]}})
    res = asyncio.run(_parser_with(client).search([], {"min_likes": 50}))
    assert [v.likes for v in res.videos] == [68]


def test_search_walks_past_a_page_the_server_has_no_cursor_for():
    # The API sends no nextCursor when the whole window fits in one page; the
    # tail must still be reachable, so the cursor carries a skip offset.
    tail = [dict(RAW, id=n, url=f"https://image.civitai.com/x/{n}.mp4") for n in range(1, 36)]
    client = _StubClient({"": {"items": tail}})
    parser = _parser_with(client)
    seen = [v.page_url for v in asyncio.run(parser.search([], {})).videos]
    first = decode_cursor(asyncio.run(parser.search([], {})).next_cursor)
    assert seen == [f"https://civitai.com/images/{n}" for n in range(1, 31)]
    assert first == {"": {"c": "", "s": 30}}


def test_search_advances_the_tag_key_when_only_some_of_its_page_was_shown():
    tail = [dict(RAW, id=n, url=f"https://image.civitai.com/x/{n}.mp4") for n in range(1, 36)]
    client = _StubClient({"2086": {"items": tail}})
    res = asyncio.run(_parser_with(client).search(["anal"], {}))
    assert len(res.videos) == 30
    assert decode_cursor(res.next_cursor) == {"2086": {"c": "", "s": 30}}


def test_search_honours_the_date_window_the_bucket_let_through(monkeypatch):
    _freeze_fixture_week(monkeypatch)
    stale = dict(RAW, id=1, createdAt="2020-01-01T00:00:00.000Z")
    client = _StubClient({"": {"items": [stale, RAW]}})
    res = asyncio.run(_parser_with(client).search([], {"date_preset": "7d"}))
    assert [v.date for v in res.videos] == ["2026-10-01T09:13:37.704Z"]
