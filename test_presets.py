import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from qasync import QEventLoop

from app import Window, load_presets
from history import data_dir
from pad import POLL, STOP, Controller, Phase
from test_pause import frame


class SpeedCommands(unittest.TestCase):
    def test_walkingpad_manual_2_5_kmh(self):
        c = Controller(True)
        c.receive(bytes.fromhex("f8a202190100019400001b00022a4b000000e5fd"))
        self.assertTrue(c.can_pause)
        self.assertTrue(c.can_adjust(5))
        c.set_speed(50)
        self.assertEqual(c.pending, (1, 50))

    def test_only_fresh_steady_manual_running(self):
        c = Controller(True)
        c.set_speed(50)
        self.assertIsNone(c.pending)
        for raw in (
            frame(0),
            frame(9),
            frame(2, 0),
            frame(2, 7),
            frame(2, 65),
            frame(2, 35, 40),
            frame(2, 35, mode=0),
        ):
            c.receive(raw)
            c.set_speed(50)
            self.assertIsNone(c.pending)
        c.receive(frame(2, 35))
        for value in (0, 7, 35, 65, 50.0, "50", True, None):
            c.set_speed(value)
            self.assertIsNone(c.pending)
        with patch("pad.monotonic", return_value=c.last_frame + 3):
            c.set_speed(50)
            self.assertIsNone(c.pending)
        c.set_speed(50)
        c.set_speed(30)
        c.adjust(-5)
        self.assertEqual(c.pending, (1, 50))
        c.pause()
        c.set_speed(30)
        self.assertEqual(c.pending, STOP)
        self.assertEqual(c.saved_speed, 35)

    def test_remote_changes_cancel_pending_speed(self):
        for raw in (frame(2, 30), frame(2, 35, 40), frame(2, 35, mode=0), frame(0)):
            c = Controller(True)
            c.receive(frame(2, 35))
            c.set_speed(50)
            c.receive(frame(2, 35))
            self.assertEqual(c.pending, (1, 50))
            c.receive(raw)
            self.assertIsNone(c.pending)
        c.receive(frame(2, 35))
        c.adjust(5)
        c.receive(frame(2, 35, 30))
        self.assertIsNone(c.pending)


class PresetUI(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))
        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        self.file = data_dir() / "presets.json"

    def window(self):
        w = Window(True)
        self.addCleanup(w.close)
        self.addCleanup(setattr, w.pad, "phase", Phase.OFFLINE)
        w.resize(930, 650)
        w.pad.receive(frame(2, 10))
        w.refresh()
        w.show()
        self.app.processEvents()
        return w

    def click(self, w, text):
        b = next(b for b in w.presets.findChildren(QPushButton) if b.text() == text)
        self.assertTrue(b.isVisible() and b.isEnabled())
        QTest.mouseClick(b, Qt.LeftButton)

    def test_invalid_saved_values_use_defaults(self):
        self.file.parent.mkdir()
        for raw in (
            "bad",
            "null",
            "{}",
            "[5, 10]",
            "[5, 10, 15, 20]",
            '[5, "10", 15]',
            "[5, 10.0, 15]",
            "[5, 12, 15]",
            "[5, 10, 65]",
        ):
            self.file.write_text(raw)
            self.assertEqual(load_presets(), [50, 40, 30])

    def test_cancel_save_reopen(self):
        w = self.window()
        self.click(w, "Edit")
        boxes = w.presets.boxes
        boxes[0].setCurrentIndex(0)
        self.click(w, "Cancel")
        self.assertFalse(self.file.exists())
        self.click(w, "Edit")
        self.assertEqual([box.currentData() for box in boxes], [50, 40, 30])
        for box, speed in zip(boxes, (5, 25, 60)):
            box.setCurrentIndex(box.findData(speed))
        self.click(w, "Save")
        self.assertEqual(json.loads(self.file.read_text()), [5, 25, 60])
        self.assertIsNone(w.pad.pending)
        reopened = self.window()
        self.click(reopened, "2.5 km/h")
        self.assertEqual(reopened.pad.pending, (1, 25))

    def test_failed_save_keeps_previous_speeds(self):
        self.file.mkdir(parents=True)
        w = self.window()
        self.click(w, "Edit")
        w.presets.boxes[0].setCurrentIndex(0)
        self.click(w, "Save")
        w.refresh()
        self.assertIn("could not be saved", w.warning.text())
        self.click(w, "Cancel")
        self.assertIsNone(w.pad.pending)
        self.click(w, "5 km/h")
        self.assertEqual(w.pad.pending, (1, 50))

    def test_stop_with_popup_and_both_editors(self):
        for escape in (True, False):
            w = self.window()
            w.home.select(0)
            self.click(w, "5 km/h")
            self.click(w, "Edit")
            self.app.processEvents()
            self.assertTrue(w.home.choice.isVisible())
            sizes = [w.pages.widget(i).minimumSizeHint() for i in range(w.pages.count())]
            self.assertLessEqual(w.minimumSizeHint().width(), 930, sizes)
            self.assertLessEqual(w.minimumSizeHint().height(), 650, sizes)
            box = w.presets.boxes[-1]
            box.showPopup()
            self.app.processEvents()
            popup = self.app.activePopupWidget()
            stop_top = w.stop.mapToGlobal(w.stop.rect().topLeft()).y()
            self.assertLess(popup.geometry().bottom(), stop_top)
            if escape:
                QTest.keyClick(box.view(), Qt.Key_Escape)
            else:
                point = popup.mapFromGlobal(w.stop.mapToGlobal(w.stop.rect().center()))
                QTest.mouseClick(popup, Qt.LeftButton, pos=point)
            self.assertEqual(w.pad.pending, STOP)
            self.assertIsNone(self.app.activePopupWidget())
            w.hide()

    def test_default_buttons_send_one_absolute_command_each(self):
        with QEventLoop(self.app) as loop:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.exercise())

    async def exercise(self):
        w = Window(True)
        w.show()
        c = w.pad
        c.sim.started = c.sim.last
        c.sim.speed = 10
        with patch.object(c.sim, "exchange", wraps=c.sim.exchange) as exchange:
            w.link.click()
            try:
                async with asyncio.timeout(6):
                    for speed in (50, 40, 30):
                        while not w.plus.isEnabled():
                            await asyncio.sleep(0.04)
                        self.click(w, f"{speed // 10} km/h")
                        self.assertFalse(w.plus.isEnabled())
                        while c.data.speed != speed:
                            await asyncio.sleep(0.04)
                        w.refresh()
                        active = [b.text() for b in w.presets.buttons if b.isChecked()]
                        self.assertEqual(active, [f"{speed // 10} km/h"])
                    self.click(w, "5 km/h")
                    w.pause.click()
                    while c.phase != Phase.PAUSED:
                        await asyncio.sleep(0.04)
                c.set_speed(50)
                self.assertIsNone(c.pending)
                commands = [
                    args[0] for args, _ in exchange.call_args_list if args[0] != POLL
                ]
                self.assertEqual(commands, [(1, 50), (1, 40), (1, 30), STOP])
                self.assertEqual(c.saved_speed, 30)
            finally:
                c.task.cancel()
                await asyncio.gather(c.task, return_exceptions=True)
                w.close()
