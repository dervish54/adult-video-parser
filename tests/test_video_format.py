from io import BytesIO

from PIL import Image

from parsers.base import Video
from services.video_format import matches_format, orientation_for_video


def _image_bytes(width, height):
    buffer = BytesIO()
    Image.new("RGB", (width, height), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def test_video_carries_optional_dimensions_and_categories():
    video = Video(
        site="example",
        width=1920,
        height=1080,
        categories=["Anime"],
    )

    assert video.width == 1920
    assert video.height == 1080
    assert video.categories == ["Anime"]


def test_orientation_uses_video_metadata_before_preview():
    video = Video(site="example", width=720, height=1280)

    assert orientation_for_video(video, _image_bytes(1920, 1080)) == "vertical"
    assert matches_format(video, "vertical", _image_bytes(1920, 1080)) is True
    assert matches_format(video, "horizontal", _image_bytes(1920, 1080)) is False


def test_explicit_landscape_flag_takes_precedence_over_dimensions_and_preview():
    video = Video(site="example", is_landscape=False, width=1920, height=1080)

    assert orientation_for_video(video, _image_bytes(1920, 1080)) == "vertical"
    assert matches_format(video, "vertical", _image_bytes(1920, 1080)) is True


def test_orientation_uses_preview_dimensions_when_video_metadata_is_missing():
    video = Video(site="example")

    assert orientation_for_video(video, _image_bytes(1600, 900)) == "horizontal"
    assert matches_format(video, "horizontal", _image_bytes(1600, 900)) is True


def test_unknown_orientation_is_kept_for_specific_format_filter():
    video = Video(site="example")

    assert orientation_for_video(video) == "unknown"
    assert matches_format(video, "vertical") is True
    assert matches_format(video, "horizontal") is True
    assert matches_format(video, "any") is True
