"""Record what a running ECG Live server streams (ECG, beats, acceleration, breathing, strap states) to a JSON-lines file, e.g. to
capture use cases (rest, exercise, a breathing course) for later analysis or for tuning the detectors.

Use
    .venv/bin/python -m ecglive.record [--seconds 600] [--types ecg,beats] [--who p1,250E832A] [--url ws://localhost:8130/ws] [OUT]
    Stops after --seconds, or on Ctrl+C. OUT defaults to recordings/<start time>.jsonl (recordings/ is not in git).

File: one JSON object per line.
    line 1     {"type": "recording", "version", "url", "started" (epoch s), "types", "who"}
    then       every server message as the server sent it (see hub.py "Messages"), plus "_t" = receive time (epoch s).
               Each ecg / acc / resp frame also carries the server's own arrival time "t", the clock to analyse with.
On connecting, the server first replays its recent history (the last 60 s of ECG etc., see hub.py); those messages are recorded
too, with their original "t" but a "_t" at the start of the recording.
Filters: --types keeps only those message types; --who keeps strap messages (those with an "id") of the named straps, by name or ID;
messages without "id" (config, straps, known, scan) are always kept, so the file says which strap was which.

Privacy: the recordings are health data. Keep them out of the repository and delete them when they are no longer needed.

Interface for tests: await record(url, out_path, seconds=None, types=None, who=None) -> {type: count}

Test: .venv/bin/python -m unittest tests.test_record
"""
import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path

import aiohttp

from . import __version__, config

TYPES = ("config", "straps", "known", "scan", "ecg", "beats", "acc", "resp", "error")


class Recorder:
    """Filters and writes messages. Pure logic apart from the file."""

    def __init__(self, f, types=None, who=None):
        self.f, self.types = f, set(types) if types else None
        self.who = {w.lower() for w in who} if who else None
        self.alias = {}                     # strap id -> name (from straps messages)
        self.counts = Counter()

    def keep(self, m):
        if self.types is not None and m.get("type") not in self.types:
            return False
        sid = m.get("id")
        if self.who is None or sid is None:
            return True
        return sid.lower() in self.who or (self.alias.get(sid) or "").lower() in self.who

    def add(self, m, t):
        if m.get("type") == "straps":
            self.alias = {s["id"]: s.get("alias") for s in m["straps"]}
        if self.keep(m):
            self.f.write(json.dumps({**m, "_t": round(t, 3)}, separators=(",", ":")) + "\n")
            self.counts[m["type"]] += 1


def _origin(url):
    """The page origin the server accepts for its WebSocket (ws://host:port/ws -> http://host:port)."""
    if not url.startswith(("ws://", "wss://")) or not url.endswith("/ws"):
        raise ValueError(f"WebSocket-Adresse erwartet, z. B. ws://localhost:{config.PORT}/ws, nicht {url!r}")
    return "http" + url[2:-3]


async def record(url, out_path, seconds=None, types=None, who=None):
    if types:
        unknown = set(types) - set(TYPES)
        if unknown:
            raise ValueError(f"unbekannte Nachrichtentypen {sorted(unknown)}; möglich: {', '.join(TYPES)}")
    if seconds is not None and seconds <= 0:
        raise ValueError("--seconds muss größer als 0 sein")
    origin = _origin(url)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    end = None if seconds is None else time.monotonic() + seconds
    async with aiohttp.ClientSession() as session, session.ws_connect(url, headers={"Origin": origin}, heartbeat=10) as ws:
        with open(out_path, "x", encoding="utf-8") as f:          # never overwrite an earlier recording
            f.write(json.dumps({"type": "recording", "version": __version__, "url": url, "started": round(time.time(), 3),
                                "types": sorted(types) if types else None, "who": sorted(who) if who else None}) + "\n")
            rec = Recorder(f, types, who)
            while True:
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    break
                try:
                    msg = await ws.receive(timeout=left)
                except asyncio.TimeoutError:
                    break
                if msg.type != aiohttp.WSMsgType.TEXT:
                    raise ConnectionError(f"Verbindung zum Server beendet ({msg.type.name})")
                rec.add(json.loads(msg.data), time.time())
    return dict(rec.counts)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m ecglive.record", description="Zeichnet auf, was ein laufender EKG-Live-Server sendet.")
    p.add_argument("out", nargs="?", help="Zieldatei (Standard: recordings/<Startzeit>.jsonl)")
    p.add_argument("--url", default=f"ws://localhost:{config.PORT}/ws", help="WebSocket des Servers (Standard: %(default)s)")
    p.add_argument("--seconds", type=float, help="Dauer; ohne: bis Ctrl+C")
    p.add_argument("--types", help=f"nur diese Nachrichtentypen, durch Komma getrennt ({','.join(TYPES)})")
    p.add_argument("--who", help="nur diese Gurte (Kennung oder ID), durch Komma getrennt")
    a = p.parse_args(argv)
    out = a.out or f"recordings/{time.strftime('%Y-%m-%d_%H-%M-%S')}.jsonl"
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()] if s else None
    print(f"Aufnahme nach {out} " + (f"für {a.seconds:g} s" if a.seconds else "bis Ctrl+C") + " …", flush=True)
    task = None
    try:
        task = asyncio.run(record(a.url, out, a.seconds, split(a.types), split(a.who)))
    except KeyboardInterrupt:
        print("Abgebrochen mit Ctrl+C; die Datei enthält alles bis dahin.")
    except FileExistsError:
        print(f"Fehler: {out} gibt es schon; eine Aufnahme wird nie überschrieben.", file=sys.stderr)
        return 1
    except aiohttp.ClientConnectorError:
        print(f"Fehler: kein Server unter {a.url}. Läuft EKG Live (sh run.sh)?", file=sys.stderr)
        return 1
    except (ValueError, ConnectionError, aiohttp.ClientError, OSError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 1
    if task is not None:
        print("Fertig: " + (", ".join(f"{n} {k}" for k, n in sorted(task.items())) or "keine Nachrichten"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
