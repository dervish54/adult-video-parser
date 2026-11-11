from parsers.base import Video
from services.validator import is_valid


def test_rejects_empty_url():
    assert is_valid(Video(site="a", file_url="", page_url="https://x/1", title="t")) is False


def test_accepts_card_only():
    assert is_valid(Video(site="a", file_url="", page_url="https://x/posts/1", title="t", preview_url="https://x/p.jpg")) is True
