#!/bin/sh
# Starts ecglive. The first run creates .venv and installs requirements.txt (needs internet once).
# Use:  sh run.sh [--sim N] [--port 8130] [--host 127.0.0.1]
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Erster Start: richte Python-Umgebung ein (etwa eine Minute) ..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "Einrichtung fehlgeschlagen. Ist python3 installiert und Internet da?"; exit 1; }
fi
exec .venv/bin/python -m ecglive "$@"
