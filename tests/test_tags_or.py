from bot.wizard import tag_page
from parsers.aibooru import build_tags


def test_build_tags_uses_or_between_user_tags():
    q = build_tags(["bbw", "milf"], {})
    assert " or " in q
    assert "bbw filetype:mp4,webm" in q
    assert "milf filetype:mp4,webm" in q


def test_build_tags_repeats_score_filter_per_branch():
    q = build_tags(["bbw", "milf"], {"min_likes": 100})
    assert q.count("score:>=100") == 2


def test_tag_page_slices():
    tags = [f"t{i}" for i in range(25)]
    assert tag_page(tags, 0) == tags[:10]
    assert tag_page(tags, 2) == tags[20:]
    assert tag_page(tags, 5) == []
