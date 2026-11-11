import json
from pathlib import Path

SESSION_DIR = Path("data/sessions")


def _path(chat_id: int) -> Path:
    return SESSION_DIR / f"{chat_id}.json"


def load_session(chat_id: int) -> dict:
    p = _path(chat_id)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_session(chat_id: int, state: dict) -> None:
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    _path(chat_id).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
