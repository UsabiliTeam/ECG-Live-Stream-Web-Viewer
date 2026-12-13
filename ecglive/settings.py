"""Server-wide settings changed on the control page and kept across restarts (data/settings.json).

Interface
    s = Settings(path)                  loads the file (missing = defaults); ValueError on a broken file or a value out of range
    s.rmssd_window_s                    seconds of the sliding RMSSD window
    s.auto_connect                      bool: connect every Polar H10 in range by itself (hub.py runs the background scans)
    s.set_rmssd_window(seconds)         validates (config.RMSSD_WINDOW_MIN_S..MAX_S) and saves; problems.Problem
    s.set_auto_connect(on)              validates (a bool) and saves; problems.Problem
    s.as_dict() -> {rmssd_window_s, auto_connect}
File format: {"rmssd_window_s": number, "auto_connect": bool}; a missing key keeps its default (rmssd_window_s
config.RMSSD_WINDOW_S, auto_connect false), so older files still load.

Test: .venv/bin/python -m unittest tests.test_settings
"""
from pathlib import Path

from . import config, jsonfile
from .problems import Problem


def _check_window(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not config.RMSSD_WINDOW_MIN_S <= v <= config.RMSSD_WINDOW_MAX_S:
        raise Problem("rmssd_range", min=config.RMSSD_WINDOW_MIN_S, max=config.RMSSD_WINDOW_MAX_S)
    return float(v)


def _check_bool(v):
    if not isinstance(v, bool):
        raise Problem("bad_request", detail="auto_connect must be true or false")
    return v


class Settings:
    def __init__(self, path):
        self.path = Path(path)
        self.rmssd_window_s = config.RMSSD_WINDOW_S
        self.auto_connect = False
        try:
            data = jsonfile.load(self.path)
            if data is not None:
                if not isinstance(data, dict):
                    raise TypeError("not an object")
                if "rmssd_window_s" in data:
                    self.rmssd_window_s = _check_window(data["rmssd_window_s"])
                if "auto_connect" in data:
                    self.auto_connect = _check_bool(data["auto_connect"])
        except (ValueError, TypeError) as e:
            raise ValueError(f"Einstellungsdatei {self.path} ist beschädigt ({e}); bitte reparieren oder löschen") from None

    def set_rmssd_window(self, seconds):
        self.rmssd_window_s = _check_window(seconds)
        jsonfile.save(self.path, self.as_dict())

    def set_auto_connect(self, on):
        self.auto_connect = _check_bool(on)
        jsonfile.save(self.path, self.as_dict())

    def as_dict(self):
        return {"rmssd_window_s": self.rmssd_window_s, "auto_connect": self.auto_connect}
