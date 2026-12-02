# bluetti-watch

## Problem: 
Trying to turn the AC or DC on via the phone app and it never resolve. It always timeout and after 24h of trying randomly I could never get the app to respond. So a watcher to do the task for me was needed.

## Solution:

Turns a BLUETTI power station's **AC and DC outputs ON** through the BLUETTI
cloud, and keeps retrying until the device answers. It's built for a remote
AC200PL that shut down after its battery ran flat. Solar has charged it back
up, but the phone app spins forever and can't switch the outputs back on.

**It never turns anything off.** The only command it can send is the value
`1` (ON), and only to `SetCtrlAc`, `SetCtrlDc` and `SetCtrlPowerOn`. Tests
enforce this (`tests/test_api.py::SafetyTest`).

It uses the same cloud API, OAuth client and endpoints as
[BLUETTI's official Home Assistant integration](https://github.com/bluetti-official/bluetti-home-assistant).
It needs only Python 3 from the standard library: nothing to install.

## 1. Log in (once)

```bash
python3 -m bluetti_watch login
```

Your browser opens BLUETTI's own login page. Sign in with the same account as
the phone app; the script never sees your password. It receives only the
OAuth code and saves the token to `~/.config/bluetti-watch/token.json`
(mode 600). The token refreshes itself automatically.

If BLUETTI won't redirect back to `127.0.0.1`, the browser shows an error
page. Copy the **full URL** from the address bar, paste it into the
terminal, and press Enter. If BLUETTI rejects the redirect address outright,
use the address registered for Home Assistant instead, then paste the URL
you end up on:

```bash
python3 -m bluetti_watch login --redirect-uri https://my.home-assistant.io/redirect/oauth
```

After logging in, the script lists your devices with their live state.

## 2. Check the device

```bash
python3 -m bluetti_watch devices
```

```bash
python3 -m bluetti_watch status --raw
```

`online=NO` means BLUETTI's cloud can't reach the unit right now. The battery
percentage shown may then be the last value received, not a live one.

## 3. Run the watcher

```bash
./watch.sh
```

`watch.sh` runs the watcher under `caffeinate` so the Mac stays awake. Keep
the terminal open, or run it in a spare terminal tab. What it does:

- Polls the device every 60 s.
- If AC or DC is reported OFF (or main power is OFF), it sends ON. This
  happens even while the cloud says the device is offline, at most once per
  2 minutes per output. It then polls every 10 s to confirm.
- Shows macOS notifications when the device comes online or goes offline,
  and when the outputs are **confirmed ON ✅**.
- Keeps running afterwards. If an output drops again, it turns it back on.
- Won't switch outputs on while the battery is below `--min-soc` (default
  20%). This saves what's left for the WiFi module.
- Logs to the terminal and to `~/.config/bluetti-watch/watch.log`.

Useful options:

| Option | Meaning |
|---|---|
| `SERIAL` | serial number, if the account has more than one device |
| `--only dc` | only DC/USB (or `--only ac`) |
| `--interval 30` | poll every 30 s |
| `--resend-minutes 30` | also re-send ON every 30 min even if the cloud reports ON (for when the cloud state may be stale) |
| `--exit-when-on` | stop once both are confirmed ON |
| `--min-soc 0` | disable the battery guard |

To send ON once by hand:

```bash
python3 -m bluetti_watch on
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```
