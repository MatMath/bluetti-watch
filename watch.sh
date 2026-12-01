#!/bin/zsh
# Keep the Mac awake (even with the lid closed on power) and run the watcher.
# Usage: ./watch.sh [SERIAL] [extra watch options]
cd "$(dirname "$0")"
exec caffeinate -dimsu python3 -m bluetti_watch watch "$@"
