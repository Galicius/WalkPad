import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import asyncio
import unittest
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from app import Window
from dashboard import DEFAULT, TITLES, layouts, summarize
from history import History, data_dir
from pad import Phase, Telemetry


def sample(sec, steps, m=0, speed=30):
    return Telemetry(2 if speed else 0, speed, 1, sec, m, steps, speed)


class Tests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder.name))

    def test_running_gap_uses_pad_counters(self):
        h = History()
        self.addCleanup(h.close)
        for sec in (0, 1, 4, 5):
            h.observe(sec, sample(sec, sec * 2, speed=50), Phase.RUNNING)
        snap = h.request("All walks").result()
        self.assertEqual([(w.seconds, w.steps) for w in snap.walks], [(5, 10)])
        self.assertEqual([s.elapsed for s in snap.series], [1, 4, 5])

    def test_missing_readings_and_reconnect(self):
        h = History()
        self.addCleanup(h.close)
        h.observe(1, sample(0, 0), Phase.RUNNING)
        h.observe(2, sample(1, 2), Phase.RUNNING)
        before = h.request("Live").result()
        h.observe(2, None, Phase.STALE)
        h.observe(12, None, Phase.OFFLINE)
        h.observe(50, None, Phase.SYNCING)
        h.observe(51, Telemetry(3, 0, 1, 0, 0, 0, None), Phase.UNKNOWN)
        self.assertEqual(h.request("Live").result(), before)
        h.observe(52, sample(17, 33, 2), Phase.RUNNING)
        h.observe(53, sample(17, 34, 3), Phase.RUNNING)
        h.observe(54, sample(17, 34, 3), Phase.RUNNING)
        h.observe(52, sample(17, 33, 2), Phase.RUNNING)
        snap = h.request("Live").result()
        self.assertEqual(snap.active, before.active)
        self.assertEqual(
            [(s.elapsed, s.steps, s.metres) for s in snap.series],
            [(1, 2, 0), (17, 34, 30)],
        )

    def test_stop_and_immediate_reopen(self):
        h = History()
        for sec in range(60):
            h.observe(sec, sample(sec, sec * 2, sec // 10), Phase.RUNNING)
        h.observe(60, sample(60, 120, 6, 0), Phase.IDLE)
        h.close()
        reopened = History()
        self.addCleanup(reopened.close)
        snap = reopened.request("Latest").result()
        self.assertEqual(
            [(w.seconds, w.steps, w.metres) for w in snap.selected], [(60, 120, 60)]
        )
        self.assertEqual(snap.series[-1].elapsed, 60)

    def test_missing_first_readings_after_countdown(self):
        h = History()
        self.addCleanup(h.close)
        h.observe(1, Telemetry(7, 0, 1, 0, 0, 0, 10), Phase.STARTING)
        h.observe(4, None, Phase.STALE)
        h.observe(10, sample(8, 12, 1), Phase.RUNNING)
        h.observe(11, sample(0, 0, 0, 0), Phase.IDLE)
        snap = h.request("All walks").result()
        self.assertEqual(
            [(s.elapsed, s.steps, s.metres) for s in snap.series], [(8, 12, 10)]
        )

    def test_stop_after_gap_retains_final_counters(self):
        h = History()
        self.addCleanup(h.close)
        for start, idle, expected in (
            (0, sample(0, 0, 0, 0), (8, 15, 10)),
            (20, sample(8, 16, 2, 0), (8, 16, 20)),
            (40, sample(13, 25, 2, 0), (13, 25, 20)),
            (60, sample(0, 16, 0, 0), (8, 16, 10)),
        ):
            with self.subTest(idle=idle):
                h.observe(start, sample(0, 0), Phase.RUNNING)
                self.assertIsNone(h.summary)
                h.observe(start + 8, sample(8, 15, 1), Phase.RUNNING)
                walk_id = h.walk.id
                h.observe(start + 8, None, Phase.STALE)
                h.observe(start + 14, idle, Phase.IDLE)
                h.observe(start + 15, sample(0, 0, 0, 0), Phase.IDLE)
                h.observe(start + 16, None, Phase.OFFLINE)
                snap = h.request(walk_id).result()
                self.assertIsNone(snap.active)
                self.assertEqual(snap.selected, [h.summary])
                self.assertEqual(
                    (h.summary.seconds, h.summary.steps, h.summary.metres), expected
                )

    def test_home_holds_totals_after_idle_reset(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        w = Window(True)
        self.addCleanup(w.close)
        for t in (sample(0, 0), sample(8, 15, 1), sample(0, 0, speed=0)):
            w.pad.last_frame = monotonic()
            w.pad.phase, w.pad.data = t.phase, t
            w.refresh()
        self.assertEqual(w.home.values["time"], "00:00:08")
        self.assertEqual(w.home.values["steps"], "15")
        self.assertEqual(w.home.values["km"], "0.01 km")

    def test_new_countdown_after_missed_idle(self):
        h = History()
        self.addCleanup(h.close)
        h.observe(0, sample(0, 0))
        h.observe(1, sample(1, 2))
        h.observe(2, None)
        h.observe(5, Telemetry(9, 0, 1, 0, 0, 0, 10), Phase.STARTING)
        self.assertIsNone(h.request("Live").result().active)
        self.assertIsNone(h.summary)
        h.observe(10, sample(2, 4))
        h.observe(11, sample(3, 6))
        self.assertEqual(len(h.request("All walks").result().walks), 2)

    def test_persistence(self):
        h = History()
        h.observe(1, sample(90, 120, 7))
        h.observe(1.3, sample(90, 121, 7))
        h.observe(2, sample(91, 122, 8))
        h.observe(2, sample(91, 122, 8))
        h.observe(2.4, sample(91, 123, 8))
        h.observe(3, sample(92, 124, 8, 0))
        h.observe(4, sample(92, 124, 8, 0))
        self.assertFalse(h.request("Live").result().selected)
        h.observe(5, sample(0, 0))
        h.observe(6, sample(1, 2))
        h.observe(7, sample(0, 0))
        h.observe(8, sample(1, 1))
        h.observe(12, sample(5, 9))
        h.observe(13, sample(6, 11))
        h.observe(14, None)
        h.observe(15, sample(7, 14))
        h.observe(16, sample(8, 15))
        h.request("All walks").result()
        h.close()
        h = History()
        self.addCleanup(h.close)
        snap = h.request("Today").result()
        # Idle and a counter reset separate walks. The gap and missing packet
        # in the third walk leave its eight seconds and fifteen steps intact.
        self.assertEqual(len(snap.walks), 3)
        values = summarize(snap)
        self.assertEqual(values["time"], "00:00:11")
        self.assertEqual(values["steps"], "21")
        self.assertEqual(values["km"], "0.01 km")
        self.assertEqual(values["pace"], "20:00")
        old = h.request(snap.walks[-1].id).result()
        self.assertEqual([s.steps for s in old.series], [3, 4])

    def test_demo(self):
        h = History(True)
        self.addCleanup(h.close)
        snap = h.request("Last 7 days").result()
        self.assertGreater(len(snap.walks), len(snap.selected))
        self.assertEqual(set(summarize(snap)), set(TITLES))
        self.assertFalse(data_dir().exists())

    def test_failed_storage(self):
        data_dir().touch()
        h = History()
        self.addCleanup(h.close)
        h.observe(1, sample(0, 0))
        h.observe(2, sample(1, 1))
        with self.assertRaises(OSError):
            h.request("Latest").result()
        self.assertTrue(h.error)

    def test_ui(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with QEventLoop(app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.exercise())

    def test_stop_on_every_page(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with QEventLoop(app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.stop_on_every_page())

    async def stop_on_every_page(self):
        w = Window()
        w.show()
        w.try_demo.click()
        c = w.pad
        self.assertIsNotNone(c.sim)

        async def wait_for(phase):
            async with asyncio.timeout(4):
                while c.phase != phase:
                    await asyncio.sleep(0.05)

        try:
            await wait_for(Phase.IDLE)
            for i, tab in enumerate(w.nav):
                tab.click()
                for shortcut in (False, True):
                    c.sim.started = c.sim.last
                    c.sim.speed = 10
                    await wait_for(Phase.RUNNING)
                    w.refresh()
                    stop = w.quick_stop if i else w.stop
                    self.assertTrue(stop.isVisible() and stop.isEnabled())
                    if shortcut:
                        QTest.keyClick(tab, Qt.Key_Escape)
                    else:
                        QTest.mouseClick(stop, Qt.LeftButton)
                    await wait_for(Phase.IDLE)
                    self.assertEqual(c.data.speed, 0)
            w.nav[1].click()
            w.stats.move(0, 2)
            w.link.click()
            await wait_for(Phase.OFFLINE)
            w.refresh()
            self.assertFalse(w.history.demo)
            self.assertFalse(w.history.request("All walks").result().walks)
        finally:
            if c.task and not c.task.done():
                c.task.cancel()
                await asyncio.gather(c.task, return_exceptions=True)
            w.close()
        reopened = Window()
        try:
            self.assertEqual(reopened.stats.tiles[2].key, "steps")
            self.assertFalse(reopened.history.request("All walks").result().walks)
        finally:
            reopened.close()

    async def exercise(self):
        w = Window(True)
        w.show()

        async def until(check):
            async with asyncio.timeout(7):
                while not check():
                    await asyncio.sleep(0.05)

        try:
            w.link.click()
            await until(w.start.isEnabled)
            QTest.mousePress(w.start, Qt.LeftButton)
            w.nav[1].click()
            QTest.mouseRelease(w.start, Qt.LeftButton)
            await until(lambda: w.stats.values)
            self.assertIsNone(w.hold)
            board = w.stats
            first, last = board.tiles[0], board.tiles[2]
            QTest.mousePress(first, Qt.LeftButton)
            QTest.mouseRelease(
                first,
                Qt.LeftButton,
                pos=first.mapFromGlobal(last.mapToGlobal(last.rect().center())),
            )
            self.assertEqual(layouts()[1][2][0], "steps")
            board.add()
            board.replace(board.options.index("speed"))
            board.resize_tile()
            board.transfer_tile()
            self.assertEqual(layouts()[2][-1], ["speed", 1])
            board.reset()
            w.nav[2].click()
            board.select(len(board.tiles) - 1)
            board.remove()
            self.assertEqual(layouts(), DEFAULT)
            w.nav[0].click()
            w.home.select(0)
            w.home.replace(w.home.options.index("pace"))
            self.assertEqual(layouts()[0][0][0], "pace")
            w.home.reset()
            QTest.mousePress(w.start, Qt.LeftButton)
            await until(lambda: w.pad.phase == Phase.STARTING)
            QTest.mouseRelease(w.start, Qt.LeftButton)
            w.nav[2].click()
            board.scope.setCurrentText("Live")
            await until(lambda: board.values.get("speed"))
            self.assertTrue(w.quick_stop.isVisible())
            self.assertIn("1.0 km/h", w.live_info.text())
            board.scope.showPopup()
            QTest.keyClick(board.scope.view(), Qt.Key_Escape)
            await until(w.start.isEnabled)
            w.nav[3].click()
            self.assertTrue(w.quick_stop.isVisible())
            w.link.click()
            await until(lambda: w.pad.phase == Phase.OFFLINE)
        finally:
            if w.pad.task and not w.pad.task.done():
                w.pad.task.cancel()
                await asyncio.gather(w.pad.task, return_exceptions=True)
            w.close()
