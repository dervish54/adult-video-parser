from services.search_preferences import (build_search_filters, build_tag_search_filters,
                                         matches_values)


def test_civitai_excluded_from_normal_search_until_explicitly_enabled():
    default = build_search_filters({}, ["aibooru", "civitai"], {}, "new")
    enabled = build_search_filters(
        {"enabled_sources": ["civitai"]}, ["aibooru", "civitai"], {}, "new")
    assert default["sources"] == ["aibooru"]
    assert enabled["sources"] == ["aibooru", "civitai"]


def test_normal_sort_uses_only_blacklists_not_positive_tags_or_categories(tmp_path):
    filters = build_search_filters(
        {
            "disabled_sources": ["civitai"],
            "disabled_tags": ["teen"],
            "disabled_categories": ["sfw"],
            "format": "vertical",
            "min_likes": 10,
        },
        sources=["aibooru", "civitai", "new-source"],
        catalog={"tags": ["MILF", "Teen", "Asian"], "categories": ["Anime", "SFW"]},
        order="top_week",
    )

    assert filters["sources"] == ["aibooru", "new-source"]
    assert filters["tags"] == []
    assert filters["categories"] == []
    assert filters["excluded_tags"] == ["teen"]
    assert filters["excluded_categories"] == ["sfw"]
    assert filters["match_mode"] == "or"
    assert filters["format"] == "vertical"
    assert filters["min_likes"] == 10
    assert filters["limit"] == 30
    assert filters["order"] == "top_week"


def test_focused_search_allows_disabled_value_once_without_unblocking_it():
    filters = build_search_filters(
        {"disabled_tags": ["teen"], "disabled_categories": ["anime"]},
        sources=["aibooru"],
        catalog={"tags": ["Teen", "MILF"], "categories": ["Anime"]},
        order="new",
        focused={"kind": "tags", "value": "Teen"},
    )

    assert filters["tags"] == ["Teen"]
    assert filters["categories"] == []
    assert filters["excluded_tags"] == []
    assert filters["excluded_categories"] == ["anime"]
    assert filters["focused"] == {"kind": "tags", "value": "Teen"}


def test_matching_is_or_then_blacklist_wins():
    filters = {
        "tags": ["MILF"],
        "categories": ["Anime"],
        "excluded_tags": ["Teen"],
        "excluded_categories": ["SFW"],
    }

    assert matches_values(["Other"], ["Anime"], filters) is True
    assert matches_values(["MILF"], ["Realistic"], filters) is True
    assert matches_values(["Other"], ["Realistic"], filters) is False
    assert matches_values(["MILF", "Teen"], [], filters) is False
    assert matches_values([], ["Anime", "SFW"], filters) is False


def test_blacklist_only_search_accepts_unblocked_values():
    filters = build_search_filters(
        {"disabled_tags": ["MILF"], "disabled_categories": ["Anime"]},
        sources=["aibooru"],
        catalog={"tags": ["MILF"], "categories": ["Anime"]},
        order="new",
    )

    assert filters["tags"] == []
    assert filters["categories"] == []
    assert matches_values(["Other"], ["Realistic"], filters) is True
    assert matches_values(["MILF"], ["Realistic"], filters) is False


def test_new_catalog_values_do_not_narrow_normal_sort():
    filters = build_search_filters(
        {"disabled_tags": ["old-excluded"]},
        sources=["existing", "new-source"],
        catalog={"tags": ["new-tag"], "categories": ["new-category"]},
        order="new",
    )

    assert filters["sources"] == ["existing", "new-source"]
    assert filters["tags"] == []
    assert filters["categories"] == []


def test_tag_wizard_search_uses_only_chosen_source_and_tags():
    filters = build_tag_search_filters(
        {"disabled_tags": ["Teen"], "format": "vertical", "min_likes": 10},
        "aibooru", ["MILF", "Asian"],
    )

    assert filters["sources"] == ["aibooru"]
    assert filters["tags"] == ["MILF", "Asian"]
    assert filters["categories"] == []
    assert filters["excluded_tags"] == ["Teen"]
    assert filters["order"] == "new"
    assert filters["format"] == "vertical"
    assert filters["min_likes"] == 10


def test_tag_wizard_does_not_search_a_blacklisted_tag():
    filters = build_tag_search_filters({"disabled_tags": ["Teen"]},
                                       "aibooru", ["Teen", "MILF"])

    assert filters["tags"] == ["MILF"]
    assert filters["excluded_tags"] == ["Teen"]


def test_focused_source_search_uses_only_clicked_source():
    preferences = {}
    filters = build_search_filters(
        preferences,
        ["ourdream", "goloveai", "fapify"],
        {},
        "top_day",
        focused={"kind": "sources", "value": "ourdream"},
    )

    assert filters["sources"] == ["ourdream"]
    assert filters["order"] == "top_day"
    assert preferences == {}
