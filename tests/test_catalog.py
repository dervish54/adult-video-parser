from services import catalog
from services.catalog import build_catalog, normalize


def test_combined_rule_frequency_plus_position():
    lists = {"a": [("bbw", 120, 0), ("milf", 50, 5)], "b": [("bbw", 90, 1), ("teen", 200, 0)]}
    cat = build_catalog(lists)
    assert cat["tags"][0] == "bbw"  # mentioned on both sites + top positions


def test_normalize_aliases():
    assert normalize("large-breasts") == normalize("large_breasts")
    assert normalize("Big Boobs") == normalize("big_boobs")


def test_category_catalog_ranks_population_and_keeps_per_source_counts():
    catalog = build_catalog({
        "a": {
            "tags": [("goth", 7, 0)],
            "categories": [("Furry", 12, 0), ("SBBW", 6, 1)],
        },
        "b": {
            "tags": [("solo", 9, 0)],
            "categories": [("SBBW", 10, 0)],
        },
    })

    assert catalog["categories"] == ["SBBW", "Furry"]
    assert catalog["category_counts"] == {"Furry": 12, "SBBW": 16}
    assert catalog["category_source_counts"] == {
        "Furry": {"a": 12}, "SBBW": {"a": 6, "b": 10},
    }
    assert set(catalog["tags"]) == {"goth", "solo"}


def test_tag_catalog_prioritizes_counted_population_then_cross_source_coverage():
    catalog = build_catalog({
        "a": {"tags": [("high volume", 100, 20), ("shared", 10, 0)]},
        "b": {"tags": [("shared", 10, 0)]},
    })

    assert catalog["tags"][0] == "high volume"
    assert catalog["tag_counts"] == {"high volume": 100, "shared": 20}


def test_top_source_tags_takes_thirty_per_source_then_deduplicates():
    first = [(f"a-{n}", 100 - n, n) for n in range(31)]
    second = [("A-0", 50, 0)] + [(f"b-{n}", 50 - n, n) for n in range(1, 31)]
    tags = catalog.top_source_tags({
        "first": {"tags": first},
        "second": {"tags": second},
    }, sources=["first", "second"])

    assert len(tags) == 59
    assert "a-30" not in tags
    assert "b-30" not in tags
    assert sum(value.casefold() == "a-0" for value in tags) == 1
    assert "b-29" in tags


def test_catalog_stores_bot_tags_from_each_source_top_thirty():
    first = [(f"a-{n}", 100 - n, n) for n in range(31)]
    second = [("A-0", 50, 0)] + [(f"b-{n}", 50 - n, n) for n in range(1, 31)]

    result = build_catalog({"first": {"tags": first}, "second": {"tags": second}})

    assert len(result["bot_tags"]) == 59
    assert "a-30" not in result["bot_tags"]
    assert "b-30" not in result["bot_tags"]
    assert result["bot_tags"] == catalog.top_source_tags(
        {"first": {"tags": first}, "second": {"tags": second}},
        ["first", "second"],
    )


def test_unknown_tag_population_stays_unknown_in_catalog():
    result = build_catalog({
        "red": {"tags": [("unknown population", None, 0)]},
    })

    assert result["tags"] == ["unknown population"]
    assert result["tag_counts"] == {"unknown population": None}
    assert result["tag_source_counts"] == {"unknown population": {"red": None}}
