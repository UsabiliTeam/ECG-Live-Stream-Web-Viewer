#!/bin/sh
# Double-click in Finder: starts ecglive in Terminal.
exec sh "$(dirname "$0")/run.sh" "$@"
