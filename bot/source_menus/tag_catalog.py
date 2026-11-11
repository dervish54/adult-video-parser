import json
from pathlib import Path


PINNED_TAGS_PATH = Path(__file__).resolve().parents[2] / "config" / "source_menus" / "civitai_red_pinned_tags.json"


def load_pinned_tags(path: Path = PINNED_TAGS_PATH) -> list[dict]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("Закреплённые теги должны быть списком.")
    names, ids = set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Неверная запись закреплённого тега.")
        name, tag_id = row.get("name"), row.get("id")
        if not isinstance(name, str) or not name.strip() or type(tag_id) is not int or tag_id <= 0:
            raise ValueError("Закреплённому тегу нужны имя и положительный ID.")
        key = name.strip().casefold()
        if key in names or tag_id in ids:
            raise ValueError("Закреплённые теги повторяются.")
        if "loli" in key:
            raise ValueError("Запрещённый тег нельзя закрепить.")
        names.add(key)
        ids.add(tag_id)
    return [{"name": r["name"].strip(), "id": r["id"]} for r in rows]


def build_tag_snapshot(records: list, pinned: list[dict]) -> dict:
    pinned_keys = {r["name"].strip().casefold() for r in pinned}
    found = {}
    for row in records:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            continue
        name, count, _ = row
        if not isinstance(name, str) or not name.strip():
            continue
        key = name.strip().casefold()
        if "loli" in key or (count is not None and (type(count) is not int or count < 0)):
            continue
        value = {"name": name.strip(), "id": None, "count": count}
        if key not in found or (count is not None and (
                found[key]["count"] is None or count > found[key]["count"])):
            found[key] = value
    ranked = sorted((value for key, value in found.items() if key not in pinned_keys),
                    key=lambda r: (r["count"] is None, -(r["count"] or 0), r["name"].casefold()))[:100]
    pins = [{**r, "count": (found.get(r["name"].casefold()) or {}).get("count")} for r in pinned]
    return {"regular": ranked, "pinned": pins, "pages": max(1, (len(ranked) + 9) // 10)}
