"""Persistent settings, independent of the GUI."""
import json
import os
import sys
from pathlib import Path

STATE_PATH = Path(os.environ.get("APPDATA") or str(Path.home())) / "OfficerTools" / "state.json"


def state_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "OfficerTools"
    if sys.platform.startswith("linux"):
        return Path(os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")) / "OfficerTools"
    return STATE_PATH.parent


def load_state():
    path = state_dir() / "state.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"favorites": [], "recent": []}


def save_state(data) -> None:
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
