import sys

hiddenimports = ["winrt.system"]
if sys.platform == "win32":
    from PyInstaller.utils.hooks import collect_submodules

    hiddenimports += collect_submodules("winrt")

a = Analysis(
    ["fitshow_capture.py"],
    hiddenimports=hiddenimports,
    excludes=["PySide6", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="FitShowCapture",
    console=True,
    upx=False,
)
