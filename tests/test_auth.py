import tempfile
import time
import unittest
from pathlib import Path

from bluetti_watch import auth


class ParseCallbackTest(unittest.TestCase):
    def test_full_url(self):
        url = "http://127.0.0.1:8765/callback?code=abc123&state=s1"
        self.assertEqual(auth.parse_callback(url, "s1"), "abc123")

    def test_bare_query(self):
        self.assertEqual(auth.parse_callback("?code=xyz&state=s1", "s1"), "xyz")

    def test_server_path(self):
        self.assertEqual(auth.parse_callback("/callback?code=p1&state=s1", "s1"), "p1")

    def test_ha_redirect_url_with_fragment_free_query(self):
        url = "http://homeassistant.local:8123/auth/external/callback?code=c9&state=s1"
        self.assertEqual(auth.parse_callback(url, "s1"), "c9")

    def test_state_mismatch(self):
        with self.assertRaises(auth.AuthError):
            auth.parse_callback("http://x/cb?code=a&state=WRONG", "s1")

    def test_missing_code(self):
        with self.assertRaises(auth.AuthError):
            auth.parse_callback("http://x/cb?state=s1", "s1")

    def test_error_param(self):
        with self.assertRaises(auth.AuthError):
            auth.parse_callback("http://x/cb?error=access_denied&state=s1", "s1")


class TokenTest(unittest.TestCase):
    def test_normalize_plain_and_wrapped(self):
        t = auth._normalize_token({"access_token": "a", "expires_in": 60})
        self.assertAlmostEqual(t["expires_at"], time.time() + 60, delta=2)
        t2 = auth._normalize_token({"msgCode": 0, "data": {"access_token": "b"}})
        self.assertEqual(t2["access_token"], "b")
        with self.assertRaises(auth.AuthError):
            auth._normalize_token({"msgCode": 1})

    def test_store_roundtrip_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            store = auth.TokenStore(Path(d) / "sub" / "token.json")
            self.assertIsNone(store.load())
            store.save({"access_token": "a"})
            self.assertEqual(store.load()["access_token"], "a")
            self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)

    def test_get_access_token_without_expiry_skips_refresh(self):
        with tempfile.TemporaryDirectory() as d:
            store = auth.TokenStore(Path(d) / "token.json")
            store.save({"access_token": "tok"})
            self.assertEqual(auth.get_access_token(store), "tok")

    def test_authorize_url(self):
        url = auth.build_authorize_url("http://127.0.0.1:8765/callback", "st")
        self.assertIn("client_id=HomeAssistant", url)
        self.assertIn("response_type=code", url)
        self.assertIn("state=st", url)


if __name__ == "__main__":
    unittest.main()
