"""Import a validated historical video/XXX count batch without fetching other sites."""
import argparse
import copy
import json
import os
from pathlib import Path

from services.catalog import build_catalog


def import_weekly_counts(payload: dict, source_catalog: dict) -> dict:
    query = payload.get("query") or {}
    if (payload.get("source") != "civitai.red" or query.get("browsingLevel") != 16
            or query.get("type") != "video" or payload.get("all_tag_counts_complete") is not True
            or not payload.get("window_start_inclusive_local")
            or not payload.get("window_end_exclusive_local")):
        raise ValueError("Expected a complete video/XXX weekly batch from Civitai Red")
    rows = payload.get("tags")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Empty tag count batch")
    names, ids = set(), set()
    counts = []
    for row in rows:
        name, tag_id, count = row.get("name"), row.get("tag_id"), row.get("count")
        if (not isinstance(name, str) or not name.strip() or type(tag_id) is not int
                or tag_id <= 0 or type(count) is not int or count < 0
                or row.get("complete") is not True or row.get("anomalies")):
            raise ValueError("Invalid or incomplete tag record")
        key = name.strip().casefold()
        if key in names or tag_id in ids:
            raise ValueError("Duplicate tag ID or name")
        names.add(key)
        ids.add(tag_id)
        counts.append([name.strip(), count, 0])
    counts.sort(key=lambda r: (-r[1], r[0].casefold()))
    for position, row in enumerate(counts):
        row[2] = position
    result = copy.deepcopy(source_catalog)
    source = result.setdefault("civitai_red", {})
    imported = {r[0].casefold() for r in counts}
    counts += [row for row in source.get("tags", []) if row[0].casefold() not in imported]
    source["tags"] = counts
    source["tag_ids"] = {**source.get("tag_ids", {}),
                         **{row["name"].strip(): row["tag_id"] for row in rows}}
    source["tag_count_snapshot"] = {
        "start": payload["window_start_inclusive_local"],
        "end": payload["window_end_exclusive_local"],
        "completed": payload.get("completed_at_local", ""),
        "scope": payload.get("collection_scope", ""),
        "site_wide_complete": False,
    }
    return result


def _write_atomic(path: Path, value: dict) -> None:
    pending = path.with_suffix(path.suffix + ".pending")
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(pending, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    source_path = args.data_dir / "catalog_sources.json"
    original = json.loads(source_path.read_text(encoding="utf-8"))
    batch = json.loads(args.batch.read_text(encoding="utf-8"))
    updated = import_weekly_counts(batch, original)
    catalog = build_catalog(updated)
    if not all(updated[site] == data for site, data in original.items() if site != "civitai_red"):
        raise ValueError("Import modified another source catalog")
    _write_atomic(source_path, updated)
    _write_atomic(args.data_dir / "catalog.json", catalog)
    print("Imported", len(batch["tags"]), "verified historical RED counts")


if __name__ == "__main__":
    main()
