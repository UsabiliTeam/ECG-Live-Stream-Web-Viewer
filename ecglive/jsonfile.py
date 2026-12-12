"""Small JSON files in data/: load (missing = None) and atomic save. Used by names.py and settings.py.

Interface
    load(path) -> object | None      None if the file does not exist; ValueError if it is not valid JSON
    save(path, obj)                  writes to a temporary file next to it, then renames (never a half-written file)
"""
import json
import os
import tempfile
from pathlib import Path


def load(path):
    path = Path(path)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
