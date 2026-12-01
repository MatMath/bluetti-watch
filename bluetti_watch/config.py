"""Static configuration for the BLUETTI cloud.

Values come from BLUETTI's official, open-source Home Assistant integration
(github.com/bluetti-official/bluetti-home-assistant, profile/application.yaml).
"""

import os
from pathlib import Path

SSO_BASE = "https://sso.bluettipower.com"
GATEWAY_BASE = "https://gw.bluettipower.com"

AUTHORIZE_URL = f"{SSO_BASE}/oauth2/grant"
TOKEN_URL = f"{SSO_BASE}/oauth2/token"

# OAuth client registered by BLUETTI for Home Assistant.
CLIENT_ID = "HomeAssistant"
CLIENT_SECRET = "SG9tZUFzc2lzdGFudA=="

# Headers the cloud expects on every API call.
APP_KEY = "19974C15BCCBC91B21A8BA71BF5"
APP_VER = "1.0.6"
X_OS = "open"

SMART_HOME_API = "/api/bluiotdata"

# Where the OAuth token is kept (outside the repo, chmod 600).
STATE_DIR = Path(os.environ.get("BLUETTI_WATCH_HOME", Path.home() / ".config" / "bluetti-watch"))
TOKEN_FILE = STATE_DIR / "token.json"

DEFAULT_REDIRECT_URI = "http://127.0.0.1:8765/callback"
HA_REDIRECT_URI = "https://my.home-assistant.io/redirect/oauth"
