import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from app import Window
from history import data_dir
from test_pause import frame


class SpeedUnitsUI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=folder))
        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)

    async def until(self, condition):
        async with asyncio.timeout(3):
            while not condition():
                self.app.processEvents()
                await asyncio.sleep(0.01)

    def open(self):
        window = Window(True)
        window.resize(930, 650)
        window.pad.receive(frame(2, 50))
        window.refresh()
        window.show()
        self.app.processEvents()
        self.addAsyncCleanup(self.close, window)
        return window

    async def close(self, window):
        window.pad.phase = window.pad.phase.OFFLINE
        window.close()
        await self.until(lambda: not window.isVisible())

    async def test_switch_updates_public_surfaces_and_persists(self):
        window = self.open()
        window.nav[1].click()
        await self.until(lambda: window.stats.values)
        speed_tile = next(tile for tile in window.stats.tiles if tile.key == "speed")
        before_chart = speed_tile.value.points[0][1]
        before_average = next(
            tile.value.text() for tile in window.stats.tiles if tile.key == "avg"
        )
        self.assertIn("km/h", before_average)

        window.settings.click()
        self.assertEqual(window.speed_unit_selector.currentText(), "km/h")
        window.speed_unit_selector.setCurrentText("mph")
        await self.until(
            lambda: speed_tile.title.text() == "Speed · mph"
            and "mph"
            in next(tile.value.text() for tile in window.stats.tiles if tile.key == "avg")
            and speed_tile.value.points
        )

        self.assertEqual(window.speed_unit, "mph")
        self.assertEqual(window.speed.text(), "3.1")
        self.assertEqual(window.speed_unit_label.text(), "mph")
        self.assertEqual(window.plus.text(), "+0.3")
        self.assertIn("3.1 mph", [button.text() for button in window.presets.buttons])
        window.presets.edit()
        self.assertEqual(window.presets.boxes[0].currentData(), 50)
        self.assertEqual(window.presets.boxes[0].currentText(), "3.1 mph")
        self.assertEqual(
            next(tile.title.text() for tile in window.stats.tiles if tile.key == "avg"),
            "Average speed · mph",
        )
        self.assertIn(
            "mph", next(tile.value.text() for tile in window.stats.tiles if tile.key == "avg")
        )
        self.assertAlmostEqual(
            speed_tile.value.points[0][1], before_chart * 0.621371192237334, places=2
        )
        self.assertEqual(
            json.loads((data_dir() / "settings.json").read_text()), {"speed_unit": "mph"}
        )

        reopened = self.open()
        self.assertEqual(reopened.speed_unit_selector.currentText(), "mph")
        self.assertEqual(reopened.speed_unit, "mph")


if __name__ == "__main__":
    unittest.main()
