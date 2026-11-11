from stores.preferences import DEFAULT_PREFERENCES, DISABLED_KEYS, item_enabled


def _casefolded(values) -> set[str]:
    return {str(value).casefold() for value in values or []}


def build_search_filters(preferences: dict, sources: list[str], catalog: dict,
                         order: str, focused: dict | None = None) -> dict:
    prefs = {**DEFAULT_PREFERENCES, **(preferences or {})}
    disabled_tags = list(prefs.get("disabled_tags", []))
    disabled_categories = list(prefs.get("disabled_categories", []))
    selected_tags = []
    selected_categories = []

    if focused:
        kind = focused.get("kind")
        value = str(focused.get("value", ""))
        if kind == "tags":
            selected_tags, selected_categories = [value], []
            disabled_tags = [tag for tag in disabled_tags if str(tag).casefold() != value.casefold()]
        elif kind == "categories":
            selected_tags, selected_categories = [], [value]
            disabled_categories = [category for category in disabled_categories
                                   if str(category).casefold() != value.casefold()]

    focused_source = (
        str(focused.get("value", ""))
        if focused and focused.get("kind") == "sources"
        else None
    )
    if focused_source is None:
        selected_sources = [source for source in sources
                            if item_enabled(prefs, "sources", source)]
    else:
        selected_sources = [focused_source] if focused_source in sources else []

    disabled_tag_set = _casefolded(disabled_tags)
    disabled_category_set = _casefolded(disabled_categories)
    return {
        "sources": selected_sources,
        "tags": [tag for tag in selected_tags if str(tag).casefold() not in disabled_tag_set],
        "categories": [category for category in selected_categories
                       if str(category).casefold() not in disabled_category_set],
        "excluded_tags": disabled_tags,
        "excluded_categories": disabled_categories,
        "match_mode": "or",
        "format": prefs.get("format", "any"),
        "min_likes": max(0, int(prefs.get("min_likes", 0) or 0)),
        "limit": 30,
        "order": order,
        "focused": focused,
    }


def build_tag_search_filters(preferences: dict, source: str, tags: list[str]) -> dict:
    filters = build_search_filters(preferences, [source], {}, "new")
    blocked = _casefolded(filters["excluded_tags"])
    filters["tags"] = list(dict.fromkeys(
        str(tag) for tag in tags if str(tag).strip() and str(tag).casefold() not in blocked
    ))
    return filters


def matches_values(tags: list[str], categories: list[str], filters: dict) -> bool:
    tag_set = _casefolded(tags)
    category_set = _casefolded(categories)
    if tag_set & _casefolded(filters.get("excluded_tags", [])):
        return False
    if category_set & _casefolded(filters.get("excluded_categories", [])):
        return False

    wanted_tags = _casefolded(filters.get("tags", []))
    wanted_categories = _casefolded(filters.get("categories", []))
    if not wanted_tags and not wanted_categories:
        return True
    return bool(tag_set & wanted_tags or category_set & wanted_categories)
