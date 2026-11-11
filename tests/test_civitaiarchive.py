import json
from pathlib import Path

from parsers.civitaiarchive import (CivitaiArchiveParser, build_requests,
                                    parse_model_video, read_page)


FIXTURE = json.loads((Path(__file__).parent / "fixtures" /
                      "civitaiarchive_explicit.json").read_text(encoding="utf-8"))


def test_explicit_video_is_required_and_model_file_is_not_returned():
    video = parse_model_video(FIXTURE["video"])

    assert video is not None
    assert video.file_url.endswith(".mp4")
    assert video.page_url.startswith("https://civitaiarchive.com/models/")
    assert video.tag_metadata_available is True
    assert video.likes_metadata_available is False
    assert video.tags
    assert video.categories
    assert parse_model_video(FIXTURE["nonvideo"]) is None
    assert parse_model_video({**FIXTURE["video"], "is_nsfw": False}) is None


def test_requests_always_force_explicit_and_map_sort_tag_category():
    requests = build_requests(
        ["sex"], {"order": "top_month", "categories": ["LORA"]},
        ["LORA", "Checkpoint"], ["MiniMax H3"],
    )

    assert len(requests) == 2
    assert all(query["rating"] == "explicit" for _, query in requests)
    assert all(path == "trending-models" for path, _ in requests)
    assert {query.get("tags") for _, query in requests} == {"sex", None}
    assert {query.get("type") for _, query in requests} == {"LORA", None}


def test_unsupported_min_likes_does_not_turn_downloads_into_likes():
    parser = CivitaiArchiveParser()

    assert parser.unsupported_reason({"min_likes": 1}) == (
        "CivArchive has download counts but no video like counts")


def test_read_page_extracts_next_data_without_javascript_execution():
    payload = {"props": {"pageProps": {"data": {"results": [FIXTURE["video"]],
                                               "total_hits": 1},
                                         "filterOptions": {"modelTypes": ["LORA"],
                                                           "baseModels": []}}}}
    html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + '</script>'

    page = read_page(html)

    assert page["data"]["results"][0]["id"] == FIXTURE["video"]["id"]
