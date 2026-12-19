import sys

mac = sys.platform == "darwin"
windows = sys.platform == "win32"
a = Analysis(
    ["app.py"],
    datas=[("assets/*.svg", "assets"), ("icon.svg", "."), ("build/licenses", "licenses")],
    hiddenimports=["winrt.system"] if windows else [],
    excludes=["PIL", "tkinter"],
)
exe = EXE(
    PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="Hojica",
    console=False, upx=False,
    icon="build/icon.ico" if windows else None,
)
folder = COLLECT(exe, a.binaries, a.datas, name="Hojica", upx=False)
if mac:
    app = BUNDLE(
        folder, name="Hojica.app", icon="build/icon.icns",
        bundle_identifier="com.github.galicius.hojica",
        version="0.1.0",
        info_plist={
            "NSBluetoothAlwaysUsageDescription": "Find and control your WalkingPad and read workout statistics.",
            "LSMinimumSystemVersion": "14.0",
        },
    )
