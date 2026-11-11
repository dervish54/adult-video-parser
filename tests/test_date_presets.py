import datetime

from bot.wizard import apply_date_preset, next_date_preset, parse_filter_message, DATE_PRESETS


def test_today_preset_is_single_day():
    f = apply_date_preset({}, "today")
    today = datetime.date.today().isoformat()
    assert f["date_from"] == today and f["date_to"] == today
    assert f["date_preset"] == "today"


def test_7d_preset_spans_seven_days():
    f = apply_date_preset({}, "7d")
    today = datetime.date.today()
    assert f["date_from"] == (today - datetime.timedelta(days=7)).isoformat()
    assert f["date_to"] == today.isoformat()


def test_30d_preset():
    f = apply_date_preset({}, "30d")
    today = datetime.date.today()
    assert f["date_from"] == (today - datetime.timedelta(days=30)).isoformat()


def test_any_preset_clears_both_dates():
    f = apply_date_preset({"date_from": "2020-01-01", "date_to": "2020-02-01"}, "any")
    assert f["date_from"] == "" and f["date_to"] == "" and f["date_preset"] == "any"


def test_next_preset_cycles_and_wraps():
    assert next_date_preset("today") == "7d"
    assert next_date_preset("7d") == "30d"
    assert next_date_preset("30d") == "any"
    assert next_date_preset("any") == "today"


def test_preset_labels_exist_for_all_presets():
    for p in DATE_PRESETS:
        assert DATE_PRESETS[p] != ""
