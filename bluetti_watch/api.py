"""Minimal BLUETTI cloud client (same endpoints as the official HA integration).

SAFETY: `turn_on` is the only write method. It refuses any function code that
is not in ALLOWED_ON_CODES and always sends the value "1". There is
deliberately no way to send "0" through this module.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import config
from .auth import TokenStore, get_access_token

log = logging.getLogger(__name__)

# Output switches this tool is allowed to turn ON. Nothing else, ever.
AC = "SetCtrlAc"
DC = "SetCtrlDc"
POWER = "SetCtrlPowerOn"
ALLOWED_ON_CODES = frozenset({AC, DC, POWER})
ON = "1"

# msgCodes meaning the access token was rejected (800/805 from the official
# integration; 803 "invalid access token" observed from the gateway).
TOKEN_REJECTED_CODES = frozenset({800, 803, 805})

COMMAND_TIMEOUT_S = 120


class ApiError(RuntimeError):
    def __init__(self, message: str, msg_code: int | None = None):
        super().__init__(message)
        self.msg_code = msg_code


class SafetyError(RuntimeError):
    """Raised if anything tries to send something other than an ON command."""


@dataclass
class Device:
    sn: str
    name: str | None
    model: str | None
    online: bool
    support_network: bool
    states: dict[str, str] = field(default_factory=dict)
    state_names: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_api(cls, d: dict) -> "Device":
        states, names = {}, {}
        for s in d.get("stateList") or []:
            code = s.get("fnCode")
            if code:
                states[code] = None if s.get("fnValue") is None else str(s.get("fnValue"))
                names[code] = s.get("fnName") or ""
        return cls(
            sn=d.get("sn", ""),
            name=d.get("name"),
            model=d.get("model"),
            online=str(d.get("online")) == "1",
            support_network=str(d.get("supportNetwork")) == "1",
            states=states,
            state_names=names,
        )

    @property
    def soc(self) -> str | None:
        return self.states.get("SOC")

    def is_on(self, code: str) -> bool | None:
        """True/False if the device reports that switch, None if unknown."""
        if code not in self.states:
            return None
        return self.states[code] == ON


def build_on_command(sn: str, fn_code: str) -> dict:
    """The only command payload this package can produce."""
    if fn_code not in ALLOWED_ON_CODES:
        raise SafetyError(f"Refusing to send {fn_code!r}: not an allowed output switch")
    return {"sn": sn, "fnCode": fn_code, "fnValue": ON}


class BluettiCloud:
    def __init__(self, store: TokenStore | None = None, base_url: str | None = None):
        self.store = store or TokenStore()
        self._base_url = base_url.rstrip("/") if base_url else None

    @property
    def base_url(self) -> str:
        """The account's regional data centre (token `host`), else the global gateway.

        Accounts live in one region (e.g. gwde.bluettipower.com for Europe); the
        global gateway answers msgCode 805 for tokens issued to another region.
        """
        if self._base_url:
            return self._base_url
        token = self.store.load() or {}
        return (token.get("host") or config.GATEWAY_BASE).rstrip("/")

    # ------------------------------------------------------------------ #
    def _request(self, method: str, path: str, params=None, body=None, _retry=True, timeout: float = 30) -> dict:
        token = get_access_token(self.store)
        url = f"{self.base_url}{config.SMART_HOME_API}{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        headers = {
            "Authorization": token,
            "x-os": config.X_OS,
            "x-app-key": config.APP_KEY,
            "x-app-ver": config.APP_VER,
            "Accept": "application/json",
        }
        data = None
        if body is not None and method != "GET":
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise ApiError(f"HTTP {e.code} from {path}: {e.read()[:300]!r}", e.code) from e

        code = payload.get("msgCode")
        if code in TOKEN_REJECTED_CODES and _retry:
            log.info("Access token rejected (msgCode %s); refreshing", code)
            get_access_token(self.store, force_refresh=True)
            return self._request(method, path, params, body, _retry=False, timeout=timeout)
        if code != 0:
            raise ApiError(f"{path} returned msgCode={code}: {payload}", code)
        return payload

    # ------------------------------------------------------------------ #
    def list_devices(self) -> list[Device]:
        payload = self._request("GET", "/ha/v2/devices")
        return [Device.from_api(d) for d in payload.get("data") or []]

    def get_device(self, sn: str) -> Device | None:
        """Live state. deviceStates returns no fields until the device is bound to
        this client (bind_devices), so fall back to the device list's fields then."""
        payload = self._request("GET", "/ha/v1/deviceStates", params={"sns": sn})
        live = next((d for d in payload.get("data") or [] if d.get("sn") == sn), None)
        if live and live.get("stateList"):
            return Device.from_api(live)
        listed = next((d for d in self.list_devices() if d.sn == sn), None)
        if listed and live is not None:
            listed.online = str(live.get("online")) == "1"
        return listed

    def bind_devices(self, sns: list[str]) -> dict:
        """Authorize this OAuth client to see/control these devices (one-time)."""
        return self._request("POST", "/ha/v1/bindDevices", body={"bindSnList": sns})

    def turn_on(self, sn: str, fn_code: str) -> dict:
        """Send an ON command for one allowed output switch."""
        cmd = build_on_command(sn, fn_code)
        log.info("Sending ON command: %s", cmd)
        # The cloud holds this request open until the device acknowledges,
        # which took >30s in practice even though the command succeeded.
        return self._request("POST", "/ha/v1/fulfillment", body=cmd, timeout=COMMAND_TIMEOUT_S)
