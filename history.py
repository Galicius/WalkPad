"""One recorder per data source. All database work runs on its single worker."""

import math
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time
from uuid import uuid4

from pad import Phase, Telemetry


def data_dir():
    if root := os.getenv("XDG_DATA_HOME"):
        return Path(root) / "hojica"
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Hojica"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Hojica"
    return Path.home() / ".local/share/hojica"


@dataclass(frozen=True)
class Sample:
    elapsed: int
    steps: int
    metres: int
    speed: float


@dataclass(frozen=True)
class Walk:
    id: str
    started: float
    seconds: int
    steps: int
    metres: int
    peak: float
    integral: float
    easy: int
    steady: int
    brisk: int

    @property
    def day(self):
        return date.fromtimestamp(self.started)


@dataclass
class Snapshot:
    walks: list[Walk]
    selected: list[Walk]
    series: list[Sample]
    active: str | None


class History:
    def __init__(self, demo=False):
        self.demo = demo
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.db = self.previous = self.walk = None
        self.summary = None
        self.frame = None
        self.phase = None
        self.revision = 0
        self.error = ""

    def open(self):
        if self.db is not None:
            return
        path = ":memory:"
        if not self.demo:
            data_dir().mkdir(parents=True, exist_ok=True)
            path = data_dir() / "walks.sqlite3"
        db = sqlite3.connect(path, timeout=0.25)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS walks(
            id TEXT PRIMARY KEY, started REAL, seconds INTEGER, steps INTEGER,
            metres INTEGER, peak REAL, integral REAL, easy INTEGER, steady INTEGER, brisk INTEGER);
        CREATE TABLE IF NOT EXISTS samples(
            walk TEXT, elapsed INTEGER, steps INTEGER, metres INTEGER, speed REAL,
            PRIMARY KEY(walk,elapsed)) WITHOUT ROWID;
        """)
        self.db = db
        if self.demo:
            self.seed()

    def save(self, w, s):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO walks VALUES(?,?,?,?,?,?,?,?,?,?)", astuple(w)
            )
            self.db.execute(
                "INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?)", (w.id, *astuple(s))
            )

    def seed(self):
        for i in (14, 12, 10, 9, 7, 5, 4, 3, 2, 1):
            start = (datetime.now() - timedelta(days=i)).replace(
                hour=9 + i % 8, minute=15, second=0
            )
            w = Walk(f"demo{i}", start.timestamp(), 0, 0, 0, 0, 0, 0, 0, 0)
            for sec in range(10, 900 + 150 * (i % 7) + 1, 10):
                speed = round(
                    2.9
                    + 0.5 * math.sin(i)
                    + 1.2 * math.sin(sec / 210)
                    + 0.25 * math.sin(sec / 32),
                    1,
                )
                w = advance(
                    w,
                    sec,
                    speed,
                    int((w.integral + speed * 10) / 2.55),
                    round((w.integral + speed * 10) / 3.6),
                )
                self.save(w, Sample(sec, w.steps, w.metres, speed))

    def _finish(self):
        if self.walk:
            self.revision += 1
        self.previous = self.walk = None

    def observe(self, frame: float, t: Telemetry | None, phase: Phase | None = None):
        if (
            t is None
            or t.phase == Phase.UNKNOWN
            or phase in (Phase.STALE, Phase.OFFLINE, Phase.CONNECTING, Phase.SYNCING)
            or (self.frame is not None and frame < self.frame)
        ):
            return

        previous_phase = self.phase
        self.phase = phase
        if frame == self.frame:
            # Stop can release a paused walk without a new packet.
            if phase == Phase.STOPPING and self.previous is None:
                self._finish()
            return

        last_frame = self.frame
        self.frame = frame
        if t.phase == Phase.STARTING:
            if phase == Phase.RESUMING:
                self.previous = None
            else:
                self._finish()
                self.summary = None
                if t.seconds == t.steps == t.distance == 0:
                    self.previous = t
            return

        prev = self.previous
        if t.phase == Phase.IDLE:
            holding = phase in (Phase.PAUSING, Phase.PAUSED, Phase.RESUMING)
            # Ignore a different paused counter set that advanced further
            # than the time available before the break.
            if (
                prev
                and prev.phase == Phase.RUNNING
                and (
                    not holding
                    or t.seconds - prev.seconds <= math.ceil(frame - last_frame)
                )
            ):
                self._advance(prev, t)
            if holding:
                self.previous = None
            else:
                self._finish()
            return

        if (
            prev is None
            or t.seconds < prev.seconds
            or t.steps < prev.steps
            or t.distance < prev.distance
        ):
            # On resume, rebase even if the pad kept its counters. The
            # first running packet after a break must exclude the break.
            if previous_phase != Phase.RESUMING and phase not in (
                Phase.RESUMING,
                Phase.RESTORING,
            ):
                self._finish()
                self.summary = None
        elif not self.walk and t.seconds == prev.seconds:
            # Keep same-second increments until we have a positive duration.
            return
        else:
            self._advance(prev, t)
        self.previous = t

    def _advance(self, prev, t):
        # Idle can clear one or all counters on the final packet.
        dt = max(0, t.seconds - prev.seconds)
        if not dt and not self.walk:
            return
        w = self.walk or Walk(uuid4().hex, time() - dt, 0, 0, 0, 0, 0, 0, 0, 0)
        speed = (t.speed if t.phase == Phase.RUNNING else prev.speed) / 10
        w = advance(
            w,
            w.seconds + dt,
            speed,
            w.steps + max(0, t.steps - prev.steps),
            w.metres + 10 * max(0, t.distance - prev.distance),
        )
        if w != self.walk or (t.phase == Phase.RUNNING and t.speed != prev.speed):
            self.executor.submit(
                self.record, w, Sample(w.seconds, w.steps, w.metres, speed)
            )
            self.revision += 1
            self.summary = self.walk = w

    def record(self, w, s):
        try:
            self.open()
            self.save(w, s)
        except (OSError, sqlite3.Error):
            self.error = "Recording failed. Check local storage."

    def request(self, scope, transform=lambda snapshot: snapshot):
        active = self.walk.id if self.walk else None
        return self.executor.submit(lambda: transform(self.read(scope, active)))

    def read(self, scope, active):
        self.open()
        walks = [
            Walk(*row)
            for row in self.db.execute("SELECT * FROM walks ORDER BY started DESC")
        ]
        today = date.today()
        if scope in ("Today", "Last 7 days", "Last 30 days", "All walks"):
            days = {"Today": 1, "Last 7 days": 7, "Last 30 days": 30}.get(scope)
            selected = [
                w for w in walks if days is None or 0 <= (today - w.day).days < days
            ]
        elif scope == "Live":
            selected = [w for w in walks if w.id == active]
        elif scope == "Latest":
            selected = walks[:1]
        else:
            selected = [w for w in walks if w.id == scope]
        series = []
        if selected:
            series = [
                Sample(*row)
                for row in self.db.execute(
                    "SELECT elapsed,steps,metres,speed FROM samples WHERE walk=? ORDER BY elapsed",
                    (selected[0].id,),
                )
            ]
        return Snapshot(walks, selected, series, active)

    def close(self):
        self.executor.submit(lambda: self.db and self.db.close())
        self.executor.shutdown(wait=True)


def advance(w, sec, speed, steps, metres):
    dt = sec - w.seconds
    return Walk(
        w.id,
        w.started,
        sec,
        steps,
        metres,
        max(speed, w.peak),
        w.integral + dt * speed,
        w.easy + dt * (speed < 2),
        w.steady + dt * (2 <= speed < 4),
        w.brisk + dt * (speed >= 4),
    )
