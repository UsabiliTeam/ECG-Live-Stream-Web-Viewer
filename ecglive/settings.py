"""Server-wide settings changed on the control page and kept across restarts (data/settings.json).

Interface
    s = Settings(path)                  loads the file (missing = defaults); ValueError on a broken file or a value out of range
    s.rmssd_window_s                    seconds of the sliding RMSSD window
    s.set_rmssd_window(seconds)         validates (config.RMSSD_WINDOW_MIN_S..MAX_S) and saves; problems.Problem
    s.as_dict() -> {rmssd_window_s}
File format: {"rmssd_window_s": number}

Test: .venv/bin/python -m unittest tests.test_settings
"""
from pathlib import Path

from . import config, jsonfile
from .problems import Problem


def _check_window(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not config.RMSSD_WINDOW_MIN_S <= v <= config.RMSSD_WINDOW_MAX_S:
        raise Problem("rmssd_range", min=config.RMSSD_WINDOW_MIN_S, max=config.RMSSD_WINDOW_MAX_S)
    return float(v)


class Settings:
    def __init__(self, path):
        self.path = Path(path)
        self.rmssd_window_s = config.RMSSD_WINDOW_S
        try:
            data = jsonfile.load(self.path)
            if data is not None:
                if not isinstance(data, dict):
                    raise TypeError("not an object")
                if "rmssd_window_s" in data:
                    self.rmssd_window_s = _check_window(data["rmssd_window_s"])
        except (ValueError, TypeError) as e:
            raise ValueError(f"Einstellungsdatei {self.path} ist beschädigt ({e}); bitte reparieren oder löschen") from None

    def set_rmssd_window(self, seconds):
        self.rmssd_window_s = _check_window(seconds)
        jsonfile.save(self.path, self.as_dict())

    def as_dict(self):
        return {"rmssd_window_s": self.rmssd_window_s}
