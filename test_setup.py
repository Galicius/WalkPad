import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import json
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from PySide6.QtWidgets import QApplication

from app import Window
from history import data_dir
from pad import POLL, SERVICE, Candidate, discover, packet

FIRST = "01:02:03:04:05:AA"
SECOND = "01:02:03:04:05:BB"
IDLE = bytes.fromhex("f8a200000100000000000000000000000000a3fd")
UNKNOWN = bytes.fromhex("f8a203000100000000000000000000000000a6fd")


def advertisement(address, name=None, local=None, services=()):
    device = BLEDevice(address, name, None)
    adv = AdvertisementData(local, {}, {}, list(services), None, -55, ())
    return device, adv


class Setup(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))
        self.enterContext(patch("pad.ADDRESS", ""))
        self.enterContext(patch("pad.ADAPTER", "hci3"))
        self.scan = self.enterContext(patch("pad.BleakScanner.discover"))
        self.nearby = {
            FIRST: advertisement(FIRST, "WalkingPad"),
            SECOND: advertisement(SECOND.lower(), "Walkingpad7"),
        }
        self.scan.return_value = self.nearby

        async def find(matches, **kwargs):
            return next((d for d, ad in self.nearby.values() if matches(d, ad)), None)

        self.find = self.enterContext(
            patch("pad.BleakScanner.find_device_by_filter", side_effect=find)
        )
        self.client_factory = self.enterContext(patch("pad.BleakClient", autospec=True))
        self.client = self.client_factory.return_value
        self.file = data_dir() / "device.json"
        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)

    async def until(self, condition):
        async with asyncio.timeout(3):
            while not condition():
                self.app.processEvents()
                await asyncio.sleep(0.01)

    def open(self, demo=False):
        w = Window(demo)
        w.show()
        self.app.processEvents()
        self.addAsyncCleanup(self.close, w)
        return w

    async def close(self, w):
        if w.isVisible():
            w.close()
            await self.until(lambda: not w.isVisible())

    def seed(self):
        self.file.parent.mkdir(exist_ok=True)
        self.file.write_text(json.dumps({"address": FIRST}))

    def notify(self, data):
        self.client.start_notify.call_args.args[1](None, data)

    async def test_filter_and_adapter(self):
        self.scan.return_value = {
            **self.nearby,
            "duplicate": advertisement(FIRST.lower(), local="Walking PAD"),
            "other": advertisement("11:22:33:44:55:66", "Speaker"),
            "bad": advertisement("ZZ:22:33:44:55:66", "WalkingPad"),
            "unnamed": advertisement("11:22:33:44:55:77", services=[SERVICE.upper()]),
            "named": advertisement("11:22:33:44:55:88", "Pad X", services=["fee7"]),
        }
        self.assertCountEqual(
            await discover(),
            [
                Candidate("Walking PAD", FIRST),
                Candidate("Walkingpad7", SECOND),
                Candidate("WalkingPad", "11:22:33:44:55:77"),
                Candidate("Pad X", "11:22:33:44:55:88"),
            ],
        )
        options = {"bluez": {"adapter": "hci3"}} if sys.platform == "linux" else {}
        self.scan.assert_awaited_once_with(return_adv=True, **options)

    async def test_corebluetooth_identifier_survives_relaunch(self):
        address = "C9A80E85-4D47-4FCD-978C-A2114F9B8FFD"
        self.nearby.clear()
        self.nearby[address] = advertisement(address.lower(), "WalkingPad")
        w = self.open()
        w.setup_action.click()
        await self.until(w.devices.isVisible)
        self.assertEqual(w.devices.currentData(), address)
        w.setup_action.click()
        await self.until(lambda: self.client.write_gatt_char.await_count)
        self.notify(IDLE)
        await self.until(w.start.isEnabled)
        await self.close(w)
        w = self.open()
        self.assertEqual(w.address, address)
        self.assertEqual(w.setup_action.text(), "Connect")

    async def test_choose_validate_and_reconnect(self):
        w = self.open()
        self.assertEqual(w.setup_action.text(), "Find WalkingPad")
        self.scan.assert_not_called()
        w.setup_action.click()
        await self.until(w.devices.isVisible)
        self.find.assert_not_called()
        self.assertEqual(w.devices.count(), 2)
        w.devices.setCurrentIndex(1)
        self.assertIn(SECOND, w.devices.currentText())
        self.assertEqual(w.setup_action.text(), "Connect")
        w.setup_action.click()
        w.try_demo.click()
        await self.until(lambda: self.client.write_gatt_char.await_count)
        self.assertEqual(self.client_factory.call_args.args[0].address.upper(), SECOND)
        if sys.platform == "linux":
            self.assertEqual(self.find.call_args.kwargs["bluez"], {"adapter": "hci3"})
        else:
            self.assertNotIn("bluez", self.find.call_args.kwargs)
        self.notify(b"bad")
        self.notify(UNKNOWN)
        self.assertFalse(self.file.exists())
        self.assertFalse(w.start.isEnabled())
        self.notify(IDLE)
        await self.until(w.start.isEnabled)
        self.assertEqual(json.loads(self.file.read_text()), {"address": SECOND})
        if os.name == "posix":
            self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        await self.close(w)

        w = self.open()
        self.assertEqual(w.setup_action.text(), "Connect")
        self.find.assert_awaited_once()
        w.link.click()
        await self.until(lambda: self.client.write_gatt_char.await_count >= 2)
        self.notify(IDLE)
        await self.until(w.start.isEnabled)
        self.assertEqual(self.client_factory.call_args.args[0].address.upper(), SECOND)
        self.scan.assert_awaited_once()
        await self.close(w)
        for write in self.client.write_gatt_char.await_args_list:
            self.assertEqual(write.args[1], packet(*POLL))

    async def test_change_retry_and_preserve_saved_pad(self):
        self.seed()
        self.nearby.pop(FIRST)
        w = self.open()
        w.settings.click()
        w.change_pad.click()
        await self.until(w.devices.isVisible)
        self.assertEqual(w.devices.count(), 1)
        self.find.assert_not_called()
        self.client.services.get_service.return_value = None
        w.setup_action.click()
        await self.until(lambda: "failed" in w.warning.text())
        self.client.write_gatt_char.assert_not_called()
        self.assertEqual(json.loads(self.file.read_text())["address"], FIRST)
        self.nearby.clear()
        w.setup_action.click()
        await self.until(lambda: "not found" in w.warning.text())
        self.assertTrue(w.rescan.isVisible())
        self.nearby[SECOND] = advertisement(SECOND, "WalkingPad")
        self.client.services.get_service.reset_mock(return_value=True)
        w.rescan.click()
        await self.until(w.devices.isVisible)
        w.setup_action.click()
        await self.until(lambda: self.client.write_gatt_char.await_count)
        w.setup_action.click()
        self.notify(IDLE)
        await self.until(w.devices.isVisible)
        w.cancel_setup.click()
        self.assertEqual(w.device_label.text(), FIRST)
        self.assertEqual(json.loads(self.file.read_text())["address"], FIRST)
        w.change_pad.click()
        await self.until(w.devices.isVisible)
        w.setup_action.click()
        await self.until(lambda: self.client.write_gatt_char.await_count > 1)
        self.notify(IDLE)
        await self.until(w.start.isEnabled)
        self.assertEqual(json.loads(self.file.read_text())["address"], SECOND)
        self.assertFalse(w.change_pad.isEnabled())

    async def test_error_empty_cancel_and_close(self):
        self.file.parent.mkdir()
        self.file.write_text('{"address": "invalid"}')
        self.scan.side_effect = [OSError(), {}]
        w = self.open()
        with self.assertLogs(level="ERROR"):
            w.setup_action.click()
            await self.until(lambda: "Scan failed" in w.warning.text())
        self.assertEqual(w.setup_action.text(), "Scan again")
        w.setup_action.click()
        await self.until(lambda: "No WalkingPads" in w.warning.text())
        self.scan.side_effect = self.wait_for_cancel
        for attempts, closing in enumerate((False, True), 3):
            w.setup_action.click()
            await self.until(
                lambda attempts=attempts: self.scan.await_count == attempts
            )
            self.assertFalse(w.try_demo.isEnabled())
            if closing:
                await self.close(w)
            else:
                w.setup_action.click()
                await self.until(w.try_demo.isEnabled)
                self.assertEqual(w.setup_action.text(), "Find WalkingPad")
        self.find.assert_not_called()
        self.client_factory.assert_not_called()

    async def test_stale_saved_pad_and_unrecognized_telemetry(self):
        self.seed()
        self.nearby.pop(FIRST)
        w = self.open()
        w.link.click()
        await self.until(w.rescan.isVisible)
        w.rescan.click()
        await self.until(w.devices.isVisible)
        with patch("pad.monotonic", return_value=100) as clock:
            w.setup_action.click()
            await self.until(lambda: self.client.write_gatt_char.await_count)
            self.notify(UNKNOWN)
            clock.return_value += 10
            await self.until(w.rescan.isVisible)
        self.assertIn("No WalkingPad status", w.warning.text())
        self.assertEqual(json.loads(self.file.read_text())["address"], FIRST)
        for write in self.client.write_gatt_char.await_args_list:
            self.assertEqual(write.args[1], packet(*POLL))

    async def wait_for_cancel(self, **kwargs):
        await asyncio.Event().wait()

    async def test_demo_and_override(self):
        self.seed()
        with patch("pad.ADDRESS", SECOND):
            w = self.open()
            w.settings.click()
            self.assertFalse(w.change_pad.isVisible())
            w.link.click()
            await self.until(lambda: self.client.write_gatt_char.await_count)
            self.assertEqual(
                self.client_factory.call_args.args[0].address.upper(), SECOND
            )
            self.notify(IDLE)
            await self.until(w.start.isEnabled)
            await self.close(w)
        for demo in (True, False):
            w = self.open(demo)
            (w.link if demo else w.try_demo).click()
            await self.until(w.start.isEnabled)
            await self.close(w)
        self.scan.assert_not_called()
        self.find.assert_awaited_once()
        self.assertEqual(json.loads(self.file.read_text())["address"], FIRST)
