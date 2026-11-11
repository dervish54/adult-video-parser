"""Daily catalog build: pull tag/category lists and save the shared catalog.
"""
import asyncio
import json
import logging
from pathlib import Path

from services.catalog import build_catalog, normalize
from stores.catalog_store import save_catalog, load_catalog

log = logging.getLogger(__name__)
SOURCE_CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "catalog_sources.json"


def _valid_records(items) -> list[tuple[str, int | None, int]]:
    records = []
    for item in items or []:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        try:
            name, count, position = item
            normalized_count = None if count is None else max(0, int(count))
            records.append((str(name), normalized_count, max(0, int(position))))
        except (TypeError, ValueError):
            continue
    return records


def _carry_forward_known_counts(previous: list, fresh: list,
                                keep_missing: bool = False) -> list[tuple[str, int | None, int]]:
    key_for = (lambda name: str(name).strip().casefold()) if keep_missing else normalize
    known = {
        key_for(str(name)): count
        for name, count, _position in previous
        if count is not None
    }
    merged = []
    for name, count, position in fresh:
        if count is None and key_for(str(name)) in known:
            count = known[key_for(str(name))]
        merged.append((str(name), count, max(0, int(position))))
    if keep_missing:
        returned = {key_for(name) for name, _count, _position in fresh}
        merged.extend((str(name), count, max(0, int(position)))
                      for name, count, position in previous if key_for(name) not in returned)
    return merged


def _load_source_catalog() -> dict[str, dict[str, list[tuple[str, int, int]]]]:
    try:
        payload = json.loads(SOURCE_CATALOG_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(payload, dict):
        return {}
    result = {}
    for site, source in payload.items():
        if not isinstance(site, str):
            continue
        # Version 1 stored only a list of tag rows per source.
        if isinstance(source, list):
            tags, categories = _valid_records(source), []
        elif isinstance(source, dict):
            tags = _valid_records(source.get("tags"))
            categories = _valid_records(source.get("categories"))
        else:
            continue
        if tags or categories:
            result[site] = {"tags": tags, "categories": categories}
            if isinstance(source, dict) and isinstance(source.get("tag_count_snapshot"), dict):
                result[site]["tag_count_snapshot"] = dict(source["tag_count_snapshot"])
            if isinstance(source, dict) and isinstance(source.get("tag_ids"), dict):
                result[site]["tag_ids"] = {name: tag_id for name, tag_id in source["tag_ids"].items()
                                            if isinstance(name, str) and type(tag_id) is int and tag_id > 0}
    return result


def _save_source_catalog(site_lists: dict) -> None:
    SOURCE_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = SOURCE_CATALOG_PATH.with_suffix(".tmp")
    payload = {
        site: {
            "tags": [list(item) for item in values.get("tags", [])],
            "categories": [list(item) for item in values.get("categories", [])],
            **({"tag_count_snapshot": values["tag_count_snapshot"]}
               if isinstance(values.get("tag_count_snapshot"), dict) else {}),
            **({"tag_ids": values["tag_ids"]} if isinstance(values.get("tag_ids"), dict) else {}),
        }
        for site, values in site_lists.items()
    }
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(SOURCE_CATALOG_PATH)


async def refresh_catalog(parsers: dict) -> dict:
    active_sites = set(parsers)
    site_lists = {
        site: values
        for site, values in _load_source_catalog().items()
        if site in active_sites
    }
    async def fetch_categories(parser):
        fetch = getattr(parser, "fetch_catalog_categories", None)
        return await fetch() if callable(fetch) else []

    tag_results = await asyncio.gather(
        *[p.fetch_catalog_tags() for p in parsers.values()], return_exceptions=True)
    category_results = await asyncio.gather(
        *[fetch_categories(p) for p in parsers.values()], return_exceptions=True)
    for site, res in zip(parsers.keys(), tag_results):
        if isinstance(res, Exception):
            log.warning("catalog: %s tag fetch failed: %s", site, res)
        elif res:
            source = site_lists.setdefault(site, {"tags": [], "categories": []})
            source["tags"] = _carry_forward_known_counts(
                source.get("tags", []), [tuple(item) for item in res],
                keep_missing=((source.get("tag_count_snapshot") or {}).get("site_wide_complete") is False
                              or (getattr(parsers[site], "capabilities", {}) or {}).get("catalog_tags_complete") is False),
            )
    for site, res in zip(parsers.keys(), category_results):
        if isinstance(res, Exception):
            log.warning("catalog: %s category fetch failed: %s", site, res)
        elif res:
            source = site_lists.setdefault(site, {"tags": [], "categories": []})
            source["categories"] = _carry_forward_known_counts(
                source.get("categories", []), [tuple(item) for item in res]
            )
    if not any(values.get("tags") or values.get("categories")
               for values in site_lists.values()):
        log.error("catalog: no source returned tags or categories, keeping existing file")
        return load_catalog()
    catalog = build_catalog(site_lists)
    _save_source_catalog(site_lists)
    save_catalog(catalog)
    log.info("catalog: %d tags and %d categories from %d sources",
             len(catalog["tags"]), len(catalog["categories"]), len(site_lists))
    return catalog


def catalog_stale(catalog: dict, max_age_days: int = 1) -> bool:
    import datetime
    if not isinstance(catalog, dict) or catalog.get("schema_version") != 2:
        return True
    try:
        updated = datetime.date.fromisoformat(catalog.get("updated", ""))
    except ValueError:
        return True
    return (datetime.date.today() - updated).days >= max_age_days
