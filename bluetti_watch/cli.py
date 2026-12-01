"""Command line: python3 -m bluetti_watch <command>"""

from __future__ import annotations

import argparse
import logging
import sys

from . import api, config
from .auth import AuthError, TokenStore, interactive_login
from .notify import notify
from .watcher import LABELS, Watcher, WatchOptions

log = logging.getLogger("bluetti_watch")

TARGETS = {"ac": api.AC, "dc": api.DC}


def _setup_logging(verbose: bool) -> None:
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(fmt)
    fh = logging.FileHandler(config.STATE_DIR / "watch.log")
    fh.setFormatter(fmt)
    root.handlers[:] = [out, fh]


def _resolve_sn(client: api.BluettiCloud, sn: str | None) -> str:
    if sn:
        return sn
    devices = client.list_devices()
    if len(devices) == 1:
        return devices[0].sn
    if not devices:
        sys.exit("No devices on this account. Run `devices` to check, or pass the serial number.")
    sys.exit("Several devices found; pass the serial number:\n" + "\n".join(f"  {d.sn}  {d.model}" for d in devices))


def _print_device(d: api.Device) -> None:
    def fmt(code):
        v = d.is_on(code)
        return "?" if v is None else ("ON" if v else "OFF")

    print(f"{d.sn}  model={d.model}  name={d.name}  online={'yes' if d.online else 'NO'}  "
          f"cloud-control={'yes' if d.support_network else 'no'}")
    print(f"    SOC={d.soc}%  AC={fmt(api.AC)}  DC={fmt(api.DC)}  Power={fmt(api.POWER)}")


# --------------------------------------------------------------------------- #
def cmd_login(args) -> None:
    store = TokenStore()
    token = interactive_login(store, args.redirect_uri, open_browser=not args.no_browser)
    print(f"\nLogged in. Token saved to {store.path}")
    if token.get("host"):
        print(f"Account data centre: {token['host']}")
    client = api.BluettiCloud(store)
    devices = client.list_devices()
    print(f"\n{len(devices)} device(s) on this account:")
    for d in devices:
        _print_device(d)


def cmd_devices(args) -> None:
    for d in api.BluettiCloud().list_devices():
        _print_device(d)


def cmd_status(args) -> None:
    client = api.BluettiCloud()
    sn = _resolve_sn(client, args.sn)
    d = client.get_device(sn)
    if d is None:
        sys.exit(f"Device {sn} not returned by the cloud.")
    _print_device(d)
    if args.raw:
        for code, value in sorted(d.states.items()):
            print(f"    {code:<28} {value!s:<10} {d.state_names.get(code, '')}")


def cmd_on(args) -> None:
    client = api.BluettiCloud()
    sn = _resolve_sn(client, args.sn)
    for t in args.only:
        code = TARGETS[t]
        try:
            client.turn_on(sn, code)
            print(f"{LABELS[code]} ON: accepted by cloud")
        except api.ApiError as e:
            print(f"{LABELS[code]} ON: not accepted: {e}")


def cmd_watch(args) -> None:
    client = api.BluettiCloud()
    sn = _resolve_sn(client, args.sn)
    opts = WatchOptions(
        sn=sn,
        targets=tuple(TARGETS[t] for t in args.only),
        poll_s=args.interval,
        min_soc=args.min_soc,
        resend_every_s=args.resend_minutes * 60,
        exit_when_on=args.exit_when_on,
    )
    Watcher(client, opts, notify=(lambda t, m: None) if args.no_notify else notify).run()


# --------------------------------------------------------------------------- #
def main(argv=None) -> None:
    p = argparse.ArgumentParser(
        prog="bluetti_watch",
        description="Turn a BLUETTI power station's AC/DC outputs ON via the BLUETTI cloud. Never turns anything off.",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("login", help="log in to your BLUETTI account (opens browser)")
    s.add_argument("--redirect-uri", default=config.DEFAULT_REDIRECT_URI,
                   help=f"OAuth redirect URI (default {config.DEFAULT_REDIRECT_URI}; "
                        f"fallback: {config.HA_REDIRECT_URI})")
    s.add_argument("--no-browser", action="store_true", help="just print the login URL")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("devices", help="list devices on the account")
    s.set_defaults(func=cmd_devices)

    s = sub.add_parser("status", help="show live state of a device")
    s.add_argument("sn", nargs="?")
    s.add_argument("--raw", action="store_true", help="show every state field")
    s.set_defaults(func=cmd_status)

    only = dict(nargs="+", choices=sorted(TARGETS), default=["ac", "dc"], metavar="{ac,dc}",
                help="which outputs (default: ac dc)")

    s = sub.add_parser("on", help="send ON once for AC/DC")
    s.add_argument("sn", nargs="?")
    s.add_argument("--only", **only)
    s.set_defaults(func=cmd_on)

    s = sub.add_parser("watch", help="keep retrying until AC/DC are ON, and keep them on")
    s.add_argument("sn", nargs="?")
    s.add_argument("--only", **only)
    s.add_argument("--interval", type=float, default=60, help="poll interval seconds (default 60)")
    s.add_argument("--min-soc", type=int, default=20,
                   help="don't switch outputs on below this battery %% (default 20)")
    s.add_argument("--resend-minutes", type=float, default=0,
                   help="also re-send ON every N minutes even if reported ON (default off)")
    s.add_argument("--exit-when-on", action="store_true", help="stop once outputs are confirmed ON")
    s.add_argument("--no-notify", action="store_true", help="no macOS notifications")
    s.set_defaults(func=cmd_watch)

    args = p.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        args.func(args)
    except AuthError as e:
        sys.exit(f"Auth error: {e}")
    except KeyboardInterrupt:
        print("\nStopped.")
