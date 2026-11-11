import pytest


def test_regular_tags_rank_by_population_and_pins_are_extra():
    from bot.source_menus.tag_catalog import build_tag_snapshot
    records = [[f"tag-{i}", 200-i, i] for i in range(105)]
    records += [["makeup", 999, 0], ["kneeling", 998, 1], ["unknown", None, 0]]
    pins = [{"name": "makeup", "id": 2193}, {"name": "kneeling", "id": 3571}]
    result = build_tag_snapshot(records, pins)
    assert result["pages"] == 10
    assert len(result["regular"]) == 100
    assert [r["name"] for r in result["regular"][:2]] == ["tag-0", "tag-1"]
    assert [r["name"] for r in result["pinned"]] == ["makeup", "kneeling"]
    assert not {"makeup", "kneeling", "unknown"} & {r["name"] for r in result["regular"]}


def test_small_catalog_does_not_invent_tags_and_unknown_counts_stay_unknown():
    from bot.source_menus.tag_catalog import build_tag_snapshot
    result = build_tag_snapshot([["unknown", None, 0], ["known", 0, 1]], [])
    assert result["pages"] == 1
    assert result["regular"] == [
        {"name": "known", "id": None, "count": 0},
        {"name": "unknown", "id": None, "count": None},
    ]


def test_pin_file_rejects_duplicate_or_malformed_ids(tmp_path):
    from bot.source_menus.tag_catalog import load_pinned_tags
    path = tmp_path / "pins.json"
    path.write_text('[{"name":"makeup","id":2193},{"name":"other","id":2193}]')
    with pytest.raises(ValueError):
        load_pinned_tags(path)


def test_import_keeps_other_sources_and_rejects_incomplete_batch():
    from scripts.import_civitai_red_tag_counts import import_weekly_counts
    original = {"other": {"tags": [["x", 2, 0]]}, "civitai_red": {"tags": [["old", 5, 0]]}}
    payload = {"source": "civitai.red", "query": {"browsingLevel": 16, "type": "video"},
               "window_start_inclusive_local": "2026-09-30", "window_end_exclusive_local": "2026-10-07",
               "all_tag_counts_complete": True,
               "tags": [{"name": "makeup", "tag_id": 2193, "count": 2212,
                         "complete": True, "anomalies": []}]}
    result = import_weekly_counts(payload, original)
    assert result["other"] == original["other"]
    assert result["civitai_red"]["tags"][0] == ["makeup", 2212, 0]
    assert original["civitai_red"]["tags"] == [["old", 5, 0]]
    payload["tags"][0]["complete"] = False
    with pytest.raises(ValueError):
        import_weekly_counts(payload, original)


def test_daily_catalog_roundtrip_retains_count_window(tmp_path, monkeypatch):
    import json
    from services import catalog_job
    path = tmp_path / "catalog_sources.json"
    path.write_text(json.dumps({"civitai_red": {"tags": [["makeup", 2212, 0]],
        "categories": [], "tag_count_snapshot": {"start": "2026-09-30", "end": "2026-10-07"}}}))
    monkeypatch.setattr(catalog_job, "SOURCE_CATALOG_PATH", path)
    loaded = catalog_job._load_source_catalog()
    catalog_job._save_source_catalog(loaded)
    result = json.loads(path.read_text())
    assert result["civitai_red"]["tag_count_snapshot"] == {"start": "2026-09-30", "end": "2026-10-07"}


def test_partial_daily_taxonomy_keeps_unreturned_verified_tags(tmp_path, monkeypatch):
    import asyncio
    import json
    from services import catalog_job
    from stores import catalog_store
    source_path = tmp_path / "sources.json"
    source_path.write_text(json.dumps({"civitai_red": {
        "tags": [["makeup", 2212, 0], ["kneeling", 1490, 1]], "categories": [],
        "tag_count_snapshot": {"site_wide_complete": False, "start": "2026-09-30"}}}))
    monkeypatch.setattr(catalog_job, "SOURCE_CATALOG_PATH", source_path)
    monkeypatch.setattr(catalog_store, "CATALOG_PATH", tmp_path / "catalog.json")
    class Parser:
        async def fetch_catalog_tags(self):
            return [("makeup", None, 0)]
        async def fetch_catalog_categories(self):
            return []
    asyncio.run(catalog_job.refresh_catalog({"civitai_red": Parser()}))
    rows = json.loads(source_path.read_text())["civitai_red"]["tags"]
    assert {r[0]: r[1] for r in rows} == {"makeup": 2212, "kneeling": 1490}
