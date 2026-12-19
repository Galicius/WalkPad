"""Generate native icons and collect license notices from the build environment."""

import importlib.metadata
import shutil
from pathlib import Path

from PIL import Image
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

app = QGuiApplication([])
build = Path("build")
build.mkdir(exist_ok=True)
image = QImage(1024, 1024, QImage.Format_ARGB32)
image.fill(0)
with QPainter(image) as painter:
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer("icon.svg").render(painter)
image.save(str(build / "icon.png"))
with Image.open(build / "icon.png") as icon:
    icon.save(build / "icon.ico")
    icon.save(build / "icon.icns")

notices = build / "licenses"
shutil.copytree("release/licenses", notices, dirs_exist_ok=True)
shutil.copy("LICENSE", notices / "Hojica.txt")
for dist in importlib.metadata.distributions():
    for path in dist.files or []:
        if path.name.lower() in {"license", "license.txt", "license.md", "copying", "notice", "notice.txt"}:
            target = notices / dist.name / path.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(path.locate(), target)
