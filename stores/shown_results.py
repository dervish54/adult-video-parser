import json
from pathlib import Path


class ShownResultsStore:
    """Persist the URLs that were successfully shown to each Telegram user."""

    def __init__(self, root: str | Path = "data/shown_results"):
        self.root = Path(root)

    def _path(self, user_id: int) -> Path:
        return self.root / f"{int(user_id)}.json"

    def load(self, user_id: int) -> set[str]:
        try:
            value = json.loads(self._path(user_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            value = None
        if not isinstance(value, list):
            return set()
        return {str(url) for url in value if isinstance(url, str) and url}

    def add(self, user_id: int, url: str) -> None:
        key = str(url or "").strip()
        if not key:
            return
        urls = self.load(user_id)
        if key in urls:
            return
        urls.add(key)
        path = self._path(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(sorted(urls), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)
