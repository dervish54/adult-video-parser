import json
import logging
from pathlib import Path

CATALOG_PATH = Path("data/catalog.json")


def load_catalog() -> dict:
    if not CATALOG_PATH.exists():
        logging.error("catalog file missing: %s", CATALOG_PATH)
        return {}
    try:
        return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logging.exception("catalog file corrupt")
        return {}


def save_catalog(data: dict) -> None:
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
