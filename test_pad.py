import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from app import Window
from pad import Controller, Phase, Telemetry, packet

IDLE = bytes.fromhex("f8a200000100000000000000000000000000a3fd")
MOVING = bytes.fromhex("f8a2020a0100000200000000000000000000b1fd")


class TestPad(unittest.TestCase):
    def test_requires_device_address_before_scanning(self):
        for value in ("", "WalkingPad", "01:02:03:04:05:GG"):
            with self.subTest(address=value), patch("pad.ADDRESS", value):
                controller = Controller()
                controller.connect()
                self.assertIsNone(controller.task)
                self.assertEqual(controller.phase, Phase.OFFLINE)
                self.assertIn("WALKPAD_ADDRESS", controller.warning)

    def test_packets(self):
        self.assertEqual(Telemetry.parse(IDLE).phase, Phase.IDLE)
        self.assertEqual(Telemetry.parse(MOVING), Telemetry(2, 10, 1, 2, 0, 0, 0))
        for bad in (
            IDLE[:-1],
            MOVING[:-2] + IDLE[-2:],
            b"0" + IDLE[1:],
            IDLE[:-1] + b"0",
        ):
            self.assertIsNone(Telemetry.parse(bad))
        self.assertEqual(packet(4, 1).hex(), "f7a20401a7fd")
        self.assertEqual(packet(1, 0).hex(), "f7a20100a3fd")

    def test_limits(self):
        pad = Controller(True)
        for speed, delta in [(5, -5), (60, 5)]:
            frame = bytearray(MOVING)
            frame[3] = speed
            frame[-2] = sum(frame[1:-2]) % 256
            pad.receive(frame)
            self.assertFalse(pad.can_adjust(delta))
            self.assertTrue(pad.can_adjust(-delta))
        pad.receive(bytes.fromhex("f8a200000000000000000000000000000000a2fd"))
        self.assertFalse(pad.can_start)

    def test_accelerating(self):
        pad = Controller(True)
        for speed in (0, 7, 12):
            frame = bytearray(MOVING)
            frame[3] = speed
            frame[-2] = sum(frame[1:-2]) % 256
            pad.receive(frame)
            self.assertFalse(pad.can_adjust(5))
            self.assertFalse(pad.can_adjust(-5))
            pad.stop()
            self.assertEqual(pad.pending, (1, 0))
            pad = Controller(True)

    def test_silent_pad(self):
        async def silence():
            c = Controller(True)
            c.sim.exchange = lambda command: b""
            c.connect()
            await asyncio.sleep(3.2)
            self.assertEqual(c.phase, Phase.STALE)
            self.assertFalse(c.can_start)
            c.lost = True
            with self.assertLogs("pad", "ERROR"):
                await c.task
            self.assertEqual(c.phase, Phase.OFFLINE)
            self.assertIn("remote", c.warning)

        asyncio.run(silence())

    def test_window(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))
        self.enterContext(patch("pad.ADDRESS", ""))
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with QEventLoop(app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.exercise())

    def test_close_running_walk(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with QEventLoop(app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.exercise_close_running_walk())

    async def exercise_close_running_walk(self):
        w = Window(True)
        w.show()
        c = w.pad
        c.sim.started = c.sim.last
        c.sim.speed = 35
        commands = []
        exchange = c.sim.exchange

        def record(command):
            commands.append(command)
            return exchange(command)

        c.sim.exchange = record
        w.link.click()

        async def until(predicate):
            async with asyncio.timeout(7):
                while not predicate():
                    await asyncio.sleep(0.04)

        try:
            await until(lambda: c.phase == Phase.RUNNING and w.history.walk)
            self.assertFalse(w.close())
            await until(lambda: not w.isVisible())
            self.assertIn((1, 0), commands)
        finally:
            if c.task and not c.task.done():
                c.task.cancel()
                await asyncio.gather(c.task, return_exceptions=True)
            if w.isVisible():
                w.close()

    async def exercise(self):
        w = Window()
        w.show()
        w.settings.click()
        self.assertTrue(w.pin.isVisible())
        for enabled in (True, False):
            w.pin.click()
            self.assertEqual(bool(w.windowFlags() & Qt.WindowStaysOnTopHint), enabled)
        w.settings.click()
        w.try_demo.click()
        c = w.pad

        async def until(predicate):
            async with asyncio.timeout(6):
                while not predicate():
                    await asyncio.sleep(0.05)

        try:
            self.assertFalse(w.start.isEnabled())
            await until(w.start.isEnabled)
            self.assertIn("Demo", w.heading.text())
            w.start.click()
            await asyncio.sleep(1.1)
            self.assertEqual(c.phase, Phase.IDLE)
            for abort in (True, False):
                QTest.mousePress(w.start, Qt.LeftButton)
                await until(lambda: c.data.state in (7, 8, 9))
                QTest.mouseRelease(w.start, Qt.LeftButton)
                self.assertFalse(w.plus.isEnabled())
                if abort:
                    QTest.keyClick(w, Qt.Key_Escape)
                    await until(w.start.isEnabled)
            await until(w.plus.isEnabled)
            self.assertEqual(c.data.speed, 10)
            w.plus.click()
            self.assertEqual(c.data.speed, 10)
            await until(lambda: c.data.speed == 15)
            await until(w.plus.isEnabled)
            w.stop.clearFocus()
            commands = []
            exchange = c.sim.exchange

            def record(command):
                commands.append(command)
                return exchange(command)

            c.sim.exchange = record
            w.minus.click()
            w.stop.click()
            await until(w.start.isEnabled)
            self.assertEqual(commands[0], (1, 0))
            self.assertNotIn((1, 10), commands)
            w.link.click()
            await until(lambda: c.phase == Phase.OFFLINE)
            self.assertIsNone(c.data)
            await until(w.try_demo.isVisible)
            self.assertEqual(w.link.text().strip(), "Find pad")
            self.assertIsNone(w.pad.sim)
        finally:
            if c.task and not c.task.done():
                c.task.cancel()
                await asyncio.gather(c.task, return_exceptions=True)
            w.close()


if __name__ == "__main__":
    unittest.main()
