from pathlib import Path

from parsers.aibooru import parse_post as parse_aibooru
from parsers.civitai import parse_item as parse_civitai
from parsers.civitai_red import parse_item as parse_civitai_red
from parsers.civitaiarchive import parse_model_video
from parsers.createporn import parse_episode
from parsers.madeporn import MadepornParser
from parsers.ourdream import parse_explore_videos
from parsers.realfakegirls import parse_post as parse_realfakegirls
from parsers.seduced import parse_generation
from parsers.spicygen import parse_video as parse_spicygen
from parsers.stuffer import parse_item as parse_stuffer


def test_civitai_like_count_field_marks_zero_as_known():
    video = parse_civitai({"id": 1, "stats": {"likeCount": 0}})

    assert video.likes == 0
    assert video.likes_metadata_available is True


def test_civitai_red_like_count_field_marks_zero_as_known():
    video = parse_civitai_red({"id": 1, "url": "https://cdn.test/v.mp4",
                               "stats": {"likeCount": 0}})

    assert video.likes == 0
    assert video.likes_metadata_available is True


def test_createporn_episode_exposes_media_likes_and_views_availability():
    video = parse_episode({"_id": "e", "likes": 0, "views": 0}, {"_id": "s"})

    assert video.likes_metadata_available is True
    assert video.views_metadata_available is True


def test_seduced_generation_marks_present_zero_likes_as_known():
    video = parse_generation({"_id": "6abf6c8a1e00fbec92787173", "likesCount": 0})

    assert video.likes_metadata_available is True


def test_spicygen_marks_present_zero_media_likes_as_known():
    video = parse_spicygen({
        "id": "v1", "isNsfw": True, "tags": ["18+"], "likes": 0,
        "secureUrl": "https://cdn.test/v.mp4",
    })

    assert video.likes_metadata_available is True


def test_stuffer_marks_views_only_when_media_field_is_present():
    video = parse_stuffer({"id": 1, "upvotes": 0, "views": 0})

    assert video.likes_metadata_available is True
    assert video.views_metadata_available is True
    assert parse_stuffer({"id": 2}).views_metadata_available is False


def test_madeporn_and_realfakegirls_mark_explicit_media_counts():
    madeporn = MadepornParser.parse_item({"ID": "x", "Likes": 0})
    realfakegirls = parse_realfakegirls({"slug": "x", "upvoteCount": 0})

    assert madeporn.likes_metadata_available is True
    assert realfakegirls.likes_metadata_available is True


def test_aibooru_score_is_explicitly_available_proxy_metric():
    video = parse_aibooru({"id": 1, "score": 0})

    assert video.likes_metadata_available is True


def test_profile_and_model_counts_are_not_video_metrics():
    ourdream = parse_explore_videos(
        (Path(__file__).parent / "fixtures" / "ourdream_explore_shell.html")
        .read_text(encoding="utf-8")
    )
    archive = parse_model_video({
        "is_nsfw": True, "video_url": "https://cdn.test/v.mp4",
        "url": "/models/x", "download_count": 99,
    })

    assert ourdream
    assert all(video.likes_metadata_available is False for video in ourdream)
    assert archive.views == 99
    assert archive.views_metadata_available is False
    assert archive.downloads_metadata_available is False
