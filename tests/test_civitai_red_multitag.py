import asyncio
import json
from pathlib import Path

import httpx

from parsers.civitai_red import CivitaiRedParser


SAMPLE = json.loads((Path(__file__).resolve().parents[1] /
    "tests/fixtures/civitai_red_multitag.json").read_text(encoding="utf-8"))[0]["items"][0]


def parser_with_pages(pages):
    calls = []
    def response(request):
        if request.method == "POST":
            payload = json.loads(request.content)["json"]
            rows = ([{"id": 999, "name": "loli"}]
                    if payload["query"] == "loli" and payload["page"] == 1 else [])
            return httpx.Response(200, json={"result": {"data": {"json": {"items": rows}}}})
        tag = request.url.params.get("tags")
        if tag == "999":
            return httpx.Response(200, json={"items": [], "metadata": {}})
        calls.append(dict(request.url.params))
        ids, cursor = pages.get((tag, request.url.params.get("cursor", "")), ([], ""))
        limit = int(request.url.params["limit"])
        return httpx.Response(200, json={"items": [
            {**SAMPLE, "id": i, "url": f"https://example.org/{i}.mp4"}
            for i in ids[:limit]], "metadata": {"nextCursor": cursor}})
    parser = CivitaiRedParser()
    parser._tag_cache = {"makeup": 2193, "kneeling": 3571}
    parser._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(response))
    async def no_delay(seconds):
        pass
    parser._sleep = no_delay
    return parser, calls


def test_or_keeps_both_streams_and_deduplicates_common_video():
    parser, calls = parser_with_pages({("2193", ""): ([1, 2], "m1"),
                                      ("3571", ""): ([2, 3], "k1")})
    result = asyncio.run(parser.search(["makeup", "kneeling"], {"order": "new"}, ""))
    assert {v.page_url.rsplit("/", 1)[1] for v in result.videos} == {"1", "2", "3"}
    common = next(v for v in result.videos if v.page_url.endswith("/2"))
    assert set(common.tags) == {"makeup", "kneeling"}
    cursor = json.loads(result.next_cursor)
    assert cursor["streams"]["2193"]["cursor"] == "m1"
    assert cursor["streams"]["3571"]["cursor"] == "k1"
    assert sum(int(call["limit"]) for call in calls) <= 30


def test_empty_page_with_cursor_keeps_stream_alive_and_done_stream_is_not_requested():
    parser, calls = parser_with_pages({("2193", ""): ([], "m1"),
                                      ("3571", ""): ([3], ""),
                                      ("2193", "m1"): ([4], "")})
    first = asyncio.run(parser.search(["makeup", "kneeling"], {"order": "new"}, ""))
    second = asyncio.run(parser.search(["makeup", "kneeling"], {"order": "new"}, first.next_cursor))
    assert [v.page_url.rsplit("/", 1)[1] for v in second.videos] == ["4"]
    assert second.next_cursor == ""
    assert [c["tags"] for c in calls] == ["2193", "3571", "2193"]


def test_more_than_thirty_selected_tags_rotates_unrequested_streams():
    parser, calls = parser_with_pages({})
    parser._tag_cache.update({f"tag{i}": i+10000 for i in range(31)})
    tags = [f"tag{i}" for i in range(31)]
    result = asyncio.run(parser.search(tags, {"order": "new"}, ""))
    assert len(calls) == 30
    assert sum(int(c["limit"]) for c in calls) == 30
    asyncio.run(parser.search(tags, {"order": "new"}, result.next_cursor))
    assert calls[-1]["tags"] == "10030"


def test_cursor_cannot_continue_with_other_tags_or_sort():
    parser, calls = parser_with_pages({("2193", ""): ([1], "m1"),
                                      ("3571", ""): ([2], "k1")})
    first = asyncio.run(parser.search(["makeup", "kneeling"], {"order": "new"}, ""))
    before = len(calls)
    result = asyncio.run(parser.search(["makeup", "kneeling"], {"order": "top_week"}, first.next_cursor))
    assert result.skip_reason
    assert len(calls) == before
