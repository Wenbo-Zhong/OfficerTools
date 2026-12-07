"""Single source for repository and dependency lock locations."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCK_ROOT = PROJECT_ROOT / "officertools_build" / "locks"


def lock_path(name):
    return LOCK_ROOT / name
