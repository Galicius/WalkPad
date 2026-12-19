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
from history import History
from pad import POLL, START, STOP, Controller, Phase, Telemetry


def frame(state, speed=0, target=0, mode=1):
    body = bytes((162, state, speed, mode)) + bytes(9) + bytes((target * 3, 0, 0, 0))
    return b"\xf8" + body + bytes((sum(body) % 256, 253))


class Commands(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = self.enterContext(patch("pad.monotonic", return_value=100))
        self.pad = c = Controller(True)
        self.commands = []
        self.ready = asyncio.Event()
        exchange = c.sim.exchange

        def record(command):
            self.commands.append(command)
            self.ready.set()
            return exchange(command)

        c.sim.exchange = record
        c.sim.started = 80
        c.sim.speed = 35
        c.connect()
        self.addAsyncCleanup(self.shutdown)
        await self.tick()
        self.assertTrue(c.can_pause)

    async def shutdown(self):
        self.pad.task.cancel()
        await asyncio.gather(self.pad.task, return_exceptions=True)

    async def tick(self, dt=1):
        self.clock.return_value += dt
        await asyncio.wait_for(self.ready.wait(), 1)
        self.ready.clear()
        return self.commands[-1]

    async def pause(self):
        c = self.pad
        c.adjust(5)
        c.pause()
        self.assertFalse(c.can_start)
        self.assertEqual(await self.tick(), STOP)
        self.assertEqual(c.phase, Phase.PAUSED)
        self.assertEqual(c.saved_speed, 35)

    async def countdown(self):
        await self.pause()
        self.pad.start()
        self.assertEqual(await self.tick(), START)
        self.assertEqual(await self.tick(), POLL)
        self.assertEqual(await self.tick(), POLL)
        self.assertFalse(self.pad.can_adjust(5))

    async def test_restore_only_after_manual_running(self):
        await self.countdown()
        self.assertEqual(await self.tick(), POLL)
        self.assertEqual(self.pad.data.speed, 10)
        self.assertFalse(self.pad.can_adjust(5))
        self.assertEqual(await self.tick(), (1, 35))
        self.assertEqual(self.pad.data.speed, 35)
        self.assertTrue(self.pad.can_adjust(5))
        self.assertIsNone(self.pad.saved_speed)
        self.assertEqual(await self.tick(), POLL)

    async def test_countdown_and_gradual_start_without_reported_target(self):
        await self.pause()
        readings = iter(
            (
                frame(9),
                frame(8),
                frame(7),
                frame(7),
                frame(2),
                frame(2, 7),
                frame(2, 10),
                frame(2, 35),
            )
        )
        exchange = self.pad.sim.exchange

        def replay(command):
            exchange(command)
            return next(readings)

        self.pad.sim.exchange = replay
        self.pad.start()
        self.assertEqual(await self.tick(), START)
        for _ in range(6):
            self.assertEqual(await self.tick(0.95), POLL)
        self.assertEqual(await self.tick(0.6), (1, 35))
        self.assertEqual(self.pad.phase, Phase.RUNNING)
        self.assertEqual(self.pad.data.speed, 35)

    async def test_remote_stop_before_pause_write_ends_walk(self):
        self.pad.pause()
        self.pad.receive(frame(0))
        self.assertEqual(await self.tick(), STOP)
        self.assertEqual(self.pad.phase, Phase.IDLE)
        self.assertIsNone(self.pad.saved_speed)

    async def test_remote_target_change_at_unchanged_speed(self):
        await self.countdown()
        await self.tick()
        self.pad.receive(frame(2, 10, 15))
        self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)

    async def test_already_at_saved_speed_skips_write(self):
        self.pad.sim.speed = 10
        await self.tick()
        self.pad.pause()
        self.assertEqual(await self.tick(), STOP)
        self.pad.start()
        self.assertEqual(await self.tick(), START)
        for _ in range(4):
            self.assertEqual(await self.tick(), POLL)
        self.assertEqual(self.pad.phase, Phase.RUNNING)
        self.assertEqual(self.pad.data.speed, 10)
        self.assertIsNone(self.pad.saved_speed)

    async def test_stop_overrides_queued_restore(self):
        await self.countdown()
        await self.tick()
        self.pad.stop()
        self.assertEqual(await self.tick(), STOP)
        self.assertEqual(self.pad.phase, Phase.IDLE)
        self.assertIsNone(self.pad.saved_speed)

    async def test_remote_speed_change_cancels_queued_restore(self):
        await self.countdown()
        await self.tick()
        self.pad.sim.speed = 15
        self.pad.receive(frame(2, 15, 15))
        self.assertEqual(await self.tick(), POLL)
        self.assertEqual(self.pad.data.speed, 15)
        self.assertIsNone(self.pad.saved_speed)

    async def test_remote_start_supersedes_unsent_start(self):
        await self.pause()
        self.pad.start()
        self.pad.receive(frame(9, target=10))
        self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)

    async def test_remote_stop_during_countdown(self):
        await self.countdown()
        self.pad.receive(frame(0))
        await self.tick()
        self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)

    async def test_mode_change_cancels_resume(self):
        await self.countdown()
        self.pad.receive(frame(7, target=10, mode=0))
        await self.tick()
        self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)

    async def test_gap_cancels_queued_restore_even_if_notification_arrives_first(self):
        await self.countdown()
        await self.tick()
        self.clock.return_value += 4
        self.pad.receive(frame(2, 10, 10))
        self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)

    async def test_disconnect_forgets_pause(self):
        await self.pause()
        self.pad.disconnect()
        self.assertFalse(self.pad.can_start)
        await asyncio.gather(self.pad.task, return_exceptions=True)
        self.assertEqual(self.pad.phase, Phase.OFFLINE)
        self.assertIsNone(self.pad.saved_speed)

    async def test_unconfirmed_restore_is_not_retried(self):
        await self.countdown()
        await self.tick()
        exchange = self.pad.sim.exchange

        def no_acceleration(command):
            exchange(command)
            return frame(2, 10, 35)

        self.pad.sim.exchange = no_acceleration
        self.assertEqual(await self.tick(), (1, 35))
        self.assertEqual(self.pad.phase, Phase.RESTORING)
        for _ in range(7):
            self.assertEqual(await self.tick(), POLL)
        self.assertIsNone(self.pad.saved_speed)
        self.assertIn("unconfirmed", self.pad.warning)


class Pause(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))

    def test_only_fresh_supported_manual_speed(self):
        c = Controller(True)
        for raw in (
            frame(2, 0),
            frame(2, 7),
            frame(2, 65),
            frame(2, 35, 40),
            frame(2, 35, mode=0),
        ):
            c.receive(raw)
            c.pause()
            self.assertIsNone(c.pending)
        c.receive(frame(2, 35))
        with patch("pad.monotonic", return_value=c.last_frame + 3):
            c.pause()
            self.assertIsNone(c.pending)

    def test_one_walk_with_reset_or_continuing_counters(self):
        h = History()
        self.addCleanup(h.close)
        h.observe(1, Telemetry(2, 35, 1, 90, 20, 100, 35), Phase.RUNNING)
        h.observe(2, Telemetry(2, 35, 1, 91, 21, 102, 35), Phase.RUNNING)
        walk_id = h.walk.id
        for offset, baseline in ((0, 0), (100, 40)):
            idle = Telemetry(0, 0, 1, baseline, baseline, baseline, 0)
            h.observe(offset + 3, idle, Phase.PAUSED)
            self.assertEqual(h.request("Live").result().active, walk_id)
            h.observe(offset + 99, idle, Phase.RESUMING)
            h.observe(offset + 100, Telemetry(7, 0, 1, 0, 0, 0, 10), Phase.RESUMING)
            h.observe(
                offset + 101,
                Telemetry(2, 10, 1, baseline, baseline, baseline, 10),
                Phase.RESTORING,
            )
            h.observe(
                offset + 102,
                Telemetry(2, 35, 1, baseline + 1, baseline + 1, baseline + 2, 35),
                Phase.RUNNING,
            )
        h.observe(203, idle, Phase.PAUSED)
        h.observe(203, idle, Phase.STOPPING)
        snap = h.request("All walks").result()
        self.assertIsNone(snap.active)
        self.assertEqual(len(snap.walks), 1)
        walk = snap.walks[0]
        self.assertEqual(
            (walk.id, walk.seconds, walk.steps, walk.metres), (walk_id, 3, 6, 30)
        )
        self.assertEqual([s.elapsed for s in snap.series], [1, 2, 3])

    def test_home_pause_and_hold(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with QEventLoop(app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.exercise())

    async def exercise(self):
        w = Window(True)
        w.show()
        c = w.pad
        c.sim.started = c.sim.last
        c.sim.speed = 35
        w.link.click()

        async def until(check):
            async with asyncio.timeout(7):
                while not check():
                    await asyncio.sleep(0.04)

        try:
            await until(lambda: w.pause.isVisible() and w.history.walk)
            walk_id = w.history.walk.id
            w.pause.click()
            await until(w.start.isEnabled)
            self.assertIn("Paused", w.status.text())
            self.assertIn("3.5 km/h", w.status.text())
            self.assertIn("resume", w.start.text())
            paused_time = w.home.values["time"]
            QTest.mouseClick(w.start, Qt.LeftButton)
            await asyncio.sleep(1.1)
            self.assertEqual(c.phase, Phase.PAUSED)
            self.assertEqual(w.home.values["time"], paused_time)
            QTest.mousePress(w.start, Qt.LeftButton)
            await until(lambda: c.phase == Phase.RESUMING)
            QTest.mouseRelease(w.start, Qt.LeftButton)
            await until(lambda: w.pause.isVisible() and c.data.speed == 35)
            self.assertEqual(w.history.walk.id, walk_id)
            self.assertGreaterEqual(w.home.values["time"], paused_time)
            w.pause.click()
            await until(w.start.isEnabled)
            total_time = w.home.values["time"]
            w.nav[2].click()
            self.assertIn("Paused", w.live_info.text())
            QTest.keyClick(w, Qt.Key_Escape)
            await until(lambda: c.phase == Phase.IDLE)
            self.assertIsNone(c.saved_speed)
            self.assertIsNone(w.history.walk)
            w.nav[0].click()
            self.assertEqual(w.home.values["time"], total_time)
        finally:
            c.task.cancel()
            await asyncio.gather(c.task, return_exceptions=True)
            w.close()
