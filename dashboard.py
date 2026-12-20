import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from history import Snapshot, data_dir
from units import convert_speed, speed_unit_title, speed_value, speed_zones

STYLE = """
QFrame#tile { background:#232324; border-radius:12px }
QFrame#tile:hover { background:#2b2b2d }
QFrame#tile[selected="true"] { border:1px solid #ff8585 }
QLabel#muted { color:#bdbdbf; font-size:13px }
QPushButton#tool, QComboBox { background:#303032; border:1px solid transparent; border-radius:9px; height:32px; padding:0 10px; font-size:13px }
QPushButton#tool:hover, QPushButton#tool:checked { background:#515153 }
QComboBox { combobox-popup:0; padding-right:30px }
QComboBox:hover { background:#39393c }
QComboBox:focus, QPushButton#tool:focus { border-color:#858589 }
QComboBox::drop-down { subcontrol-origin:padding; subcontrol-position:center right; width:30px; border:none; background:transparent }
QComboBox::down-arrow { image:url("CHEVRON"); width:12px; height:12px }
QComboBox QListView { background:#29292b; color:#eee; border:1px solid #49494c; border-radius:10px; padding:4px; outline:0 }
QComboBox QListView::item { min-height:28px; padding:0 8px; border-radius:6px }
QComboBox QListView::item:selected { background:#49494c; color:white }
QScrollArea, QWidget#canvas { background:transparent; border:none }
QScrollBar:vertical { width:7px; background:transparent }
QScrollBar::handle:vertical { background:#505052; border-radius:3px; min-height:25px }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0 }
""".replace("CHEVRON", (Path(__file__).with_name("assets") / "chevron.svg").as_posix())

METRICS = {
    "time": "Time",
    "steps": "Steps",
    "km": "Distance",
    "avg": "Average speed",
    "peak": "Top speed",
    "pace": "Average pace / km",
    "cad": "Steps / min",
    "length": "Step length",
    "count": "Walks",
    "days": "Active days",
    "streak": "Best streak",
    "long": "Longest walk",
    "far": "Farthest walk",
    "record": "Most steps • walk",
    "best": "Best day • steps",
    "per": "Steps / walk",
    "daily": "km / active day",
    "brisk": "Brisk time",
    "share": "Brisk share",
    "laps": "400 m laps",
    "marathon": "Marathons",
    "rate": "Steps / km",
    "perwalk": "Time / walk",
    "fast": "Fastest walk avg",
    "easy": "Easy time",
    "steady": "Steady time",
    "mile": "Miles",
    "goal": "10k step days",
}
CHARTS = {
    "speed": "Speed · km/h",
    "dailySteps": "Steps by day",
    "progress": "Distance · m",
    "foot": "Steps over time",
    "rhythm": "Cadence · steps/min",
    "zones": "Time in speed zones · min",
    "distance": "Distance by day · km",
    "duration": "Time by day · min",
    "sessions": "Walk length · min",
    "week": "Steps by weekday",
    "trend": "Average speed by walk · km/h",
    "hours": "Steps by start hour",
}
TITLES = METRICS | CHARTS
PAGES = ["Home", "Statistics", "Deep statistics", "Together"]
DEFAULT = [
    [["time", 1], ["steps", 1], ["km", 1]],
    [
        [k, 3 if k in CHARTS else 1]
        for k in (
            "steps",
            "km",
            "time",
            "speed",
            "avg",
            "peak",
            "pace",
            "dailySteps",
            "progress",
        )
    ],
    [
        [k, 3 if k in CHARTS else 1]
        for k in (
            "cad",
            "length",
            "rate",
            "rhythm",
            "count",
            "days",
            "streak",
            "zones",
            "easy",
            "steady",
            "brisk",
            "share",
            "fast",
            "goal",
            "distance",
            "long",
            "far",
            "record",
            "best",
            "per",
            "daily",
            "sessions",
            "perwalk",
            "laps",
            "marathon",
            "mile",
            "week",
            "duration",
            "trend",
            "hours",
            "foot",
        )
    ],
]
SCOPES = ["All walks", "Live", "Latest", "Today", "Last 7 days", "Last 30 days"]
HOME = list(METRICS)[:8] + ["rate", "laps", "mile", "marathon"]


def clock(seconds):
    seconds = round(seconds)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def title_for(key, unit):
    return speed_unit_title(key, unit) or TITLES[key]


def basic(sec, steps, m, avg, peak, unit="km/h"):
    return {
        "time": clock(sec),
        "steps": f"{steps:,}",
        "km": f"{m / 1000:.2f} km",
        "avg": speed_value(avg, unit) if avg else "—",
        "peak": speed_value(peak, unit) if peak else "—",
        "pace": clock(3600 / avg).removeprefix("00:") if avg else "—",
        "cad": f"{steps * 60 / sec:.1f}" if sec and steps else "—",
        "length": f"{m * 100 / steps:.1f} cm" if steps and m else "—",
        "rate": f"{steps * 1000 / m:,.0f}" if steps and m else "—",
        "laps": f"{m / 400:.2f}",
        "mile": f"{m / 1609.344:.2f}",
        "marathon": f"{m / 42195:.3f}",
    }


def summarize(snapshot: Snapshot, unit="km/h"):
    walks = snapshot.selected
    if not walks:
        return {}
    sec = sum(w.seconds for w in walks)
    steps = sum(w.steps for w in walks)
    m = sum(w.metres for w in walks)
    avg = sum(w.integral for w in walks) / sec
    values = basic(sec, steps, m, avg, max(w.peak for w in walks), unit)
    days = defaultdict(lambda: [0, 0, 0])
    weekdays = [0] * 7
    hours = [0] * 24
    for w in walks:
        row = days[w.day]
        row[0] += w.steps
        row[1] += w.metres
        row[2] += w.seconds
        weekdays[w.day.weekday()] += w.steps

        hours[datetime.fromtimestamp(w.started).hour] += w.steps
    streak = best = 0
    for day in sorted(days):
        streak = streak + 1 if day - timedelta(days=1) in days else 1
        best = max(streak, best)
    zones = [sum(getattr(w, k) for w in walks) for k in ("easy", "steady", "brisk")]
    values.update(
        count=str(len(walks)),
        days=str(len(days)),
        streak=f"{best} d",
        long=clock(max(w.seconds for w in walks)),
        far=f"{max(w.metres for w in walks) / 1000:.2f} km",
        record=f"{max(w.steps for w in walks):,}",
        best=f"{max(v[0] for v in days.values()):,}",
        per=f"{steps / len(walks):,.0f}",
        daily=f"{m / 1000 / len(days):.2f}",
        brisk=clock(zones[2]),
        share=f"{zones[2] / sec:.1%}",
        easy=clock(zones[0]),
        steady=clock(zones[1]),
        perwalk=clock(sec / len(walks)),
        fast=speed_value(max(w.integral / w.seconds for w in walks), unit),
        goal=str(sum(v[0] >= 10000 for v in days.values())),
        zones=list(zip(speed_zones(unit), [z / 60 for z in zones])),
        week=list(zip(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], weekdays)),
        hours=[(f"{i:02}h", v) for i, v in enumerate(hours)],
    )
    for key, index, scale in [
        ("dailySteps", 0, 1),
        ("distance", 1, 1000),
        ("duration", 2, 60),
    ]:
        values[key] = [
            (d.strftime("%d %b"), days[d][index] / scale) for d in sorted(days)
        ]
    for key in ["sessions", "trend"]:
        values[key] = [
            (
                w.day.strftime("%d %b"),
                w.seconds / 60
                if key == "sessions"
                else convert_speed(w.integral / w.seconds, unit),
            )
            for w in reversed(walks)
        ]
    series = snapshot.series
    for key, field in [("speed", "speed"), ("progress", "metres"), ("foot", "steps")]:
        values[key] = [
            (clock(s.elapsed), convert_speed(getattr(s, field), unit))
            if key == "speed"
            else (clock(s.elapsed), getattr(s, field))
            for s in series
        ]
    rhythm = []
    j = 0
    for s in series:
        while j + 1 < len(series) and series[j + 1].elapsed <= s.elapsed - 30:
            j += 1
        base = series[j]
        if s.elapsed >= 30:
            dt = s.elapsed - base.elapsed
            rhythm.append(
                (
                    clock(s.elapsed),
                    (s.steps - base.steps) * 60 / dt
                    if dt >= 30
                    else s.steps * 60 / s.elapsed,
                )
            )
    values["rhythm"] = rhythm if series and series[-1].steps else []
    return values


def tool(title, fn):
    b = QPushButton(title)
    b.setObjectName("tool")
    b.clicked.connect(fn)
    b.setCursor(Qt.PointingHandCursor)
    return b


def dropdown():
    box = QComboBox()
    box.setCursor(Qt.PointingHandCursor)
    box.setMaxVisibleItems(8)
    view = QListView()
    box.setView(view)
    popup = view.window()
    popup.setAttribute(Qt.WA_TranslucentBackground)
    popup.setFrameShape(QFrame.NoFrame)
    return box


class Chart(QWidget):
    def __init__(self, line):
        super().__init__()
        self.points = []
        self.line = line
        self.hover = None
        self.setMouseTracking(True)
        self.setToolTip(
            "Move across the plot to inspect values · Drag to reorder · Click to edit"
        )
        self.setFixedHeight(138)

    def mouseMoveEvent(self, event):
        self.hover = event.position().x()
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            f = p.font()
            f.setPixelSize(11)
            p.setFont(f)
            p.setPen(QColor("#aaa"))
            if not self.points:
                p.drawText(self.rect(), Qt.AlignCenter, "Waiting for data")
                return
            n = len(self.points)
            top = max(v for _, v in self.points) or 1
            left = 46
            width = max(1, self.width() - left - 8)
            for i in range(3):
                y = 112 - 44 * i
                p.setPen(QColor("#38383a"))
                p.drawLine(left, y, left + width, y)
                p.setPen(QColor("#aaa"))
                p.drawText(0, y + 4, f"{top * i / 2:,.2f}".rstrip("0").rstrip("."))

            def x(i):
                return left + width * (
                    (i / (n - 1)) if self.line and n > 1 else (i + 0.5) / n
                )

            def point(i):
                return QPointF(x(i), 112 - 88 * self.points[i][1] / top)

            color = QColor("#fa8580")
            if self.line and n > 1:
                poly = QPolygonF(
                    [point(i) for i in range(0, n, max(1, n // width))] + [point(n - 1)]
                )
                grad = QLinearGradient(0, 24, 0, 112)
                grad.setColorAt(0, QColor("#60fa8580"))
                grad.setColorAt(1, QColor("#05fa8580"))
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.drawPolygon(
                    poly + QPolygonF([QPointF(x(n - 1), 112), QPointF(left, 112)])
                )
                p.setPen(QPen(color, 2))
                p.drawPolyline(poly)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                bar = min(48, width / n * 0.65)
                for i in range(n):
                    pos = point(i)
                    p.drawRoundedRect(
                        QRectF(pos.x() - bar / 2, pos.y(), bar, 112 - pos.y()), 3, 3
                    )
            p.setPen(QColor("#bbb"))
            labels = min(n, max(2, width // 76))
            for tick in range(labels):
                i = round(tick * (n - 1) / max(1, labels - 1))
                p.drawText(
                    QRectF(min(self.width() - 68, x(i) - 34), 116, 68, 20),
                    Qt.AlignCenter,
                    self.points[i][0],
                )
            if self.hover is not None:
                ratio = (self.hover - left) / width
                i = max(
                    0,
                    min(n - 1, round(ratio * (n - 1)) if self.line else int(ratio * n)),
                )
                p.setPen(QColor("#eee"))
                p.drawLine(int(x(i)), 19, int(x(i)), 112)
                p.setBrush(color)
                p.drawEllipse(point(i), 4, 4)
                title, value = self.points[i]
                p.drawText(3, 12, f"{title}    {value:,.2f}".rstrip("0").rstrip("."))


class Tile(QFrame):
    def __init__(self, owner, index, key):
        super().__init__()
        self.owner, self.index, self.key = owner, index, key
        self.setObjectName("tile")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag to reorder · Click to customize")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        self.title = QLabel(title_for(key, owner.speed_unit))
        self.title.setObjectName("muted")
        title_row = QHBoxLayout()
        grip = QLabel("⠿")
        grip.setStyleSheet("color:#909094;font-size:15px")
        grip.setAttribute(Qt.WA_TransparentForMouseEvents)
        title_row.addWidget(self.title, 1)
        title_row.addWidget(grip)
        layout.addLayout(title_row)
        if key in CHARTS:
            self.value = Chart(key in ("speed", "rhythm", "progress", "foot"))
        else:
            self.value = QLabel("—")
            self.value.setStyleSheet("font-size:23px")
            if owner.page == 0:
                title_row.insertSpacing(0, grip.sizeHint().width())
                for label in (self.value, self.title):
                    label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.value)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            if self.owner.page:
                scroll = self.owner.scroll
                pos = scroll.viewport().mapFromGlobal(event.globalPosition().toPoint())
                bar = scroll.verticalScrollBar()
                if pos.y() < 22:
                    bar.setValue(bar.value() - 24)
                elif pos.y() > scroll.viewport().height() - 22:
                    bar.setValue(bar.value() + 24)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self.origin = event.globalPosition().toPoint()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self.setCursor(Qt.OpenHandCursor)
        pos = event.globalPosition().toPoint()
        if (pos - self.origin).manhattanLength() < QApplication.startDragDistance():
            self.owner.select(self.index)
            return
        for other in self.owner.tiles:
            if other.rect().contains(other.mapFromGlobal(pos)):
                self.owner.move(self.index, other.index)
                break


def layouts():
    try:
        pages = json.loads((data_dir() / "layout.json").read_text())
        if (
            len(pages) == 3
            and len(pages[0]) == 3
            and all(
                isinstance(page, list)
                and all(
                    k in (HOME if i == 0 else TITLES)
                    and type(span) == int
                    and 1 <= span <= (3 if i else 1)
                    for k, span in page
                )
                for i, page in enumerate(pages)
            )
        ):
            return pages
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return json.loads(json.dumps(DEFAULT))


class Board(QWidget):
    def __init__(self, pages, home=False):
        super().__init__()
        self.pages = pages
        self.page = 0 if home else 1
        self.speed_unit = "km/h"
        self.tiles = []
        self.values = {}
        self.selected = None
        self.setStyleSheet(STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        if not home:
            root.setSpacing(10)
        self.note = QLabel()
        self.note.setObjectName("muted")
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        if not home:
            bar = QHBoxLayout()
            self.scope = dropdown()
            self.scope.addItems(SCOPES)
            self.scope.setMinimumWidth(230)
            self.scope.setSizeAdjustPolicy(
                QComboBox.AdjustToMinimumContentsLengthWithIcon
            )
            self.scope.currentIndexChanged.connect(self.reload)
            bar.addWidget(self.scope)
            bar.addWidget(self.note, 1)
            bar.addWidget(tool("+ Add", self.add))
            bar.addWidget(tool("Reset", self.reset))
            root.addLayout(bar)
        self.editor = QWidget()
        edit = QHBoxLayout(self.editor)
        edit.setContentsMargins(0, 0, 0, 0)
        self.choice = dropdown()
        self.options = HOME if home else list(TITLES)
        self.choice.addItems([TITLES[k] for k in self.options])
        self.choice.activated.connect(self.replace)
        edit.addWidget(self.choice, 1)
        if not home:
            edit.addWidget(tool("Width", self.resize_tile))
            self.transfer = tool("", self.transfer_tile)
            edit.addWidget(self.transfer)
            edit.addWidget(tool("Remove", self.remove))
        else:
            edit.addWidget(tool("Reset", self.reset))
        edit.addWidget(tool("Done", lambda: self.select(None)))
        self.editor.hide()
        root.addWidget(self.editor)
        canvas = QWidget()
        canvas.setObjectName("canvas")
        self.grid = QGridLayout(canvas)
        self.grid.setAlignment(Qt.AlignTop)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        for i in range(3):
            self.grid.setColumnStretch(i, 1)
        if home:
            root.addWidget(canvas)
            root.addWidget(self.note)
            self.note.hide()
        else:
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setWidget(canvas)
            root.addWidget(self.scroll)
            self.history = None
            self.future = None
            self.loaded = None
            timer = QTimer(self)
            timer.timeout.connect(self.tick)
            timer.start(150)
        self.build()

    def attach(self, history):
        self.history = history
        self.scope.clear()
        self.scope.addItems(SCOPES)
        self.reload()

    def reload(self):
        self.loaded = self.future = None
        self.values = {}
        self.note.clear()
        self.render()

    def tick(self):
        if not self.isVisible() or not self.history:
            return
        scope = self.scope.currentData() or self.scope.currentText()
        if self.future:
            if not self.future.done():
                return
            future, self.future = self.future, None
            try:
                snap, values = future.result()
            except (
                OSError,
                sqlite3.Error,
                ValueError,
                TypeError,
                ArithmeticError,
            ) as error:
                self.note.setToolTip(str(error))
                self.note.setText("History unavailable")
                return
            if self.scope.count() != len(SCOPES) + len(snap.walks):
                self.scope.blockSignals(True)
                self.scope.clear()
                self.scope.addItems(SCOPES)
                for w in snap.walks:
                    self.scope.addItem(
                        datetime.fromtimestamp(w.started).strftime(
                            "%d %b %Y · %H:%M:%S"
                        ),
                        w.id,
                    )
                self.scope.setCurrentIndex(
                    SCOPES.index(scope)
                    if scope in SCOPES
                    else self.scope.findData(scope)
                )
                self.scope.blockSignals(False)
            self.values = values
            message = "No walks in this period"
            if snap.selected:
                message = (
                    f"{len(snap.selected)} walks · Traces show latest"
                    if len(snap.selected) > 1
                    else "1 walk"
                )
            if scope == "Live" and not snap.selected:
                message = "Waiting for a walk"
            self.note.setText(self.history.error or message)
            self.note.setToolTip(
                "Dates use the local start time. Line charts show the latest selected walk. Drag cards to reorder or click to edit."
            )
            self.render()
        revision = (self.history.revision, date.today())
        if self.loaded != revision:
            self.loaded = revision
            self.future = self.history.request(
                scope, lambda snap: (snap, summarize(snap, self.speed_unit))
            )

    def render(self):
        for tile in self.tiles:
            if tile.key in CHARTS:
                tile.value.points = self.values.get(tile.key, [])
                tile.value.update()
            else:
                tile.value.setText(self.values.get(tile.key, "—"))

    def set_speed_unit(self, unit):
        self.speed_unit = unit
        for tile in self.tiles:
            tile.title.setText(title_for(tile.key, unit))
        if getattr(self, "history", None) and self.page != 0:
            self.reload()
        else:
            self.render()

    def home_data(self, t, walk):
        self.values = (
            basic(
                walk.seconds if walk else t.seconds,
                walk.steps if walk else t.steps,
                walk.metres if walk else t.distance * 10,
                walk.integral / walk.seconds
                if walk
                else (36 * t.distance / t.seconds if t.seconds else 0),
                walk.peak if walk else None,
                self.speed_unit,
            )
            if t
            else {}
        )
        self.render()

    def build(self, selected=None):
        for tile in self.tiles:
            self.grid.removeWidget(tile)
            tile.hide()
            tile.deleteLater()
        self.tiles = []
        row = col = 0
        for i, (key, span) in enumerate(self.pages[self.page]):
            if col + span > 3:
                row += 1
                col = 0
            tile = Tile(self, i, key)
            self.tiles.append(tile)
            self.grid.addWidget(tile, row, col, 1, span)
            col += span
        self.render()
        self.select(selected)

    def select(self, index):
        self.selected = index
        self.editor.setVisible(index is not None)
        for tile in self.tiles:
            tile.setProperty("selected", tile.index == index)
            tile.style().unpolish(tile)
            tile.style().polish(tile)
        if index is not None:
            self.choice.setCurrentIndex(self.options.index(self.tiles[index].key))
            if self.page:
                self.transfer.setText("To " + PAGES[3 - self.page])

    def save(self, index=None):
        self.build(index)
        try:
            data_dir().mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", dir=data_dir(), delete=False) as f:
                json.dump(self.pages, f)
            Path(f.name).replace(data_dir() / "layout.json")
        except OSError:
            self.note.setText("Layout could not be saved")
            self.note.show()

    def move(self, i, j):
        page = self.pages[self.page]
        page.insert(j, page.pop(i))
        self.save()

    def add(self):
        page = self.pages[self.page]
        key = next((k for k in TITLES if k not in [item[0] for item in page]), "steps")
        page.append([key, 3 if key in CHARTS else 1])
        self.save(len(page) - 1)
        QTimer.singleShot(
            0, lambda: self.tiles and self.scroll.ensureWidgetVisible(self.tiles[-1])
        )

    def replace(self, i):
        key = self.options[i]
        self.pages[self.page][self.selected] = [key, 3 if key in CHARTS else 1]
        self.save(self.selected)

    def reset(self):
        self.pages[self.page] = [item.copy() for item in DEFAULT[self.page]]
        self.save()

    def resize_tile(self):
        item = self.pages[self.page][self.selected]
        item[1] = item[1] % 3 + 1
        self.save(self.selected)

    def remove(self):
        self.pages[self.page].pop(self.selected)
        self.save()

    def transfer_tile(self):
        self.pages[3 - self.page].append(self.pages[self.page].pop(self.selected))
        self.save()
