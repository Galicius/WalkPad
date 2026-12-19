"""Exercise a frozen desktop build without scanning or using real hardware."""

import asyncio

from bleak.backends.client import get_platform_client_backend_type
from bleak.backends.scanner import get_platform_scanner_backend_type


async def check(window):
    get_platform_scanner_backend_type()
    get_platform_client_backend_type()
    if not window.pad.sim or window.windowIcon().isNull():
        raise RuntimeError("Demo mode or icon missing")
    async with asyncio.timeout(15):
        window.link.click()
        while not window.start.isEnabled():
            await asyncio.sleep(0.05)
        window.nav[1].click()
        while not window.stats.values.get("steps"):
            await asyncio.sleep(0.05)
        if window.grab().isNull():
            raise RuntimeError("Empty statistics window")
        window.link.click()
        while window.pad.active:
            await asyncio.sleep(0.05)
