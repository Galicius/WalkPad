import asyncio
import logging
import os
import re
import sys
from dataclasses import dataclass
from enum import Enum, auto
from time import monotonic

from bleak import BleakClient, BleakScanner
from bleak.uuids import normalize_uuid_str

logger = logging.getLogger(__name__)
ADDRESS = os.getenv("WALKPAD_ADDRESS", "").strip().upper()
ADAPTER = os.getenv("WALKPAD_ADAPTER", "hci0")
SERVICE, RX, TX = map(normalize_uuid_str, ("fee7", "fe01", "fe02"))
POLL, START, STOP = (0, 0), (4, 1), (1, 0)
SPEEDS = range(5, 61, 5)
DEFAULT_SPEED = 10


def normalize_address(value: str) -> str:
    address = value.strip().upper()
    mac = r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}"
    uuid = r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}"
    return address if re.fullmatch(f"{mac}|{uuid}", address) else ""


def scan_options():
    return {"bluez": {"adapter": ADAPTER}} if sys.platform == "linux" else {}


@dataclass(frozen=True)
class Candidate:
    name: str
    address: str


async def discover() -> list[Candidate]:
    devices = await BleakScanner.discover(return_adv=True, **scan_options())
    candidates = {}
    for device, adv in devices.values():
        address = normalize_address(device.address)
        if not address:
            continue
        names = [
            name.strip()
            for name in (adv.local_name, device.name)
            if name and name.strip()
        ]
        name = next(
            (n for n in names if re.search(r"\bwalking\s*pad", n, re.IGNORECASE)), None
        )
        if not name and not any(
            u.lower() in ("fee7", SERVICE) for u in adv.service_uuids
        ):
            continue
        candidates[address] = Candidate(
            name or next(iter(names), "WalkingPad"), address
        )
    return sorted(candidates.values(), key=lambda c: (c.name.casefold(), c.address))


class Phase(Enum):
    OFFLINE = auto()
    CONNECTING = auto()
    SYNCING = auto()
    IDLE = auto()
    STARTING = auto()
    RUNNING = auto()
    PAUSING = auto()
    PAUSED = auto()
    RESUMING = auto()
    RESTORING = auto()
    STOPPING = auto()
    UNKNOWN = auto()
    STALE = auto()


@dataclass(frozen=True)
class Telemetry:
    state: int
    speed: int  # tenths of km/h
    mode: int
    seconds: int
    distance: int  # hundredths of km
    steps: int
    target: int | None

    @classmethod
    def parse(cls, raw):
        if (
            len(raw) != 20
            or raw[:2] != b"\xf8\xa2"
            or raw[-1] != 253
            or sum(raw[1:-2]) % 256 != raw[-2]
        ):
            return None
        # The pad reports the target in 1/30 km/h and belt speed in 1/10 km/h.
        target, remainder = divmod(raw[14], 3)
        return cls(
            *raw[2:5],
            *(int.from_bytes(raw[i : i + 3]) for i in (5, 8, 11)),
            target if not remainder else None,
        )

    @property
    def phase(self):
        if self.state in (7, 8, 9):
            return Phase.STARTING
        if self.state == 2:
            return Phase.RUNNING
        if self.state == self.speed == 0:
            return Phase.IDLE
        return Phase.UNKNOWN


def packet(key, value):
    return bytes((247, 162, key, value, 162 + key + value, 253))


class Simulator:
    def __init__(self):
        self.started = None
        self.speed = 0
        self.elapsed = self.km = 0
        self.last = monotonic()

    def exchange(self, command):
        now = monotonic()
        if self.started is not None:
            delta = max(0, now - max(self.last, self.started))
            self.elapsed += delta
            self.km += delta * self.speed / 36000
        self.last = now
        if command == START:
            self.started = now + 3
            self.speed = DEFAULT_SPEED
            self.elapsed = self.km = 0
        elif command == STOP:
            self.started = None
            self.speed = 0
        elif command[0] == 1:
            self.speed = command[1]
        state = 0
        if self.started is not None:
            state = 2 if now >= self.started else 7 + int(self.started - now - 1e-6)
        body = bytes((162, state, self.speed if state == 2 else 0, 1))
        for value in (self.elapsed, self.km * 100, self.km * 1400):
            body += int(value).to_bytes(3)
        body += bytes((self.speed * 3, 0, 0, 0))
        return b"\xf8" + body + bytes((sum(body) % 256, 253))


class Controller:
    def __init__(self, demo=False):
        self.sim = Simulator() if demo else None
        self.phase = Phase.OFFLINE
        self.data = self.pending = self.task = None
        self.warning = ""
        self.last_frame = 0
        self.sent_at = None
        self.lost = False
        self.saved_speed = None

    @property
    def active(self):
        return self.task is not None and not self.task.done()

    @property
    def busy(self):
        return self.can_stop and self.phase not in (Phase.IDLE, Phase.PAUSED)

    @property
    def can_stop(self):
        return self.phase not in (Phase.OFFLINE, Phase.CONNECTING, Phase.SYNCING)

    @property
    def can_start(self):
        return (
            self.phase in (Phase.IDLE, Phase.PAUSED)
            and self.data.mode == 1
            and self.fresh
        )

    @property
    def fresh(self):
        return not self.lost and monotonic() - self.last_frame < 3

    def start(self):
        if self.can_start:
            self.pending = START
            self.phase = (
                Phase.RESUMING if self.phase == Phase.PAUSED else Phase.STARTING
            )

    def stop(self):
        self.saved_speed = None
        if self.can_stop:
            self.pending = STOP
            self.phase = Phase.STOPPING
            self.sent_at = None

    @property
    def can_pause(self):
        return (
            self.phase == Phase.RUNNING
            and self.fresh
            and self.data.mode == 1
            and self.data.speed in SPEEDS
            and self.data.target in (0, self.data.speed)
        )

    def pause(self):
        if self.can_pause:
            self.saved_speed = self.data.speed
            self.pending = STOP
            self.phase = Phase.PAUSING
            self.sent_at = None

    def can_set_speed(self, speed):
        return (
            self.can_pause
            and self.pending is None
            and type(speed) is int
            and speed in SPEEDS
            and speed != self.data.speed
        )

    def set_speed(self, speed):
        if self.can_set_speed(speed):
            self.pending = (1, speed)

    def _adjusted_speed(self, delta):
        if self.data is not None and delta in (-5, 5):
            return self.data.speed + delta
        return None

    def can_adjust(self, delta):
        return self.can_set_speed(self._adjusted_speed(delta))

    def adjust(self, delta):
        self.set_speed(self._adjusted_speed(delta))

    def _expire(self, now):
        if now - self.last_frame >= 3:
            self.saved_speed = None
            if self.phase == Phase.PAUSING:
                self.phase = Phase.STOPPING
            if self.phase != Phase.STOPPING:
                self.phase = Phase.STALE
                self.pending = self.sent_at = None
        if self.sent_at is not None and now - self.sent_at > 6:
            self.phase = Phase.STALE
            self.saved_speed = self.pending = self.sent_at = None
            self.warning = "Command unconfirmed. Use the physical remote."

    def _continue_resume(self, previous: Telemetry, data: Telemetry) -> bool:
        if data.target is None or previous.target is None:
            return False
        # A remote start before our write, or without an observed countdown,
        # never authorizes a speed change.
        if self.phase == Phase.RESUMING:
            if data.phase == Phase.IDLE:
                return previous.phase == Phase.IDLE and data.target in (
                    0,
                    previous.target,
                )
            if self.sent_at is None:
                return False
            if data.phase == Phase.STARTING:
                return previous.phase == Phase.IDLE or (
                    previous.phase == Phase.STARTING
                    and data.state <= previous.state
                    and data.target == previous.target
                )
            if data.phase != Phase.RUNNING or previous.phase == Phase.IDLE:
                return False
            startup = previous.target or DEFAULT_SPEED
            if (
                startup not in SPEEDS
                or data.target not in (previous.target, startup)
                or not previous.speed <= data.speed <= startup
            ):
                return False
            if data.speed < startup:
                return True
            if data.speed != self.saved_speed:
                self.sent_at = None
                self.pending = (1, self.saved_speed)
                self.phase = Phase.RESTORING
                return True
            return False

        if data.phase != Phase.RUNNING or data.speed == self.saved_speed:
            return False
        if self.pending:
            return data.speed == previous.speed and data.target == previous.target
        # Once written, accept only progress toward the requested speed. Never retry.
        low, high = sorted((previous.speed, self.saved_speed))
        return low <= data.speed <= high and data.target in (
            previous.target,
            self.saved_speed,
        )

    def receive(self, raw):
        data = Telemetry.parse(raw)
        if data is None or self.lost:
            return
        if self.phase == Phase.SYNCING and data.phase == Phase.UNKNOWN:
            return
        now = monotonic()
        self._expire(now)
        previous = self.data
        self.data = data
        self.last_frame = now
        if self.phase == Phase.PAUSING and (
            data.mode != 1
            or data.phase == Phase.STARTING
            or data.speed > previous.speed
            or data.target not in (0, previous.target)
            or (
                self.pending == STOP
                and (data.phase != Phase.RUNNING or data.speed != previous.speed)
            )
        ):
            self.saved_speed = None
            self.phase = Phase.STOPPING
        if self.pending == STOP:
            return
        if self.phase in (Phase.STOPPING, Phase.PAUSING):
            if data.phase != Phase.IDLE or self.sent_at is None:
                return
            if self.phase == Phase.PAUSING:
                self.phase = Phase.PAUSED
                self.sent_at = None
                return
        elif self.phase == Phase.PAUSED:
            if (
                data.mode == 1
                and data.phase == Phase.IDLE
                and data.target in (0, previous.target)
            ):
                return
        elif self.phase in (Phase.RESUMING, Phase.RESTORING):
            if data.mode == 1 and self._continue_resume(previous, data):
                return
            if data.phase == Phase.RUNNING and data.speed != self.saved_speed:
                self.warning = "Speed changed. Automatic restore canceled."
            self.pending = None
        elif self.phase == Phase.STARTING and data.phase == Phase.IDLE:
            if self.pending == START and data.mode != 1:
                self.pending = None
            elif self.pending == START or self.sent_at is not None:
                return
        self.saved_speed = None
        if (
            data.phase != Phase.RUNNING
            or data.mode != 1
            or self.pending == START
            or (
                self.pending
                and (previous.speed != data.speed or previous.target != data.target)
            )
        ):
            self.pending = None
        if data.phase == Phase.IDLE:
            self.warning = ""
        self.phase = data.phase
        self.sent_at = None

    def connect(self, address="", *, on_verified=None):
        if self.active:
            return
        address = normalize_address(ADDRESS or address)
        if not self.sim and not address:
            self.warning = (
                "Set WALKPAD_ADDRESS to your pad’s Bluetooth identifier and relaunch."
            )
            return
        self.warning = ""
        self.phase = Phase.CONNECTING
        self.lost = False
        self.task = asyncio.create_task(self._session(address, on_verified))
        self.task.add_done_callback(self._finished)

    def _finished(self, task):
        if self.task is task:
            self.phase = Phase.OFFLINE

    def disconnect(self):
        if self.task and not self.busy:
            self.saved_speed = None
            self.lost = True
            self.task.cancel()

    async def _session(self, address, on_verified):
        client = None
        try:
            if self.sim:
                await self._drive(None)
                return
            device = await BleakScanner.find_device_by_filter(
                lambda d, ad: d.address.upper() == address,
                timeout=9,
                **scan_options(),
            )
            if device is None:
                self.warning = "WalkingPad not found. Check power and Bluetooth."
                return

            session = self.task

            def lost(source):
                if source is client and self.task is session:
                    self.lost = True
                    self.saved_speed = self.pending = None

            client = BleakClient(device, disconnected_callback=lost, timeout=10)
            await client.connect()
            service = client.services.get_service(SERVICE)
            if not service or not all(service.get_characteristic(c) for c in (RX, TX)):
                self.warning = "Connection failed. This device lacks the WalkingPad controls. Choose another pad."
                return

            def notify(_, raw):
                nonlocal on_verified
                if self.task is session and self.phase not in (
                    Phase.OFFLINE,
                    Phase.CONNECTING,
                ):
                    self.receive(raw)
                    if on_verified and self.data is not None and not self.lost:
                        on_verified(address)
                        on_verified = None

            await client.start_notify(RX, notify)
            await self._drive(client)
        except Exception:
            logger.exception("WalkingPad session failed")
            self.warning = (
                "Connection lost. Use the physical remote."
                if self.busy
                else ("Connection failed. Check Bluetooth and close other pad apps.")
            )
        finally:
            self.phase = Phase.OFFLINE
            self.data = self.pending = self.sent_at = self.saved_speed = None
            if client:
                try:
                    await asyncio.wait_for(client.disconnect(), 3)
                except Exception:
                    logger.exception("Disconnect failed")

    async def _drive(self, client):
        self.phase = Phase.SYNCING
        self.warning = ""
        self.last_frame = monotonic()
        next_poll = next_write = 0
        while not self.lost:
            now = monotonic()
            if self.phase != Phase.SYNCING or self.sim:
                self._expire(now)
            if now - self.last_frame > 9 and not self.pending:
                if self.phase == Phase.SYNCING:
                    self.warning = "No WalkingPad status received. Check the pad or scan again."
                    return
                break
            if now >= next_write and (self.pending or now >= next_poll):
                command = self.pending or POLL
                self.pending = None
                if command == POLL:
                    next_poll = now + 0.8
                elif command in (START, STOP) or self.phase == Phase.RESTORING:
                    self.sent_at = now
                if self.sim:
                    self.receive(self.sim.exchange(command))
                else:
                    await asyncio.wait_for(
                        client.write_gatt_char(TX, packet(*command), response=False), 2
                    )
                next_write = monotonic() + 0.55
            await asyncio.sleep(0.035)
        raise ConnectionError("WalkingPad disconnected or silent")
