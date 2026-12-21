import asyncio
import json
import logging
import sys
from pathlib import Path
from time import monotonic

from PySide6.QtCore import (
    QEvent,
    QFileDevice,
    QIODevice,
    QPointF,
    QRectF,
    QSaveFile,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)
from qasync import QEventLoop

import pad
from dashboard import PAGES, Board, dropdown, layouts, tool
from dashboard import STYLE as BOARD_STYLE
from history import History, data_dir
from pad import SPEEDS, Controller, Phase
from units import (
    SPEED_UNITS,
    load_speed_unit,
    preset_value,
    save_speed_unit,
    speed_number,
    speed_value,
)

logger = logging.getLogger(__name__)
WHITE = "#f4f4f4"
GREY = "#ababab"
RED = "#ff6666"


STYLE = """
Window { background:#111 }
QWidget { color:#eee; font-size:14px }
QFrame#sidebar { background:#202020; border-radius:10px }
QCheckBox { spacing:7px }
QCheckBox::indicator { width:16px; height:16px; border:1px solid #858589; border-radius:5px; background:#303032 }
QCheckBox::indicator:hover, QCheckBox::indicator:focus { border-color:#eee }
QCheckBox::indicator:checked { background:#eee; border-color:#eee; image:url("CHECK_ICON") }
QFrame#panel { border-radius:12px; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #2a2a2b,stop:1 #111) }
QPushButton { background:#303030; border:1px solid transparent; border-radius:10px; height:46px; padding:0 12px }
QPushButton#nav { background:transparent; color:#bbb; text-align:left; height:36px; padding:0 7px }
QPushButton#nav:checked,QPushButton#nav:hover {background:#393939;color:#fff}
QPushButton#link { background:#505050; border-radius:8px }
QPushButton#settings { background:transparent; color:#bbb; text-align:left }
QPushButton#pad { background:#232323; border-radius:19px; height:36px; padding:0 24px }
QPushButton#adjust { font-size:18px; border-radius:24px; min-width:62px }
QPushButton#start, QPushButton#pause, QPushButton#setup { background:#eee; color:#161616; font-size:16px }
QPushButton#stop { background:#f56262; color:#210707; font-size:16px }
QPushButton#settings:checked, QPushButton#settings:hover, QPushButton#pad:hover, QPushButton:hover {background:#414141}
QPushButton#link:disabled { background:#333;color:#ddd }
QPushButton#link:hover { background:#606060 }
QPushButton#start:hover, QPushButton#pause:hover, QPushButton#setup:hover { background:white }
QPushButton#stop:hover { background:#ff8080 }
QPushButton:focus, QPushButton:pressed { border-color:#aaa }
QPushButton#start:disabled, QPushButton#pause:disabled, QPushButton:disabled { background:#242424;color:#808080 }
""".replace("CHECK_ICON", (Path(__file__).with_name("assets") / "check.svg").as_posix())
ICONS = {
    "Home": "M3 11l9-8 9 8v10h-6v-7H9v7H3z",
    "Statistics": "M4 20V10m8 10V4m8 16v-7",
    "Deep statistics": "M2 14h5l4-10 4 16 3-9h4",
    "Together": "M2 20v-2a6 6 0 0 1 12 0v2M12 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M16 4a3 3 0 0 1 0 6m1 3a5 5 0 0 1 5 5v2",
    "link": "M10 13l4-4M8 11l-3 3a4 4 0 0 0 6 6l3-3M16 13l3-3a4 4 0 0 0-6-6l-3 3",
    "settings": "M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
    "start": "M6 4l13 8-13 8z",
    "pause": "M8 5v14M16 5v14",
    "stop": "M5 5h14v14H5z",
}


def button(text, name):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    if name == "nav":
        name = text
        b.setText(" " + text)
    if name in ICONS:
        color = "#eee" if name not in ("start", "pause", "stop") else "#191919"
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" stroke="{color}" stroke-width="1.7" stroke-linecap="round" fill="none"/></svg>'
        icon = QPixmap(48, 48)
        icon.fill(Qt.transparent)
        with QPainter(icon) as painter:
            QSvgRenderer(svg.encode()).render(painter)
        b.setIcon(QIcon(icon))
    return b


def label(text, size, color=WHITE):
    field = QLabel(text)
    field.setStyleSheet(f"font-size:{size}px;color:{color}")
    field.setAlignment(Qt.AlignCenter)
    return field


def product_photo(name, *, compact=False):
    image = QImage(str(Path(__file__).with_name("assets") / name))
    if image.isNull():
        return QPixmap()
    if compact:
        image = image.copy(0, 285, 1280, 575)
    # Fade the white studio backdrop at display time. Keep the original JPEG intact.
    gray = image.convertToFormat(QImage.Format_Grayscale8)
    alpha = gray.convertToFormat(QImage.Format_Alpha8)
    ramp = bytes(min(255, max(0, (246 - i) * 6)) for i in range(256))
    alpha.bits()[:] = bytes(gray.constBits()).translate(ramp)
    image.setAlphaChannel(alpha)
    return QPixmap.fromImage(image).scaledToWidth(176 if compact else 600, Qt.SmoothTransformation)


class Illustration(QWidget):
    def __init__(self, index):
        super().__init__()
        self.index = index
        self.photo = product_photo(
            "remote.jpg" if index else "walkingpad.jpg"
        )

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            p.translate(self.width() / 2, self.height() / 2)
            scale = min(self.width() / 300, self.height() / 200, 1.5)
            p.scale(scale, scale)
            if self.photo.isNull() and not self.index:
                self.window().windowIcon().paint(p, -60, -60, 120, 120)
                return
            if not self.index:
                p.drawPixmap(-150, -147, 300, 249, self.photo)
                return
            p.drawPixmap(-188, -102, 196, 196, self.photo)
            p.setPen(QPen(QColor("#939393"), 1.4))
            p.drawPolyline(
                QPolygonF(
                    [
                        QPointF(x, y)
                        for x, y in [
                            (-32, -12),
                            (-16, 3),
                            (-24, 10),
                            (-24, -20),
                            (-16, -13),
                            (-32, 2),
                        ]
                    ]
                )
            )
            p.setPen(QPen(QColor("#696969"), 1))
            p.setBrush(QColor("#2b2b2b"))
            p.drawRoundedRect(QRectF(-2, -39, 149, 68), 10, 10)
            p.setPen(QColor(WHITE))
            p.drawText(12, -10, "WalkingPad")
            p.setPen(QColor(GREY))
            font = p.font()
            font.setPixelSize(11)
            p.setFont(font)
            p.drawText(12, 10, display_address(self.window().address) or "Bluetooth")


def display_address(address):
    return "…" + address[-12:] if len(address) > 17 else address


def saved_address():
    try:
        device = json.loads((data_dir() / "device.json").read_text())
        if isinstance(device, dict) and isinstance(device.get("address"), str):
            return pad.normalize_address(device["address"])
    except (OSError, ValueError):
        pass
    return ""


def valid_presets(speeds):
    return (
        isinstance(speeds, list)
        and len(speeds) == 3
        and all(type(s) is int and s in SPEEDS for s in speeds)
    )


def load_presets():
    try:
        speeds = json.loads((data_dir() / "presets.json").read_text())
        if valid_presets(speeds):
            return speeds
    except (OSError, ValueError):
        pass
    return [50, 40, 30]


class Presets(QWidget):
    def __init__(self, choose, speed_unit="km/h"):
        super().__init__()
        self.setStyleSheet(BOARD_STYLE + """
            QComboBox { padding-right:10px }
            QPushButton#preset { height:32px; border-radius:17px; min-width:64px }
            QPushButton#preset:disabled { background:#272729; color:#888 }
            QPushButton#preset:checked { background:#eee; color:#161616 }
        """)
        self.speeds = load_presets()
        self.speed_unit = speed_unit
        self.buttons = []
        self.boxes = []
        self.stack = QStackedLayout(self)
        display, editor = QWidget(), QWidget()
        row, edit = QHBoxLayout(display), QHBoxLayout(editor)
        for page, layout in ((display, row), (editor, edit)):
            self.stack.addWidget(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            layout.setAlignment(Qt.AlignCenter)
        for i, speed in enumerate(self.speeds):
            b = button(preset_value(speed / 10, speed_unit), "preset")
            b.setCheckable(True)
            b.clicked.connect(lambda _, i=i: choose(self.speeds[i]))
            self.buttons.append(b)
            row.addWidget(b)
            box = dropdown()
            box.setFixedWidth(124)
            box.setMaxVisibleItems(4)
            box.setAccessibleName(f"Speed preset {i + 1}")
            for value in SPEEDS:
                box.addItem(preset_value(value / 10, speed_unit), value)
            self.boxes.append(box)
            edit.addWidget(box)
        row.addWidget(tool("Edit", self.edit))
        edit.addWidget(tool("Save", self.save))
        edit.addWidget(tool("Cancel", self.cancel))
        self.error = ""

    def edit(self):
        for box, speed in zip(self.boxes, self.speeds):
            box.setCurrentIndex(box.findData(speed))
        self.stack.setCurrentIndex(1)

    def set_speed_unit(self, unit):
        self.speed_unit = unit
        for b, box, speed in zip(self.buttons, self.boxes, self.speeds):
            value = box.currentData() if self.stack.currentIndex() else speed
            b.setText(preset_value(value / 10, unit))
        for box in self.boxes:
            for index, value in enumerate(SPEEDS):
                box.setItemText(index, preset_value(value / 10, unit))

    def cancel(self):
        self.error = ""
        self.stack.setCurrentIndex(0)

    def save(self):
        speeds = [box.currentData() for box in self.boxes]
        if not valid_presets(speeds):
            self.error = "Select all three speeds."
            return
        payload = json.dumps(speeds).encode()
        try:
            data_dir().mkdir(parents=True, exist_ok=True)
            file = QSaveFile(str(data_dir() / "presets.json"))
            if (
                not file.open(QIODevice.WriteOnly)
                or file.write(payload) != len(payload)
                or not file.commit()
            ):
                raise OSError(file.errorString())
        except OSError:
            self.error = "Speed presets could not be saved."
            return
        self.speeds = speeds
        for b, box in zip(self.buttons, self.boxes):
            b.setText(box.currentText())
        self.cancel()

    def refresh(self, pad, data):
        for b, speed in zip(self.buttons, self.speeds):
            b.setEnabled(pad.can_set_speed(speed))
            b.setChecked(data is not None and data.speed == speed)


class Window(QWidget):
    def __init__(self, demo=False):
        super().__init__()
        self.pad = Controller(demo)
        self.speed_unit = load_speed_unit()
        self.address = "" if demo else pad.ADDRESS or saved_address()
        self.scan_task = None
        self.setup_error = ""
        self.setWindowTitle("Hojica  /  WalkingPad" + ("  ·  Demo" if demo else ""))
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.svg"))))
        self.cli_demo = demo
        self.resize(1060, 720)
        self.setMinimumSize(930, 650)
        self.setStyleSheet(STYLE)
        self.last_display = self.hold = None
        self.closing = False
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 48, 16)
        root.setSpacing(44)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(178)
        root.addWidget(sidebar)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(11, 14, 11, 14)
        nav.setSpacing(8)
        nav.addWidget(label("Hojica", 28))
        self.tab = 0
        self.nav = []
        nav.addSpacing(14)
        for i, name in enumerate(PAGES):
            b = button(name, "nav")
            b.setCheckable(True)
            b.clicked.connect(lambda checked, i=i: self.navigate(i))
            nav.addWidget(b)
            self.nav.append(b)
        self.nav[0].setChecked(True)
        nav.addStretch()
        self.demo_notice = label("Demo · simulated data", 13, "#ff9999")
        nav.addWidget(self.demo_notice)
        self.link = button("Connect", "link")
        self.link.clicked.connect(self.toggle)
        nav.addWidget(self.link)
        details = QWidget()
        prefs = QVBoxLayout(details)
        prefs.setContentsMargins(4, 0, 4, 0)
        prefs.addWidget(label("WalkingPad", 14))
        self.device_label = label("", 12, GREY)
        prefs.addWidget(self.device_label)
        self.change_pad = tool("Change WalkingPad", self.scan)
        self.change_pad.setStyleSheet(BOARD_STYLE)
        prefs.addWidget(self.change_pad)
        prefs.addSpacing(10)
        speed_unit_row = QHBoxLayout()
        speed_unit_label = QLabel("Speed unit")
        speed_unit_label.setStyleSheet(f"color:{GREY}")
        speed_unit_row.addWidget(speed_unit_label)
        self.speed_unit_selector = dropdown()
        self.speed_unit_selector.addItems(SPEED_UNITS)
        self.speed_unit_selector.setCurrentText(self.speed_unit)
        self.speed_unit_selector.setAccessibleName("Speed unit")
        self.speed_unit_selector.setFixedWidth(92)
        self.speed_unit_selector.currentTextChanged.connect(self.change_speed_unit)
        speed_unit_row.addWidget(self.speed_unit_selector)
        prefs.addLayout(speed_unit_row)
        self.pin = QCheckBox("Always on top")
        self.pin.toggled.connect(self.pin_window)
        prefs.addWidget(self.pin)
        nav.addWidget(details)
        details.hide()
        self.settings = button("Settings", "settings")
        self.settings.setCheckable(True)
        self.settings.toggled.connect(details.setVisible)
        nav.addWidget(self.settings)

        main = QVBoxLayout()
        main.setContentsMargins(0, 20, 0, 20)
        main.setSpacing(0)
        root.addLayout(main, 1)
        self.heading = label("", 19)
        self.heading.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header = QHBoxLayout()
        header.addWidget(self.heading, 1)
        self.live_info = label("", 15)
        header.addWidget(self.live_info)
        self.quick_stop = button("Stop    Esc", "stop")
        self.quick_stop.pressed.connect(self.halt)
        header.addWidget(self.quick_stop)
        main.addLayout(header)
        self.gap = QWidget()
        self.gap.setFixedHeight(12)
        main.addWidget(self.gap)
        self.warning = label("", 13, RED)
        self.warning.setFixedHeight(36)
        self.warning.setWordWrap(True)
        main.addWidget(self.warning)
        self.pages = QStackedLayout()
        main.addLayout(self.pages, 1)
        self.guide = QWidget()
        self.pages.addWidget(self.guide)
        intro = QVBoxLayout(self.guide)
        intro.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("panel")
        steps = QHBoxLayout(panel)
        steps.setContentsMargins(30, 26, 30, 18)
        steps.setSpacing(38)
        instructions = (
            (
                "1.  Click Try demo to simulate a walk without connecting a device.",
                "2.  Hold Start for one second. Use Stop or press Esc to end the walk.",
            )
            if demo
            else (
                "1.  Unfold your WalkingPad and turn it on. Keep the remote nearby.",
                "",
            )
        )
        for index, text in enumerate(instructions):
            column = QVBoxLayout()
            instruction = label(text, 13)
            instruction.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            instruction.setWordWrap(True)
            column.addWidget(instruction)
            if index == 1:
                self.connection_step = instruction
            column.addWidget(Illustration(index), 1)
            steps.addLayout(column, 1)
        intro.addWidget(panel, 5)
        setup = QHBoxLayout()
        setup.setAlignment(Qt.AlignCenter)
        setup.setSpacing(10)
        self.devices = dropdown()
        self.devices.setStyleSheet(BOARD_STYLE + "QComboBox { height:46px }")
        self.devices.setAccessibleName("Nearby WalkingPads")
        self.devices.setFixedWidth(300)
        self.setup_action = button("", "setup")
        self.setup_action.clicked.connect(self.toggle)
        self.rescan = button("Scan again", "")
        self.rescan.clicked.connect(self.scan)
        self.cancel_setup = button("Cancel", "")
        self.cancel_setup.clicked.connect(self.reset_setup)
        for control in (self.devices, self.setup_action, self.rescan, self.cancel_setup):
            setup.addWidget(control)
        intro.addLayout(setup)
        self.try_demo = button("Try without a WalkingPad", "pad")
        self.try_demo.clicked.connect(self.enter_demo)
        self.try_demo.setVisible(not demo)
        intro.addWidget(self.try_demo, 0, Qt.AlignHCenter)
        intro.addStretch(1)

        live = QFrame()
        live.setObjectName("panel")
        self.pages.addWidget(live)
        dashboard = QVBoxLayout(live)
        dashboard.setContentsMargins(24, 16, 24, 18)
        dashboard.setSpacing(5)
        self.status = label("", 16)
        dashboard.addWidget(self.status)
        photo = QLabel()
        photo.setAlignment(Qt.AlignCenter)
        pad_image = product_photo("walkingpad.jpg", compact=True)
        photo.setPixmap(self.windowIcon().pixmap(72) if pad_image.isNull() else pad_image)
        dashboard.addWidget(photo)
        dashboard.addStretch()
        speed = QHBoxLayout()
        speed.addStretch()
        self.minus = button(f"−{speed_number(0.5, self.speed_unit)}", "adjust")
        self.plus = button(f"+{speed_number(0.5, self.speed_unit)}", "adjust")
        self.minus.clicked.connect(lambda: self.pad.adjust(-5))
        self.plus.clicked.connect(lambda: self.pad.adjust(5))
        self.speed = label("", 84)
        self.speed.setFixedWidth(242)
        speed.addWidget(self.minus)
        speed.addWidget(self.speed)
        speed.addWidget(self.plus)
        speed.addStretch()
        dashboard.addLayout(speed)
        self.speed_unit_label = label(self.speed_unit, 16, GREY)
        dashboard.addWidget(self.speed_unit_label)
        self.presets = Presets(self.choose_speed, self.speed_unit)
        self.presets.stack.currentChanged.connect(self.refresh)
        dashboard.addWidget(self.presets)
        dashboard.addStretch()
        layout = layouts()
        self.home = Board(layout, True)
        self.home.set_speed_unit(self.speed_unit)
        dashboard.addWidget(self.home)
        self.stats = Board(layout)
        self.stats.set_speed_unit(self.speed_unit)
        self.pages.addWidget(self.stats)
        self.history = History(demo)
        self.stats.attach(self.history)
        together = QFrame()
        together.setObjectName("panel")
        group = QVBoxLayout(together)
        group.addStretch()
        group.addWidget(label("WORK IN PROGRESS", 12, "#ff9999"))
        group.addSpacing(12)
        group.addWidget(label("Walk with friends", 32))
        for text in (
            "A future API will let you compare walks, steps and streaks.",
            "Your walks stay on this device. Nothing is shared.",
        ):
            detail = label(text, 15, GREY)
            detail.setWordWrap(True)
            group.addWidget(detail)
        group.addSpacing(14)
        group.addWidget(Illustration(0), 2)
        group.addStretch()
        self.pages.addWidget(together)
        dashboard.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(16)
        self.start = button("Hold 1s to start", "start")
        self.start.pressed.connect(self.begin)
        self.start.released.connect(self.cancel)
        self.pause = button("Pause", "pause")
        self.pause.clicked.connect(self.pad_pause)
        self.stop = button("Stop    Esc", "stop")
        actions.addWidget(self.start)
        actions.addWidget(self.pause)
        actions.addWidget(self.stop)
        dashboard.addLayout(actions)
        self.stop.pressed.connect(self.halt)
        self.escape = QShortcut("Esc", self)
        self.escape.activated.connect(self.halt)
        QApplication.instance().installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(40)
        self.refresh()

    def eventFilter(self, obj, event):
        if (
            event.type() in (QEvent.KeyPress, QEvent.MouseButtonPress)
            and self.isVisible()
        ):
            popup = QApplication.activePopupWidget()
            if popup:
                stop = self.quick_stop if self.tab else self.stop
                if event.type() == QEvent.KeyPress:
                    halt = event.key() == Qt.Key_Escape
                else:
                    point = stop.mapFromGlobal(event.globalPosition().toPoint())
                    halt = stop.isVisible() and stop.rect().contains(point)
                if halt:
                    popup.hide()
                    self.halt()
                    return True
        return super().eventFilter(obj, event)

    def navigate(self, i):
        self.cancel()
        self.tab = i
        for j, b in enumerate(self.nav):
            b.setChecked(i == j)
        if i in (1, 2):
            self.stats.page = i
            self.stats.build()
            self.stats.scroll.verticalScrollBar().setValue(0)
        self.last_display = None
        self.refresh()

    def pin_window(self, enabled):
        self.cancel()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        self.show()

    def enter_demo(self):
        if self.cli_demo or self.scan_task or self.pad.active or self.closing:
            return
        self.reset_setup()
        self.pad = Controller(True)
        self.toggle()

    def reset_setup(self):
        self.devices.clear()
        self.setup_error = self.pad.warning = ""
        self.refresh()

    def scan(self):
        if self.cli_demo or pad.ADDRESS or self.scan_task or self.pad.active or self.closing:
            return
        self.scan_task = asyncio.create_task(pad.discover())
        self.scan_task.add_done_callback(self.scanned)
        self.reset_setup()
        self.navigate(0)

    def scanned(self, task):
        self.scan_task = None
        if not task.cancelled() and not task.cancelling():
            try:
                candidates = task.result()
            except Exception:
                logger.exception("WalkingPad scan failed")
                self.setup_error = "Scan failed. Turn on Bluetooth and check Bluetooth permissions."
            else:
                metrics = self.devices.fontMetrics()
                for device in candidates:
                    suffix = f"   ·   {display_address(device.address)}"
                    width = self.devices.width() - 48 - metrics.horizontalAdvance(suffix)
                    name = metrics.elidedText(device.name, Qt.ElideRight, width)
                    self.devices.addItem(name + suffix, device.address)
                if not candidates:
                    self.setup_error = "No WalkingPads found. Turn yours on, move closer and close other pad apps."
        self.refresh()

    def remember(self, address):
        self.devices.clear()
        if self.pad.sim or pad.ADDRESS:
            return
        payload = json.dumps({"address": address}).encode()
        try:
            data_dir().mkdir(parents=True, exist_ok=True)
            file = QSaveFile(str(data_dir() / "device.json"))
            if (
                not file.open(QIODevice.WriteOnly)
                or not file.setPermissions(QFileDevice.ReadOwner | QFileDevice.WriteOwner)
                or file.write(payload) != len(payload)
                or not file.commit()
            ):
                raise OSError(file.errorString())
        except OSError:
            self.setup_error = "Could not save this WalkingPad. Check your data folder permissions."
            return
        self.address = address

    def toggle(self):
        self.cancel()
        if self.closing:
            return
        if self.scan_task:
            self.scan_task.cancel()
        elif self.pad.phase != Phase.OFFLINE:
            self.pad.disconnect()
        elif self.devices.count():
            self.pad.connect(self.devices.currentData(), on_verified=self.remember)
        elif self.pad.sim or (self.address and not self.setup_error):
            self.pad.connect(self.address)
        else:
            self.scan()
        self.refresh()

    def begin(self):
        if self.pad.can_start:
            self.hold = monotonic(), self.pad.phase

    def cancel(self):
        self.hold = None

    def pad_pause(self):
        self.pad.pause()
        self.refresh()

    def choose_speed(self, speed):
        self.pad.set_speed(speed)
        self.refresh()

    def change_speed_unit(self, unit):
        if unit not in SPEED_UNITS or unit == self.speed_unit:
            return
        try:
            save_speed_unit(unit)
        except OSError:
            self.setup_error = "Speed unit could not be saved."
            self.refresh()
            return
        self.speed_unit = unit
        self.speed_unit_label.setText(unit)
        self.minus.setText(f"−{speed_number(0.5, unit)}")
        self.plus.setText(f"+{speed_number(0.5, unit)}")
        self.presets.set_speed_unit(unit)
        self.home.set_speed_unit(unit)
        self.stats.set_speed_unit(unit)
        self.refresh()

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.cancel()
        super().changeEvent(event)

    def halt(self):
        self.cancel()
        self.pad.stop()
        self.refresh()

    def closeEvent(self, event):
        self.cancel()
        if self.scan_task:
            event.ignore()
            self.closing = True
            self.scan_task.cancel()
        elif self.pad.busy:
            event.ignore()
            self.closing = True
            self.halt()
        elif self.pad.active:
            event.ignore()
            self.closing = True
            self.pad.disconnect()
        else:
            self.timer.stop()
            QApplication.instance().removeEventFilter(self)
            self.history.close()
            event.accept()

    def refresh(self):
        c = self.pad
        if self.closing and not self.scan_task:
            if c.active and not c.busy:
                c.disconnect()
            if not c.active:
                self.close()
                return
        if self.hold is not None:
            began, phase = self.hold
            elapsed = monotonic() - began
            if not self.start.isDown() or not c.can_start or c.phase != phase:
                self.cancel()
            elif elapsed >= 1:
                self.cancel()
                c.start()
            else:
                verb = "Resuming" if phase == Phase.PAUSED else "Starting"
                self.start.setText(f"{verb} in {1 - elapsed:.1f} s")
        offline = c.phase == Phase.OFFLINE
        finishing = offline and c.active
        if offline and not finishing and c.sim and not self.cli_demo:
            self.pad = c = Controller()
        scanning = self.scan_task is not None
        choosing = self.devices.count() > 0
        finding = not choosing and (not self.address or bool(self.setup_error))
        connecting = c.phase in (Phase.CONNECTING, Phase.SYNCING)
        self.try_demo.setEnabled(offline and not finishing and not scanning)
        self.link.setEnabled(not c.busy and not finishing and not self.closing)
        self.link.setText(
            "Disconnecting"
            if finishing
            else " Try demo"
            if offline and c.sim
            else " Cancel"
            if scanning or connecting
            else " Find pad"
            if offline and finding
            else " Connect"
            if offline
            else " Simulating"
            if c.busy and c.sim
            else " Connected"
            if c.busy
            else " Exit demo"
            if c.sim
            else " Disconnect"
        )
        if self.hold is None:
            self.start.setText(
                "Hold 1s to resume" if c.saved_speed else "Hold 1s to start"
            )
        self.start.setVisible(c.phase != Phase.RUNNING)
        self.start.setEnabled(c.can_start)
        self.pause.setVisible(c.phase == Phase.RUNNING)
        self.pause.setEnabled(c.can_pause)
        self.minus.setEnabled(c.can_adjust(-5))
        self.plus.setEnabled(c.can_adjust(5))
        self.stop.setEnabled(c.can_stop)
        if self.history.demo != bool(c.sim):
            self.history.close()
            self.history = History(bool(c.sim))
            self.stats.attach(self.history)
        t = c.data if c.fresh and not offline else None
        self.presets.refresh(c, t)
        self.history.observe(c.last_frame, t, c.phase)
        warning = c.warning or self.setup_error or self.history.error or self.presets.error
        display = (bool(c.sim), c.phase, c.data, c.fresh, warning, scanning, choosing, finishing, self.address, self.speed_unit)
        if display == self.last_display:
            return
        self.last_display = display
        guide = offline or connecting
        self.device_label.setText(display_address(self.address) or "Not configured")
        self.device_label.setToolTip(self.address)
        self.change_pad.setVisible(bool(self.address) and not pad.ADDRESS and not c.sim)
        self.change_pad.setEnabled(offline and not (finishing or scanning or choosing))
        ready = offline and not finishing
        self.devices.setVisible(ready and choosing)
        self.rescan.setVisible(ready and (choosing or bool(self.address and not pad.ADDRESS and c.warning)))
        self.cancel_setup.setVisible(
            ready and (choosing or bool(self.address and self.setup_error))
        )
        self.setup_action.setVisible(guide and not (c.sim or finishing))
        if not c.sim and guide:
            if connecting:
                action, hint = "Cancel", "Keep the pad nearby while Hojica checks the connection."
            elif scanning:
                action, hint = "Cancel", "Looking for nearby WalkingPads over Bluetooth…"
            elif self.setup_error:
                action, hint = "Scan again", "Check Bluetooth and scan again when ready."
            elif choosing:
                action, hint = "Connect", "Choose your WalkingPad below and click Connect."
            elif finding:
                action, hint = "Find WalkingPad", "Turn on Bluetooth and click Find WalkingPad below."
            else:
                action, hint = "Connect", "Click Connect to use your WalkingPad."
            self.connection_step.setText(f"2.  {hint}")
            self.setup_action.setText(action)
        self.pages.setCurrentIndex(
            (0 if guide else 1) if self.tab == 0 else 3 if self.tab == 3 else 2
        )
        self.demo_notice.setVisible(bool(c.sim))
        self.quick_stop.setVisible(bool(self.tab) and not guide)
        self.quick_stop.setEnabled(self.stop.isEnabled())
        self.live_info.setVisible(bool(self.tab) and not guide)
        self.heading.setText(
            "Starting demo…"
            if c.sim and connecting
            else "Connecting to your WalkingPad…"
            if connecting
            else "Searching for nearby WalkingPads…"
            if scanning
            else "Try Hojica in demo mode"
            if offline and c.sim
            else "Follow the guide below to connect your WalkingPad"
            if offline
            else "WalkingPad   /   Demo mode"
            if c.sim
            else "WalkingPad"
        )
        t = c.data if c.fresh else None
        phase = c.phase
        status = {
            Phase.OFFLINE: "Disconnected",
            Phase.CONNECTING: "Searching…",
            Phase.SYNCING: "Reading status…",
            Phase.IDLE: "Ready",
            Phase.STARTING: "Starting",
            Phase.RUNNING: "Walking",
            Phase.PAUSING: "Pausing…",
            Phase.PAUSED: "Paused",
            Phase.RESUMING: "Resuming",
            Phase.RESTORING: "Restoring speed",
            Phase.STOPPING: "Stopping…",
            Phase.UNKNOWN: "Check remote",
            Phase.STALE: "Signal lost",
        }[phase]
        if phase == Phase.IDLE and t and t.mode != 1:
            status = "Select manual mode"
        if c.saved_speed:
            status += f"  ·  {speed_value(c.saved_speed / 10, self.speed_unit)} saved"
        if phase in (Phase.STARTING, Phase.RESUMING) and t and t.state in (7, 8, 9):
            status += f"  ·  {t.state - 6}"
        self.status.setText(status)
        self.status.setStyleSheet(
            "font-size:16px;color:"
            + (RED if phase in (Phase.STALE, Phase.UNKNOWN, Phase.STOPPING) else WHITE)
        )
        self.speed.setText(speed_number(t.speed / 10, self.speed_unit) if t else "–.–")
        self.live_info.setText(
            status
            if phase == Phase.PAUSED
            else f"{status}    {speed_value(t.speed / 10, self.speed_unit) if t else '–.– ' + self.speed_unit}    "
        )
        if self.tab:
            self.heading.setText(PAGES[self.tab])
        self.home.home_data(t, self.history.summary)
        if phase == Phase.STALE or (
            phase in (Phase.PAUSING, Phase.STOPPING) and not c.fresh
        ):
            warning = "No live data. Use the physical remote to stop."
        self.gap.setVisible(bool(self.tab) and not warning)
        self.warning.setText(warning)
        self.warning.setVisible(bool(warning) or not self.tab)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("Hojica")
    app.setDesktopFileName("local.stride.WalkingPad")
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    smoke = "--smoke-test" in sys.argv
    window = Window(smoke or "--demo" in sys.argv)
    window.show()
    with loop:
        if smoke:
            from release.smoke import check

            loop.run_until_complete(check(window))
            window.close()
        else:
            loop.run_forever()
