"""OAuth2 login against BLUETTI's SSO, plus token storage and refresh.

You type your BLUETTI password only into BLUETTI's own login page in your
browser. This script never sees it: it only receives the OAuth `code` that
BLUETTI redirects back with, and swaps it for an access/refresh token.
"""

from __future__ import annotations

import http.server
import json
import logging
import os
import secrets
import select
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

# Refresh this many seconds before the access token actually expires.
REFRESH_MARGIN_S = 300


class AuthError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Token storage
# --------------------------------------------------------------------------- #
class TokenStore:
    def __init__(self, path: Path = config.TOKEN_FILE):
        self.path = Path(path)

    def load(self) -> dict | None:
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return None

    def save(self, token: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(token, f, indent=2)
        os.replace(tmp, self.path)


def _normalize_token(raw: dict) -> dict:
    """Accept either a plain OAuth token response or one wrapped in {data: ...}."""
    token = raw
    if "access_token" not in token and isinstance(raw.get("data"), dict):
        token = raw["data"]
    if "access_token" not in token:
        if "error" in raw:
            raise AuthError(f"BLUETTI refused the login: {raw['error']} ({raw.get('error_description', '')})")
        raise AuthError(f"Token endpoint returned no access_token: {raw}")
    token = dict(token)
    if "expires_in" in token and "expires_at" not in token:
        token["expires_at"] = time.time() + float(token["expires_in"])
    return token


def _token_request(form: dict) -> dict:
    body = urllib.parse.urlencode(
        {**form, "client_id": config.CLIENT_ID, "client_secret": config.CLIENT_SECRET}
    ).encode()
    req = urllib.request.Request(
        config.TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return _normalize_token(json.loads(resp.read()))
    except urllib.error.HTTPError as e:
        raise AuthError(f"Token request failed: HTTP {e.code} {e.read()[:500]!r}") from e


def exchange_code(code: str, redirect_uri: str) -> dict:
    return _token_request(
        {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
    )


def refresh(token: dict) -> dict:
    rt = token.get("refresh_token")
    if not rt:
        raise AuthError("No refresh_token stored; run `login` again.")
    new = _token_request({"grant_type": "refresh_token", "refresh_token": rt})
    # Some servers don't rotate the refresh token; keep the old one then.
    new.setdefault("refresh_token", rt)
    new.setdefault("host", token.get("host"))
    return new


def get_access_token(store: TokenStore, force_refresh: bool = False) -> str:
    """Return a valid access token, refreshing (and saving) it if needed."""
    token = store.load()
    if not token:
        raise AuthError("Not logged in. Run: python3 -m bluetti_watch login")
    expires_at = token.get("expires_at")
    if force_refresh or (expires_at and time.time() > float(expires_at) - REFRESH_MARGIN_S):
        log.info("Refreshing BLUETTI access token")
        token = refresh(token)
        store.save(token)
    return token["access_token"]


# --------------------------------------------------------------------------- #
# Interactive login
# --------------------------------------------------------------------------- #
def build_authorize_url(redirect_uri: str, state: str) -> str:
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": config.CLIENT_ID,
            "redirect_uri": redirect_uri,
            "state": state,
        }
    )
    return f"{config.AUTHORIZE_URL}?{q}"


def parse_callback(url_or_query: str, expected_state: str) -> str:
    """Pull the `code` out of a redirect URL (or bare query string)."""
    s = url_or_query.strip()
    query = s.split("?", 1)[1] if "?" in s else s
    params = urllib.parse.parse_qs(query)
    if "error" in params:
        raise AuthError(f"BLUETTI login returned an error: {params}")
    code = params.get("code", [None])[0]
    if not code:
        raise AuthError("No `code` parameter found in that URL.")
    state = params.get("state", [None])[0]
    if state is not None and state != expected_state:
        raise AuthError("OAuth state mismatch; start the login again.")
    return code


def _start_callback_server(redirect_uri: str, state: str, result: dict, done: threading.Event):
    parsed = urllib.parse.urlparse(redirect_uri)
    host, port, path = parsed.hostname, parsed.port or 80, parsed.path or "/"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if urllib.parse.urlparse(self.path).path != path:
                self.send_response(404)
                self.end_headers()
                return
            try:
                result["code"] = parse_callback(self.path, state)
                msg = "BLUETTI login received. You can close this tab and go back to the terminal."
                self.send_response(200)
            except AuthError as e:
                result["error"] = str(e)
                msg = f"Login failed: {e}"
                self.send_response(400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())
            done.set()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def interactive_login(store: TokenStore, redirect_uri: str, open_browser: bool = True) -> dict:
    state = secrets.token_urlsafe(16)
    url = build_authorize_url(redirect_uri, state)

    parsed = urllib.parse.urlparse(redirect_uri)
    local = parsed.hostname in ("127.0.0.1", "localhost")
    result: dict = {}
    done = threading.Event()
    server = _start_callback_server(redirect_uri, state, result, done) if local else None

    print("\n1) Log in to BLUETTI in your browser (same account as the phone app):\n")
    print(f"   {url}\n")
    sys.stdout.flush()
    if open_browser:
        webbrowser.open(url)
    if local:
        print(f"2) Waiting for BLUETTI to redirect back to {redirect_uri} ...")
        print("   If the browser ends up on an error page instead, copy the FULL URL from")
        print("   its address bar, paste it here and press Enter.\n")
    else:
        print("2) After logging in you'll land on another page. Copy the FULL URL from")
        print("   the address bar (it contains `code=`), paste it here and press Enter.\n")
    sys.stdout.flush()

    try:
        while not done.is_set():
            ready, _, _ = select.select([sys.stdin], [], [], 0.5)
            if ready:
                line = sys.stdin.readline()
                if line.strip():
                    try:
                        result["code"] = parse_callback(line, state)
                    except AuthError as e:
                        print(f"   {e} Try again.")
                        continue
                    done.set()
    finally:
        if server:
            server.shutdown()

    if "error" in result:
        raise AuthError(result["error"])

    token = exchange_code(result["code"], redirect_uri)
    store.save(token)
    return token
