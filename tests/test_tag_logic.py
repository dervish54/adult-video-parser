from bot.wizard import parse_tag_message, toggle_exclusion, toggle_mode
from parsers.aibooru import build_tags
from parsers.base import Video
from services.validator import filter_excluded


def test_toggle_exclusion_adds_and_removes():
    assert toggle_exclusion([], "milf") == ["milf"]
    assert toggle_exclusion(["milf"], "milf") == []


def test_toggle_mode_switches():
    assert toggle_mode("or") == "and"
    assert toggle_mode("and") == "or"


def test_parse_tag_message_include_exclude_and_mode():
    cat = {"tags": ["bbw", "milf"]}
    included, excluded, mode, rejected = parse_tag_message("+bbw, -milf, and", cat)
    assert included == ["bbw"] and excluded == ["milf"] and mode == "and" and rejected == []


def test_build_tags_and_mode_with_exclusions():
    q = build_tags(["bbw", "milf"], {"match_mode": "and", "excluded": ["teen"]})
    assert "bbw milf" in q and "-teen" in q
    assert " or " not in q


def test_build_tags_or_mode_excludes_in_every_branch():
    q = build_tags(["bbw", "milf"], {"match_mode": "or", "excluded": ["teen"]})
    assert q.count("-teen") == 2 and " or " in q


def test_filter_excluded_drops_matching_tag():
    v_keep = Video(site="a", file_url="https://x/1.mp4", tags=["bbw"])
    v_drop = Video(site="a", file_url="https://x/2.mp4", tags=["bbw", "teen"])
    out = filter_excluded([v_keep, v_drop], ["teen"])
    assert [v.file_url for v in out] == ["https://x/1.mp4"]
