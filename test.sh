#!/bin/sh
# Runs all tests (about 5 s, no Bluetooth needed).
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -m unittest discover -s tests -t . "$@"
