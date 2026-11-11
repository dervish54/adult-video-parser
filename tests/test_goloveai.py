from parsers.base import Video
from parsers.goloveai import (build_params, candidate_page,
                              parse_character_video, parse_profiles)


def test_api_params_preserve_or_tags_and_require_adult_characters():
    assert build_params(["MILF", "Asian"], {}) == {
        "tags": "milf,asian",
        "minAge": "18",
    }


def test_character_video_maps_profile_metadata_and_public_mp4():
    profile = {
        "id": "f774906d-40ee-432e-a0af-379f9a49eb40",
        "username": "HotlineJess",
        "name": "Jessica",
        "age": 41,
        "category": "main",
        "tags": {"EXPLORE": ["milf", "redhead", "caring", "busty"]},
        "avatar_url": "https://cdn-public.golove.ai/characters/jessica/avatar.avif",
        "video_avatar_url": "https://cdn-public.golove.ai/characters/jessica/video.mp4",
    }

    video = parse_character_video(profile)

    assert video.site == "goloveai"
    assert video.title == "Jessica"
    assert video.file_url == profile["video_avatar_url"]
    assert video.page_url == "https://goloveai.com/chat/@HotlineJess"
    assert video.preview_url == profile["avatar_url"]
    assert video.tags == ["milf", "redhead", "caring", "busty"]
    assert video.categories == []
    assert video.tag_metadata_available is True


def test_profile_without_tag_list_does_not_claim_blacklist_metadata():
    video = parse_character_video({
        "username": "tagless", "name": "Tagless", "age": 25,
        "video_avatar_url": "https://cdn-public.golove.ai/characters/tagless/video.mp4",
    })

    assert video is not None
    assert video.tags == []
    assert video.tag_metadata_available is False


def test_profile_without_public_video_or_confirmed_adult_age_is_skipped():
    assert parse_character_video({
        "username": "still-only", "name": "Still", "age": 25,
        "avatar_url": "https://cdn-public.golove.ai/avatar.avif",
    }) is None
    assert parse_character_video({
        "username": "underage", "name": "Underage", "age": 17,
        "video_avatar_url": "https://cdn-public.golove.ai/video.mp4",
    }) is None
    assert parse_character_video({
        "username": "teen-role", "name": "Teen role", "age": 21,
        "tags": {"EXPLORE": ["Teen"]},
        "video_avatar_url": "https://cdn-public.golove.ai/video.mp4",
    }) is None


def test_profile_video_url_must_be_a_direct_first_party_mp4():
    assert parse_character_video({
        "username": "bad-url", "name": "Bad URL", "age": 30,
        "video_avatar_url": "https://other.example/video.mp4",
    }) is None
    assert parse_character_video({
        "username": "not-mp4", "name": "Not MP4", "age": 30,
        "video_avatar_url": "https://cdn-public.golove.ai/video.webm",
    }) is None


def test_candidate_page_uses_a_local_cursor_over_the_api_list():
    records = [{"id": str(n)} for n in range(45)]

    page, cursor = candidate_page(records, cursor="30", limit=30)

    assert [item["id"] for item in page] == [str(n) for n in range(30, 45)]
    assert cursor == ""


def test_candidate_page_returns_a_cursor_when_api_records_remain():
    records = [{"id": str(n)} for n in range(45)]

    page, cursor = candidate_page(records, cursor="0", limit=30)

    assert len(page) == 30
    assert cursor == "30"


def test_one_failed_profile_does_not_discard_other_video_previews():
    profile = {
        "username": "HotlineJess", "name": "Jessica", "age": 41,
        "video_avatar_url": "https://cdn-public.golove.ai/jessica/video.mp4",
    }

    videos = parse_profiles([RuntimeError("temporary profile error"), profile])

    assert [video.title for video in videos] == ["Jessica"]


def test_profile_mapping_keeps_video_objects_already_returned_by_the_profile_fetcher():
    video = Video(
        site="goloveai",
        file_url="https://cdn-public.golove.ai/characters/jessica/video.mp4",
        page_url="https://goloveai.com/chat/@HotlineJess",
        title="Jessica",
    )

    assert parse_profiles([video]) == [video]
