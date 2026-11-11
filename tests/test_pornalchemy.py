from datetime import date
from pathlib import Path

from bot.wizard import ALL_SOURCES, PARSERS
from parsers.pornalchemy import (
    PornAlchemyParser,
    catalog_tags_from_html,
    catalog_tags_from_records,
    parse_catalog,
)


FIXTURE = Path(__file__).parent / "fixtures" / "pornalchemy_generate.html"


def _catalog_html():
    return FIXTURE.read_text(encoding="utf-8")


def test_parse_catalog_maps_public_mp4_templates_and_tags():
    videos = parse_catalog(_catalog_html())
    posing_nude = next(video for video in videos if video.page_url.endswith("/posing-nude"))

    assert len(videos) == 58
    assert posing_nude.site == "pornalchemy"
    assert posing_nude.title == "Posing Nude"
    assert posing_nude.file_url == "https://porn-alchemy.b-cdn.net/templates/videos/posing-nude.mp4"
    assert posing_nude.preview_url.startswith("https://porn-alchemy.b-cdn.net/templates/images/")
    assert posing_nude.tags == ["Ass", "Pussy", "Tits", "Undress"]
    assert posing_nude.categories == []
    assert posing_nude.date == "2026-06-24"
    assert posing_nude.likes == 0
    assert posing_nude.width is None and posing_nude.height is None
    assert posing_nude.tag_metadata_available is True


def test_native_new_sort_is_capped_at_14_and_top_rated_uses_clip_popularity():
    html = _catalog_html()
    top_rated = parse_catalog(html, order="top_rated")
    newest = parse_catalog(html, order="new")

    assert len(top_rated) == 58
    assert top_rated[0].page_url.endswith("/posing-nude")
    assert len(newest) == 14
    assert newest[0].page_url.endswith("/pov-they-blow-you")


def test_filters_use_tag_or_and_exclude_blacklisted_values_before_limit():
    videos = parse_catalog(_catalog_html(), filters={
        "tags": ["Anal", "BDSM"],
        "excluded_tags": ["BBC"],
        "categories": [],
        "excluded_categories": [],
        "match_mode": "or",
    }, limit=30)

    assert videos
    assert all(set(video.tags) & {"Anal", "BDSM"} for video in videos)
    assert all("BBC" not in video.tags for video in videos)
    assert any("Anal" in video.tags for video in videos)


def test_weekly_tag_catalog_keeps_zero_counts_and_ranks_by_catalog_population():
    rows = catalog_tags_from_html(_catalog_html(), date(2026, 9, 27), date(2026, 10, 4))
    counts = {tag: count for tag, count, _position in rows}

    assert len(rows) == 18
    assert counts["Anal"] == 0
    assert counts["With Sound"] == 0
    assert rows[0][0] in {"Penetration", "Undress"}


def test_weekly_catalog_includes_new_tags_seen_in_records():
    rows = catalog_tags_from_records([{
        "createdAt": "2026-10-01T10:00:00Z",
        "tags": [{"tag": {"title": "New Tag"}}],
    }], date(2026, 9, 27), date(2026, 10, 4))
    counts = {tag: count for tag, count, _position in rows}

    assert len(rows) == 19
    assert counts["New Tag"] == 1
    assert rows[0][0] == "New Tag"


def test_pornalchemy_is_registered_and_reports_unsupported_filters_and_cursor():
    parser = PARSERS["pornalchemy"]

    assert isinstance(parser, PornAlchemyParser)
    assert "pornalchemy" in ALL_SOURCES
    assert parser.capabilities["categories"] is False
    assert parser.capabilities["min_likes"] is False
    assert parser.capabilities["cursor"] is False
    assert parser.capabilities["approximate_orders"]["top_week"] == (
        "Top Rated (all-time template usage; no week window)"
    )
