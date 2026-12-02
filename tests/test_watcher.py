import unittest

from bluetti_watch import api
from bluetti_watch.watcher import Watcher, WatchOptions


def dev(online="1", soc=93, ac="0", dc="0", power=None):
    states = [{"fnCode": "SOC", "fnValue": soc}, {"fnCode": "SetCtrlAc", "fnValue": ac},
              {"fnCode": "SetCtrlDc", "fnValue": dc}]
    if power is not None:
        states.append({"fnCode": "SetCtrlPowerOn", "fnValue": power})
    return api.Device.from_api({"sn": "SN", "online": online, "stateList": states})


class FakeClient:
    def __init__(self, devices):
        self.devices = list(devices)
        self.sent = []

    def get_device(self, sn):
        d = self.devices.pop(0) if len(self.devices) > 1 else self.devices[0]
        if isinstance(d, Exception):
            raise d
        return d

    def turn_on(self, sn, code):
        self.sent.append(code)
        return {"msgCode": 0}

    def bind_devices(self, sns):
        return {}


class ForbiddenClient(FakeClient):
    def __init__(self, devices):
        super().__init__(devices)
        self.binds = 0

    def turn_on(self, sn, code):
        self.sent.append(code)
        raise api.ApiError("not yours", 403)

    def bind_devices(self, sns):
        self.binds += 1
        return {}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class WatcherTest(unittest.TestCase):
    def make(self, devices, **kw):
        self.client = FakeClient(devices)
        self.clock = Clock()
        self.notes = []
        return Watcher(self.client, WatchOptions(sn="SN", **kw),
                       notify=lambda t, m: self.notes.append(t), clock=self.clock,
                       sleep=lambda s: setattr(self.clock, "t", self.clock.t + s))

    def test_turns_on_ac_and_dc_then_confirms(self):
        w = self.make([dev(ac="0", dc="0"), dev(ac="1", dc="1")])
        self.assertFalse(w.tick())
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlDc"])
        self.assertTrue(w.tick())
        self.assertEqual(len(self.client.sent), 2)
        self.assertTrue(any("ON" in n for n in self.notes))

    def test_never_sends_anything_but_on_codes(self):
        w = self.make([dev(ac="0", dc="1", power="0")])
        for _ in range(10):
            w.tick()
            self.clock.t += 1000
        self.assertTrue(self.client.sent)
        self.assertTrue(set(self.client.sent) <= api.ALLOWED_ON_CODES)
        self.assertEqual(self.client.sent[0], "SetCtrlPowerOn")
        self.assertNotIn("SetCtrlDc", self.client.sent)  # already ON, left alone

    def test_rate_limits_commands(self):
        w = self.make([dev(ac="0", dc="1")], command_every_s=120)
        w.tick(); self.clock.t += 30; w.tick(); self.clock.t += 30; w.tick()
        self.assertEqual(self.client.sent, ["SetCtrlAc"])
        self.clock.t += 120
        w.tick()
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlAc"])

    def test_min_soc_blocks_commands(self):
        w = self.make([dev(soc=10)], min_soc=20)
        self.assertFalse(w.tick())
        self.assertEqual(self.client.sent, [])

    def test_stale_offline_soc_does_not_block(self):
        w = self.make([dev(online="0", soc=0)], min_soc=20)
        w.tick()
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlDc"])

    def test_sends_even_when_cloud_says_offline(self):
        w = self.make([dev(online="0", ac="0", dc="0")])
        w.tick()
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlDc"])

    def test_errors_back_off_and_recover(self):
        w = self.make([RuntimeError("net"), RuntimeError("net"), dev(ac="1", dc="1")])
        self.assertFalse(w.tick())
        self.assertFalse(w.tick())
        self.assertEqual(w._next_delay(), 120.0)
        self.assertTrue(w.tick())
        self.assertEqual(w._next_delay(), 60.0)

    def test_fast_poll_after_command(self):
        w = self.make([dev(ac="0")])
        w.tick()
        self.assertEqual(w._next_delay(), 10.0)
        self.clock.t += 100
        self.assertEqual(w._next_delay(), 60.0)

    def test_run_exits_when_on(self):
        w = self.make([dev(ac="0", dc="0"), dev(ac="1", dc="1")], exit_when_on=True)
        w.run()
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlDc"])

    def test_turns_back_on_if_output_drops(self):
        w = self.make([dev(ac="1", dc="1"), dev(ac="0", dc="1")])
        self.assertTrue(w.tick())
        self.assertFalse(w.tick())
        self.assertEqual(self.client.sent, ["SetCtrlAc"])

    def test_rebinds_after_403(self):
        w = self.make([dev(ac="0", dc="0")])
        w.client = self.client = ForbiddenClient([dev(ac="0", dc="0")])
        self.assertFalse(w.tick())
        self.assertEqual(self.client.sent, ["SetCtrlAc", "SetCtrlDc"])
        self.assertEqual(self.client.binds, 2)

    def test_offline_echo_is_not_confirmation(self):
        w = self.make([dev(online="0", ac="1", dc="1"), dev(online="1", ac="1", dc="1")])
        self.assertFalse(w.tick())
        self.assertFalse(any("ON" in n for n in self.notes))
        self.assertTrue(w.tick())

    def test_resend_periodically(self):
        w = self.make([dev(ac="1", dc="1")], resend_every_s=1800)
        w.tick()
        self.assertEqual(sorted(self.client.sent), ["SetCtrlAc", "SetCtrlDc"])
        self.clock.t += 60; w.tick()
        self.assertEqual(len(self.client.sent), 2)
        self.clock.t += 1800; w.tick()
        self.assertEqual(len(self.client.sent), 4)


if __name__ == "__main__":
    unittest.main()
