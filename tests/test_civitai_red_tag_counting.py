import asyncio
import importlib.util
import json
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "count_civitai_red_tags.py"

SPEC = importlib.util.spec_from_file_location("weekly_xxx_tag_counts", SCRIPT_PATH)
COUNTER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COUNTER)


class _TagParser:
    def __init__(self):
        self.requests = []

    async def _request_json(self, client, method, url, **kwargs):
        params = kwargs["json"]["json"]
        self.requests.append(params)
        tag_type = params["types"]
        page = params["page"]

        if tag_type == ["Label"] and page == 1:
            rows = [
                {"id": index, "name": f"label-{index}", "isCategory": False}
                for index in range(1, 200)
            ]
            rows.append({"id": 400, "name": "ANIME", "isCategory": True})
        elif tag_type == ["Label"] and page == 2:
            rows = [{"id": 200, "name": "last-label", "isCategory": False}]
        elif tag_type == ["Moderation"] and params["query"] == "":
            rows = [{"id": 111852, "name": "explicit nudity", "isCategory": False}]
        elif tag_type == ["Moderation"] and params["query"] == "n":
            rows = [
                {"id": 304, "name": "NUDE", "isCategory": False},
                {"id": 2013, "name": "NUDITY", "isCategory": False},
            ]
        elif tag_type == [] and params["query"] == "n":
            rows = [{"id": 999, "name": "seed-only", "isCategory": False}]
        else:
            rows = []

        return {"result": {"data": {"json": {"items": rows}}}}


def test_tag_inventory_paginates_finite_types_and_includes_moderation_tags():
    parser = _TagParser()

    async def no_inventory(parser, client):
        return [], {"complete": False, "site_wide_complete": False}

    discover = getattr(
        COUNTER,
        "discover_countable_tags",
        no_inventory,
    )

    tags, inventory = asyncio.run(discover(parser, object()))

    by_id = {tag["id"]: tag for tag in tags}
    assert [tag["name"] for tag in tags[:2]] == ["NUDE", "NUDITY"]
    assert 200 in by_id
    assert 304 in by_id
    assert 2013 in by_id
    assert by_id[304]["name"] == "NUDE"
    assert "Moderation_seed_results" in by_id[304]["scopes"]
    assert 400 not in by_id
    assert inventory["complete"] is True
    assert inventory["site_wide_complete"] is False
    assert any(request["types"] == ["Label"] and request["page"] == 2
               for request in parser.requests)
    assert any(request["types"] == ["Moderation"] and request["query"] == "n"
               for request in parser.requests)


class _VideoParser:
    def __init__(self, body):
        self.body = body

    async def _request_json(self, client, method, url, **kwargs):
        return self.body


def test_video_count_excludes_non_xxx_bitmask_results_without_invalidating_scan():
    body = {
        "items": [
            {"id": 1, "type": "video", "browsingLevel": 16,
             "createdAt": "2026-10-01T12:00:00Z"},
            {"id": 2, "type": "video", "browsingLevel": 32,
             "createdAt": "2026-10-01T12:01:00Z"},
        ],
        "metadata": {"nextCursor": ""},
    }
    parser = _VideoParser(body)

    result = asyncio.run(COUNTER.count_videos_for_tag(
        parser,
        object(),
        304,
        COUNTER.datetime.fromisoformat("2026-09-30T00:00:00+03:00"),
        COUNTER.datetime.fromisoformat("2026-10-07T00:00:00+03:00"),
    ))

    assert result["count"] == 1
    assert result.get("excluded_non_xxx_items") == 1
    assert result["complete"] is True


def test_checkpoint_save_retries_a_temporary_windows_file_lock(tmp_path, monkeypatch):
    checkpoint = tmp_path / "checkpoint.json"
    monkeypatch.setattr(COUNTER, "JSON_PATH", checkpoint)
    real_replace = Path.replace
    attempts = 0

    def replace_with_one_transient_lock(source, target):
        nonlocal attempts
        if attempts == 0:
            attempts += 1
            raise PermissionError("temporary sharing violation")
        return real_replace(source, target)

    monkeypatch.setattr(Path, "replace", replace_with_one_transient_lock)
    saved = True
    try:
        COUNTER.save_checkpoint({"checkpoint": 5})
    except PermissionError:
        saved = False

    assert saved is True
    assert json.loads(checkpoint.read_text(encoding="utf-8")) == {"checkpoint": 5}
    assert attempts == 1
