"""The watch loop: poll the device and turn AC/DC on as soon as it's reachable.

It never turns anything off. If an output is already ON it is left alone
(unless `resend_every_s` asks to re-send ON periodically, which is harmless).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from . import api
from .auth import AuthError

log = logging.getLogger(__name__)

LABELS = {api.AC: "AC", api.DC: "DC", api.POWER: "Power"}


@dataclass
class WatchOptions:
    sn: str
    targets: tuple[str, ...] = (api.AC, api.DC)
    poll_s: float = 60.0            # normal polling interval
    fast_poll_s: float = 10.0       # polling right after a command, to confirm it
    fast_window_s: float = 90.0     # how long to fast-poll after a command
    command_every_s: float = 120.0  # don't re-send the same ON command more often than this
    resend_every_s: float = 0.0     # >0: also re-send ON this often even if reported ON
    min_soc: int = 20               # don't switch outputs on below this battery %
    exit_when_on: bool = False      # stop once all targets are confirmed ON
    bind_on_start: bool = True


@dataclass
class _State:
    last_online: bool | None = None
    last_snapshot: str | None = None
    last_sent: dict[str, float] = field(default_factory=dict)
    fast_until: float = 0.0
    all_on_announced: bool = False
    errors_in_row: int = 0
    warned_missing: set[str] = field(default_factory=set)


class Watcher:
    def __init__(
        self,
        client: api.BluettiCloud,
        opts: WatchOptions,
        notify: Callable[[str, str], None] = lambda t, m: None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.client = client
        self.opts = opts
        self.notify = notify
        self.clock = clock
        self.sleep = sleep
        self.s = _State()

    # ------------------------------------------------------------------ #
    def run(self) -> None:
        o = self.opts
        log.info(
            "Watching %s: keep %s ON (poll %ss, min SOC %s%%). Never turns anything off.",
            o.sn, "+".join(LABELS[t] for t in o.targets), int(o.poll_s), o.min_soc,
        )
        if o.bind_on_start:
            try:
                self.client.bind_devices([o.sn])
            except Exception as e:
                log.warning("bindDevices failed (continuing anyway): %s", e)

        while True:
            done = self.tick()
            if done and o.exit_when_on:
                log.info("All outputs confirmed ON; exiting as requested.")
                return
            self.sleep(self._next_delay())

    def _next_delay(self) -> float:
        now = self.clock()
        if now < self.s.fast_until:
            return self.opts.fast_poll_s
        if self.s.errors_in_row:
            # back off on repeated errors: 60s, 120s, ... capped at 10 min
            return min(600.0, self.opts.poll_s * (2 ** min(self.s.errors_in_row - 1, 4)))
        return self.opts.poll_s

    # ------------------------------------------------------------------ #
    def tick(self) -> bool:
        """One poll cycle. Returns True when every target is reported ON."""
        o, s = self.opts, self.s
        try:
            dev = self.client.get_device(o.sn)
        except AuthError as e:
            s.errors_in_row += 1
            log.error("Auth problem: %s", e)
            if s.errors_in_row == 1:
                self.notify("BLUETTI watch: login needed", str(e))
            return False
        except Exception as e:
            s.errors_in_row += 1
            log.warning("Could not read device state (%s in a row): %s", s.errors_in_row, e)
            return False

        if dev is None:
            s.errors_in_row += 1
            log.warning("Device %s not returned by the cloud. Check the serial with `devices`.", o.sn)
            return False
        s.errors_in_row = 0

        self._log_changes(dev)

        # Only trust SOC when the device is online; offline values are a stale
        # snapshot (e.g. 0% from the moment it shut down).
        soc = _to_int(dev.soc) if dev.online else None
        if soc is not None and soc < o.min_soc:
            log.info("SOC %s%% is below min %s%%; not switching outputs on yet.", soc, o.min_soc)
            return False

        now = self.clock()
        pending = []
        # If the device reports a main power switch that is OFF, turn it on first.
        order = ([api.POWER] if dev.is_on(api.POWER) is False else []) + list(o.targets)
        for code in order:
            state = dev.is_on(code)
            if state is None and code not in s.warned_missing:
                s.warned_missing.add(code)
                log.warning("Device doesn't report %s; will send ON blindly.", code)
            if state is True:
                if o.resend_every_s and now - s.last_sent.get(code, -1e18) >= o.resend_every_s:
                    self._send_on(dev, code, now, reason="periodic re-send")
                continue
            pending.append(code)
            if now - s.last_sent.get(code, -1e18) >= o.command_every_s:
                self._send_on(dev, code, now, reason="reported OFF" if state is False else "state unknown")

        if not pending:
            if not dev.online:
                # While offline the cloud just echoes back the last command it
                # accepted; that is not the device confirming anything.
                log.info("Cloud shows outputs ON but the device is offline; not confirmed yet.")
                return False
            if not s.all_on_announced:
                s.all_on_announced = True
                msg = f"{' + '.join(LABELS[t] for t in o.targets)} ON (battery {dev.soc}%)"
                log.info("CONFIRMED: %s", msg)
                self.notify("BLUETTI: outputs are ON ✅", msg)
            return True

        if s.all_on_announced:
            s.all_on_announced = False
            log.warning("Outputs went OFF again: %s", ", ".join(LABELS[c] for c in pending))
            self.notify("BLUETTI: output went OFF", "Turning it back on…")
        return False

    # ------------------------------------------------------------------ #
    def _send_on(self, dev: api.Device, code: str, now: float, reason: str) -> None:
        s = self.s
        s.last_sent[code] = now
        s.fast_until = now + self.opts.fast_window_s
        try:
            self.client.turn_on(dev.sn, code)
            log.info("→ %s ON accepted by cloud (%s); waiting for device to confirm…", LABELS[code], reason)
        except api.ApiError as e:
            log.warning("→ %s ON not accepted (%s): %s", LABELS[code], reason, e)
            if e.msg_code == 403:
                # "Device does not belong to the current user": the HA binding
                # didn't stick (seen while the device is offline). Bind again so
                # the next attempt can succeed once the device is reachable.
                try:
                    self.client.bind_devices([dev.sn])
                    log.info("   re-bound device to this login after 403")
                except Exception as be:
                    log.warning("   re-bind failed: %s", be)
        except Exception as e:
            log.warning("→ %s ON not accepted (%s): %s", LABELS[code], reason, e)

    def _log_changes(self, dev: api.Device) -> None:
        s = self.s
        if s.last_online is not None and dev.online != s.last_online:
            if dev.online:
                self.notify("BLUETTI is ONLINE", f"Battery {dev.soc}%. Sending ON commands if needed.")
            else:
                self.notify("BLUETTI went offline", "Will keep retrying.")
        s.last_online = dev.online

        snap = (
            f"online={'yes' if dev.online else 'NO'} SOC={dev.soc}% "
            + " ".join(f"{LABELS[c]}={_fmt(dev.is_on(c))}" for c in (api.POWER, api.AC, api.DC) if c in dev.states or c in self.opts.targets)
        )
        if snap != s.last_snapshot:
            log.info("State: %s", snap)
            s.last_snapshot = snap
        else:
            log.debug("State unchanged: %s", snap)


def _fmt(v: bool | None) -> str:
    return "?" if v is None else ("ON" if v else "OFF")


def _to_int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None
