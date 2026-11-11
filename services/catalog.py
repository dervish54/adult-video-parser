import datetime
import re


def normalize(tag: str) -> str:
    return re.sub(r"[\s_-]+", "_", tag.strip().casefold())


def _source_values(value, field: str):
    if isinstance(value, dict):
        return value.get(field, []) or []
    return value if field == "tags" and isinstance(value, (list, tuple)) else []


def top_source_tags(site_lists: dict, sources: list[str], per_source: int = 30) -> list[str]:
    """Rank the top tags from each integrated source, then merge duplicates."""
    selected = {}
    for site in sources:
        records = sorted(
            _source_values((site_lists or {}).get(site, {}), "tags"),
            key=lambda row: (row[1] is None,
                             -max(0, int(row[1])) if row[1] is not None else 0,
                             max(0, int(row[2]))),
        )[:per_source]
        if records:
            selected[site] = {"tags": records}
    return _rank_tags(selected)[0]


def _rank_tags(site_lists: dict) -> tuple[list[str], dict, dict]:
    scores, site_frequency, display = {}, {}, {}
    counts, unknown_counts, source_counts = {}, {}, {}
    for site, value in site_lists.items():
        for tag, count, pos in _source_values(value, "tags"):
            key = normalize(str(tag))
            display.setdefault(key, str(tag))
            site_frequency[key] = site_frequency.get(key, 0) + 1
            scores[key] = scores.get(key, 0.0) + 1.0 / (max(0, int(pos)) + 1)
            if count is None:
                unknown_counts[key] = True
                source_counts.setdefault(key, {})[site] = None
            else:
                counts[key] = counts.get(key, 0) + max(0, int(count))
                source_counts.setdefault(key, {})[site] = max(0, int(count))
            counts.setdefault(key, 0)
    ranked_keys = sorted(
        scores,
        key=lambda key: (not unknown_counts.get(key, False), counts[key],
                         site_frequency[key], scores[key]),
        reverse=True,
    )
    names = [display[key] for key in ranked_keys]
    return names, {display[key]: None if unknown_counts.get(key, False) else counts[key]
                   for key in ranked_keys}, {
        display[key]: source_counts[key] for key in ranked_keys
    }


def _rank_categories(site_lists: dict) -> tuple[list[str], dict, dict]:
    totals, site_frequency, weighted_position, display, source_counts = {}, {}, {}, {}, {}
    for site, value in site_lists.items():
        for category, count, pos in _source_values(value, "categories"):
            key = normalize(str(category))
            display.setdefault(key, str(category))
            population = max(0, int(count))
            totals[key] = totals.get(key, 0) + population
            site_frequency[key] = site_frequency.get(key, 0) + 1
            weighted_position[key] = weighted_position.get(key, 0.0) + 1.0 / (max(0, int(pos)) + 1)
            source_counts.setdefault(key, {})[site] = population
    ranked_keys = sorted(
        totals,
        key=lambda key: (totals[key], site_frequency[key], weighted_position[key]),
        reverse=True,
    )
    names = [display[key] for key in ranked_keys]
    return names, {display[key]: totals[key] for key in ranked_keys}, {
        display[key]: source_counts[key] for key in ranked_keys
    }


def build_catalog(site_lists: dict) -> dict:
    tags, tag_counts, tag_source_counts = _rank_tags(site_lists or {})
    categories, category_counts, category_source_counts = _rank_categories(site_lists or {})
    return {
        "schema_version": 2,
        "tags": tags,
        "bot_tags": top_source_tags(site_lists or {}, list(site_lists or {})),
        "categories": categories,
        "tag_counts": tag_counts,
        "tag_source_counts": tag_source_counts,
        "category_counts": category_counts,
        "category_source_counts": category_source_counts,
        "updated": datetime.date.today().isoformat(),
    }
