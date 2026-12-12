"""Per-strap preferences kept across restarts: name (Kennung), colour, and the address of straps seen before (to connect them
without a new scan).

Interface
    names = Names(path)                     loads the JSON file (missing file = empty); raises ValueError on a broken file
    names.alias(strap_id) -> str | None
    names.set_alias(strap_id, alias)        alias '' or None clears it; problems.Problem if invalid or taken
    names.color(strap_id) -> int | None     index into the palette of config.COLORS_N colours (web/style.css --c0 ...)
    names.set_color(strap_id, index)        stores it; Problem if not 0..COLORS_N-1 (uniqueness is the hub's job)
    names.remember(strap_id, address, name) a real strap was connected: keep its address for next time
    names.forget(strap_id)                  drop everything about it; KeyError if unknown
    names.known() -> [{id, alias, address, name}]   remembered real straps, sorted by alias then id

An alias is what goes into the fixed addresses (/p1/ecg), so: 1-16 letters, digits, '-' or '_', starting with a letter or digit,
unique ignoring case, not a strap ID of another strap and not one of RESERVED.
File format: {"straps": {"<strap id>": {"alias": str|null, "address": str|null, "name": str|null, "color": int|null}}}

Test: .venv/bin/python -m unittest tests.test_names
"""
import re
from pathlib import Path

from . import config, jsonfile
from .problems import Problem

ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,15}$")
RESERVED = {"all", "api", "static", "ws"}
TEXT_FIELDS = ("alias", "address", "name")


def valid_color(v):
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < config.COLORS_N


class Names:
    def __init__(self, path):
        self.path = Path(path)
        self._straps = {}
        try:
            data = jsonfile.load(self.path)
            if data is not None:
                straps = data["straps"]
                if not isinstance(straps, dict):
                    raise TypeError("'straps' is not an object")
                for sid, e in straps.items():
                    entry = {k: (e.get(k) if isinstance(e.get(k), str) else None) for k in TEXT_FIELDS}
                    entry["color"] = e.get("color") if valid_color(e.get("color")) else None
                    self._straps[str(sid)] = entry
        except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise ValueError(f"Namensdatei {self.path} ist beschädigt ({e}); bitte reparieren oder löschen") from None

    def alias(self, strap_id):
        e = self._straps.get(strap_id)
        return e["alias"] if e else None

    def set_alias(self, strap_id, alias):
        alias = (alias or "").strip()
        if alias:
            if not ALIAS_RE.match(alias):
                raise Problem("alias_format")
            if alias.lower() in RESERVED:
                raise Problem("alias_reserved", alias=alias)
            for sid, e in self._straps.items():
                if sid != strap_id and (e["alias"] or "").lower() == alias.lower():
                    raise Problem("alias_taken", alias=alias, id=sid)
                if sid != strap_id and sid.lower() == alias.lower():
                    raise Problem("alias_is_id", alias=alias)
        self._entry(strap_id)["alias"] = alias or None
        self._save()

    def color(self, strap_id):
        e = self._straps.get(strap_id)
        return e["color"] if e else None

    def set_color(self, strap_id, index):
        if not valid_color(index):
            raise Problem("color_range", max=config.COLORS_N - 1)
        e = self._entry(strap_id)
        if e["color"] != index:
            e["color"] = index
            self._save()

    def remember(self, strap_id, address, name):
        e = self._entry(strap_id)
        if (e["address"], e["name"]) != (address, name):
            e["address"], e["name"] = address, name
            self._save()

    def forget(self, strap_id):
        del self._straps[strap_id]
        self._save()

    def known(self):
        rows = [{"id": sid, **{k: e[k] for k in TEXT_FIELDS}} for sid, e in self._straps.items() if e["address"]]
        return sorted(rows, key=lambda r: ((r["alias"] or "~").lower(), r["id"]))

    def _entry(self, strap_id):
        return self._straps.setdefault(strap_id, {"alias": None, "address": None, "name": None, "color": None})

    def _save(self):
        jsonfile.save(self.path, {"straps": self._straps})
