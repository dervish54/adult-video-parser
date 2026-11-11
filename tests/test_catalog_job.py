import asyncio
import json

import services.catalog_job as catalog_job


class _FailedSource:
    async def fetch_catalog_tags(self):
        raise RuntimeError("temporary outage")

    async def fetch_catalog_categories(self):
        raise RuntimeError("temporary outage")


class _HealthySource:
    async def fetch_catalog_tags(self):
        return [("Fresh", 3, 0)]

    async def fetch_catalog_categories(self):
        return [("Visible", 5, 0)]


def test_refresh_catalog_preserves_last_successful_source_counts_on_failure(tmp_path, monkeypatch):
    cache_path = tmp_path / "catalog_sources.json"
    cache_path.write_text(
        json.dumps({
            "spicygen": {
                "tags": [["Retained", 64, 0]],
                "categories": [["RetainedCategory", 11, 0]],
            },
        }),
        encoding="utf-8",
    )
    saved = []
    monkeypatch.setattr(catalog_job, "SOURCE_CATALOG_PATH", cache_path, raising=False)
    monkeypatch.setattr(catalog_job, "save_catalog", lambda catalog: saved.append(catalog))
    monkeypatch.setattr(catalog_job, "load_catalog", lambda: {"tags": ["previous"]})

    result = asyncio.run(catalog_job.refresh_catalog({
        "spicygen": _FailedSource(),
        "healthy": _HealthySource(),
    }))

    assert set(result["tags"]) == {"Fresh", "Retained"}
    assert set(result["categories"]) == {"RetainedCategory", "Visible"}
    assert saved == [result]
    stored_sources = json.loads(cache_path.read_text(encoding="utf-8"))
    assert stored_sources["spicygen"] == {
        "tags": [["Retained", 64, 0]],
        "categories": [["RetainedCategory", 11, 0]],
    }
    assert stored_sources["healthy"] == {
        "tags": [["Fresh", 3, 0]],
        "categories": [["Visible", 5, 0]],
    }


def test_load_source_catalog_migrates_legacy_tag_only_files(tmp_path, monkeypatch):
    cache_path = tmp_path / "catalog_sources.json"
    cache_path.write_text(json.dumps({"stuffer": [["goth", 12, 0]]}), encoding="utf-8")
    monkeypatch.setattr(catalog_job, "SOURCE_CATALOG_PATH", cache_path, raising=False)

    assert catalog_job._load_source_catalog() == {
        "stuffer": {"tags": [("goth", 12, 0)], "categories": []},
    }


def test_catalog_stale_when_category_schema_is_missing():
    import datetime

    old_schema = {"tags": ["goth"], "updated": datetime.date.today().isoformat()}
    assert catalog_job.catalog_stale(old_schema) is True


def test_refresh_catalog_keeps_last_known_population_when_source_count_is_unknown(
    tmp_path, monkeypatch,
):
    cache_path = tmp_path / "catalog_sources.json"
    cache_path.write_text(json.dumps({
        "red": {"tags": [["nude", 43, 0]], "categories": []},
    }), encoding="utf-8")
    monkeypatch.setattr(catalog_job, "SOURCE_CATALOG_PATH", cache_path, raising=False)
    monkeypatch.setattr(catalog_job, "save_catalog", lambda _catalog: None)

    class _UnknownCountSource:
        async def fetch_catalog_tags(self):
            return [("nude", None, 0)]

        async def fetch_catalog_categories(self):
            return []

    result = asyncio.run(catalog_job.refresh_catalog({"red": _UnknownCountSource()}))

    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["red"]["tags"] == [["nude", 43, 0]]
    assert result["tag_counts"]["nude"] == 43
