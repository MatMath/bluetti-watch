import inspect
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bluetti_watch import api
from bluetti_watch.auth import TokenStore

SAMPLE = {
    "sn": "AC200PL123",
    "name": "Cabin",
    "model": "AC200PL",
    "online": "1",
    "supportNetwork": "1",
    "stateList": [
        {"fnCode": "SOC", "fnName": "Battery", "fnValue": 93, "fnType": "SENSOR"},
        {"fnCode": "SetCtrlAc", "fnName": "AC", "fnValue": "0", "fnType": "SWITCH"},
        {"fnCode": "SetCtrlDc", "fnName": "DC", "fnValue": "1", "fnType": "SWITCH"},
    ],
}


class FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class DeviceTest(unittest.TestCase):
    def test_from_api(self):
        d = api.Device.from_api(SAMPLE)
        self.assertTrue(d.online)
        self.assertEqual(d.soc, "93")
        self.assertFalse(d.is_on(api.AC))
        self.assertTrue(d.is_on(api.DC))
        self.assertIsNone(d.is_on(api.POWER))


class SafetyTest(unittest.TestCase):
    def test_on_command_always_sends_one(self):
        for code in api.ALLOWED_ON_CODES:
            self.assertEqual(api.build_on_command("X", code)["fnValue"], "1")

    def test_rejects_other_codes(self):
        for code in ["SetCtrlWorkMode", "SetCtrlPowerOn-2", "", "SetCtrlAcOff"]:
            with self.assertRaises(api.SafetyError):
                api.build_on_command("X", code)

    def test_no_off_api_exists(self):
        names = [n.lower() for n, _ in inspect.getmembers(api.BluettiCloud)]
        self.assertFalse([n for n in names if "off" in n or "disable" in n])
        self.assertNotIn('"fnValue": "0"', inspect.getsource(api))


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TokenStore(Path(self.tmp.name) / "token.json")
        self.store.save({"access_token": "tok", "refresh_token": "r"})
        self.client = api.BluettiCloud(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_turn_on_posts_fulfillment(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResp({"msgId": "1", "msgCode": 0})) as m:
            self.client.turn_on("SN1", api.AC)
        req = m.call_args[0][0]
        self.assertTrue(req.full_url.endswith("/api/bluiotdata/ha/v1/fulfillment"))
        self.assertEqual(json.loads(req.data), {"sn": "SN1", "fnCode": "SetCtrlAc", "fnValue": "1"})
        self.assertEqual(req.get_header("Authorization"), "tok")
        self.assertEqual(req.get_header("X-app-key"), "19974C15BCCBC91B21A8BA71BF5")

    def test_get_device(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResp({"msgId": "1", "msgCode": 0, "data": [SAMPLE]})) as m:
            d = self.client.get_device("AC200PL123")
        self.assertIn("deviceStates?sns=AC200PL123", m.call_args[0][0].full_url)
        self.assertEqual(d.sn, "AC200PL123")

    def test_uses_regional_host_from_token(self):
        self.store.save({"access_token": "tok", "host": "https://gwde.bluettipower.com"})
        with mock.patch("urllib.request.urlopen", return_value=FakeResp({"msgId": "1", "msgCode": 0, "data": []})) as m:
            self.client.list_devices()
        self.assertTrue(m.call_args[0][0].full_url.startswith("https://gwde.bluettipower.com/api/"))

    def test_get_device_falls_back_to_list_when_unbound(self):
        unbound = {"sn": "AC200PL123", "online": "0", "isBindByCurUser": "0", "stateList": []}
        responses = [FakeResp({"msgId": "1", "msgCode": 0, "data": [unbound]}),
                     FakeResp({"msgId": "2", "msgCode": 0, "data": [SAMPLE]})]
        with mock.patch("urllib.request.urlopen", side_effect=responses):
            d = self.client.get_device("AC200PL123")
        self.assertFalse(d.online)  # live flag wins over the list's
        self.assertEqual(d.soc, "93")

    def test_token_rejected_triggers_refresh_and_retry(self):
        responses = [FakeResp({"msgId": "1", "msgCode": 805}), FakeResp({"msgId": "2", "msgCode": 0, "data": []})]
        with mock.patch("urllib.request.urlopen", side_effect=responses), \
             mock.patch("bluetti_watch.auth.refresh", return_value={"access_token": "new", "refresh_token": "r"}) as r:
            self.assertEqual(self.client.list_devices(), [])
        r.assert_called_once()
        self.assertEqual(self.store.load()["access_token"], "new")

    def test_error_code_raises(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResp({"msgId": "1", "msgCode": 500})):
            with self.assertRaises(api.ApiError):
                self.client.list_devices()


if __name__ == "__main__":
    unittest.main()
