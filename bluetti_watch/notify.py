"""macOS desktop notifications (no dependencies)."""

from __future__ import annotations

import logging
import subprocess

log = logging.getLogger(__name__)


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, message: str, sound: bool = True) -> None:
    script = f"display notification {_quote(message)} with title {_quote(title)}"
    if sound:
        script += ' sound name "Glass"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=10, capture_output=True)
    except Exception as e:  # never let a notification failure stop the watcher
        log.debug("Notification failed: %s", e)
