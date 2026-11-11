import json
from pathlib import Path


DEFAULT_PREFERENCES = {
    "disabled_sources": [],
    "enabled_sources": [],
    "disabled_tags": [],
    "disabled_categories": [],
    "format": "any",
    "min_likes": 0,
    "show_previous_results": False,
    "hide_content": False,
}

DISABLED_KEYS = {
    "sources": "disabled_sources",
    "tags": "disabled_tags",
    "categories": "disabled_categories",
}


def _normalize_preferences(value: dict | None) -> dict:
    prefs = dict(DEFAULT_PREFERENCES)
    if not isinstance(value, dict):
        return prefs

    for key in DISABLED_KEYS.values():
        values = value.get(key, [])
        if isinstance(values, list):
            prefs[key] = list(dict.fromkeys(str(item) for item in values if str(item)))

    enabled_sources = value.get("enabled_sources", [])
    if isinstance(enabled_sources, list):
        prefs["enabled_sources"] = list(dict.fromkeys(
            str(item) for item in enabled_sources if str(item)))

    if value.get("format") in {"any", "horizontal", "vertical"}:
        prefs["format"] = value["format"]
    try:
        prefs["min_likes"] = max(0, int(value.get("min_likes", 0)))
    except (TypeError, ValueError):
        pass
    prefs["show_previous_results"] = value.get("show_previous_results") is True
    prefs["hide_content"] = value.get("hide_content") is True
    return prefs


class UserPreferencesStore:
    def __init__(self, root: str | Path = "data/users"):
        self.root = Path(root)

    def _path(self, user_id: int) -> Path:
        return self.root / f"{int(user_id)}.json"

    def load(self, user_id: int) -> dict:
        try:
            value = json.loads(self._path(user_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            value = None
        return _normalize_preferences(value)

    def save(self, user_id: int, preferences: dict) -> None:
        path = self._path(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(_normalize_preferences(preferences), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)

    def set_item_enabled(self, user_id: int, kind: str, value: str, enabled: bool) -> dict:
        key = DISABLED_KEYS[kind]
        prefs = self.load(user_id)
        value_key = str(value).casefold()
        disabled = [item for item in prefs[key] if item.casefold() != value_key]
        if not enabled:
            disabled.append(str(value))
        prefs[key] = sorted(set(disabled), key=str.casefold)
        if kind == "sources":
            explicitly_enabled = [item for item in prefs["enabled_sources"]
                                  if item.casefold() != value_key]
            if enabled:
                explicitly_enabled.append(str(value))
            prefs["enabled_sources"] = sorted(set(explicitly_enabled), key=str.casefold)
        self.save(user_id, prefs)
        return prefs


def item_enabled(preferences: dict, kind: str, value: str) -> bool:
    value_key = str(value).casefold()
    if any(str(item).casefold() == value_key
           for item in preferences.get(DISABLED_KEYS[kind], [])):
        return False
    if kind == "sources" and value_key == "civitai":
        return any(str(item).casefold() == value_key
                   for item in preferences.get("enabled_sources", []))
    return True
