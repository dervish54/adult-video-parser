from bot.wizard import parse_filter_message, toggle_selection


def test_toggle_adds_and_removes():
    assert toggle_selection([], "bbw") == ["bbw"]
    assert toggle_selection(["bbw"], "bbw") == []
    assert toggle_selection(["bbw"], "milf") == ["bbw", "milf"]


def test_parse_filter_message_full():
    upd, errors = parse_filter_message("source:aibooru, min_likes:50, date_from:2024-01-01, order:favcount")
    assert errors == []
    assert upd["sources"] == ["aibooru"]
    assert upd["min_likes"] == 50
    assert upd["date_from"] == "2024-01-01"
    assert upd["order"] == "favcount"


def test_parse_filter_message_date_shortcut():
    upd, errors = parse_filter_message("date:7d")
    assert errors == [] and upd["date_preset"] == "7d"


def test_parse_filter_message_rejects_unknown():
    upd, errors = parse_filter_message("source:nope, foo:1")
    assert upd == {}
    assert "nope" in errors[0] and "foo" in errors[1]


def test_parse_filter_message_bad_number():
    upd, errors = parse_filter_message("min_likes:abc")
    assert upd == {} and len(errors) == 1
