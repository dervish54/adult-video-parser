import json

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from parsers.aibooru import (build_tags, catalog_from_posts, merge_posts,
                             parse_cursor, parse_post, plan_queries)


def test_build_tags_video_only_with_filters():
    q = build_tags(["bbw"], {"min_likes": 100, "date_from": "2024-01-01", "date_to": "2025-01-01"})
    assert "filetype:mp4,webm" in q and "bbw" in q and "score:>=100" in q and "date:2024-01-01..2025-01-01" in q


def test_parse_post_maps_urls():
    post = json.loads(open("tests/fixtures/aibooru_sample.json", encoding="utf-8").read())[0]
    v = parse_post(post)
    assert v.file_url.startswith("https://cdn.aibooru.download/")
    assert v.page_url == f"https://aibooru.ovh/posts/{post['id']}"


def test_plan_queries_covers_all_or_tags_without_exceeding_site_limit():
    selected = [f"tag_{i}" for i in range(10)]
    queries = plan_queries(selected, {"tags": selected, "excluded_tags": ["blocked"],
                                      "order": "new", "limit": 30})
    assert len(queries) == 4
    assert all(query.count(" or ") <= 2 for query in queries)
    assert all("-blocked" not in query for query in queries)
    assert all(any(tag in query for query in queries) for tag in selected)


def test_top_week_query_uses_broad_api_range_for_moscow_window():
    now = datetime(2026, 10, 3, 12, tzinfo=ZoneInfo("Europe/Moscow"))
    query = build_tags([], {"order": "top_week"}, now=now)
    assert "order:score" in query
    assert "date:2026-09-26..2026-10-04" in query


def test_parse_post_exposes_complete_metadata():
    video = parse_post({"id": 7, "file_url": "https://cdn.test/7.mp4",
                        "preview_file_url": "https://cdn.test/7.jpg",
                        "tag_string": "mature_female nude", "score": 4,
                        "image_width": 720, "image_height": 1280,
                        "created_at": "2026-10-03T10:00:00Z"})
    assert (video.width, video.height) == (720, 1280)
    assert video.tag_metadata_available is True
    assert video.likes_metadata_available is True


def test_cursor_and_merge_keep_unconsumed_candidates_on_same_api_page():
    assert parse_cursor("") == (1, 0)
    assert parse_cursor("2:17") == (2, 17)
    rows = [[{"id": 1, "score": 2}, {"id": 2, "score": 5}],
            [{"id": 2, "score": 5}, {"id": 3, "score": 3}]]
    merged = merge_posts(rows, "top_week")
    assert [row["id"] for row in merged] == [2, 3, 1]


def test_catalog_from_posts_counts_only_moscow_week_and_retains_zero_tags():
    posts = [
        {"id": 1, "created_at": "2026-09-26T21:30:00Z", "tag_string": "alpha beta"},
        {"id": 2, "created_at": "2026-10-02T21:30:00Z", "tag_string": "alpha"},
        {"id": 3, "created_at": "2026-09-26T19:30:00Z", "tag_string": "old_only"},
    ]
    now = datetime(2026, 10, 3, 12, tzinfo=ZoneInfo("Europe/Moscow"))
    catalog = catalog_from_posts(posts, now=now)
    assert {tag: count for tag, count, _ in catalog} == {
        "alpha": 2, "beta": 1, "old_only": 0,
    }
