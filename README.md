# WalkPad

**Hojica** is an unofficial desktop controller for the [Toorx WalkingPad WP-P](https://www.toorx.it/en/products/tapis-roulant-ultra-compact/walkingpad/). Set your walking speed, pause for a break, and track your steps over Bluetooth Low Energy. Your workouts stay on your computer.

![Hojica running at 5.0 km/h with speed presets and live time, steps and distance](docs/screenshots/home.png)

*Home shows a replay of a recorded reading five seconds before the end of the walk. [See the final totals and charts](#a-recorded-walk).*

## Downloads

[Download Hojica from GitHub Releases](https://github.com/Galicius/WalkPad/releases/latest). The desktop packages include Python and Qt.

| Platform | Installation |
| --- | --- |
| Windows x64 | Run the Setup executable and open Hojica from the Start menu. |
| macOS 14 or later | Choose arm64 for Apple silicon or x64 for Intel. Open the disk image and drag Hojica into Applications. Grant Bluetooth permission when prompted. |
| Linux x64 | Extract the archive and run `./Hojica/Hojica`. Keep the `_internal` directory beside the executable. Use a recent distribution with BlueZ. |

The initial builds are for testing. Windows has no publisher signature. The Mac app is ad hoc signed and has no Apple notarization. Your operating system may warn or block installation.

Choose **Try without a WalkingPad** on Home to explore the simulator. The release packages use the Hojica icon in place of the optional Toorx product photos.

## Run from source

Use a Linux desktop with Git and Python 3.12. These commands create a virtual environment and install the versions tested on CachyOS.

```sh
git clone https://github.com/Galicius/WalkPad.git
cd WalkPad
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
./run --demo
```

Click **Try demo**, then hold **Start** for one second. Change speed or explore the dashboards with simulated walks. Demo mode keeps its workouts in memory. Layout and preset changes apply to both modes.

To display the product photos shown here, run `./fetch-photos` before launching Hojica. This optional script uses `curl` and `sha256sum` to download and verify the two original images from Toorx. Without them, Hojica uses its app icon.

<details>
<summary>Optional Linux desktop shortcut</summary>

If your desktop session includes `~/.local/bin` in its `PATH`, run these commands from the checkout. Keep the checkout in place so the shortcuts keep working.

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons"
ln -s "$PWD/run" "$HOME/.local/bin/hojica"
ln -s "$PWD/icon.svg" "$HOME/.local/share/icons/hojica.svg"
cp local.stride.WalkingPad.desktop "$HOME/.local/share/applications/"
```

Open **Hojica** from your application menu. Its **Open simulator** action launches demo mode.

</details>

## Connect your WalkingPad

The **Toorx WalkingPad WP-P** is the only model tested on hardware. Physical Bluetooth control has been tested on Linux. Windows and macOS still need hardware verification. A similar Bluetooth name alone does not establish compatibility.

> [!WARNING]
> Keep the physical remote within reach. Bluetooth commands can fail. Check that the belt actually stops after **Pause** or **Stop**. If it keeps moving or the app loses contact, use the remote.

1. Unfold the pad fully. Clear the belt and turn on the pad.
2. Enable Bluetooth on your computer. Close any phone app connected to the pad.
3. Open Hojica. From a Linux checkout, run `./run` without `--demo`. Choose **Find WalkingPad** on Home.
4. Identify your pad in the results. Select it and click **Connect**.
5. Select manual mode on the remote. Wait for **Ready** before starting.

Hojica remembers the device after it receives valid status data. On later launches, click **Connect**. To switch devices, disconnect and choose **Settings → Change WalkingPad**. Connecting alone never starts the belt.

![First-time setup in Hojica](docs/screenshots/setup.png)

### Control a walk

| Action | How it works |
| --- | --- |
| Start | Hold **Start** for one second. The pad counts down before moving. |
| Change speed | Use **−0.5** or **+0.5**. The pad range is 0.5 to 6.0 km/h, or the equivalent in mph. Wait for a steady speed in manual mode. |
| Jump to a preset | Click **5**, **4**, or **3 km/h**. Choose **Edit** to change the three values, then **Save**. |
| Choose speed units | Open **Settings → Speed unit** and choose **km/h** or **mph**. The controls and speed statistics update immediately. |
| Pause and resume | Click **Pause** to save the current speed. Hold **Resume** for one second. The pad starts at its startup speed before Hojica requests the saved speed. |
| End the walk | Click **Stop** or press **Esc** while Hojica has focus. This clears the saved speed. |
| Keep controls visible | Enable **Settings → Always on top**. |

A lost connection, a mode change, or a command from the remote can cancel speed restoration. Check the displayed speed after resuming.

## A recorded walk

The latest walk at the time of capture covered **8.03 km** in **1:41:22** with **10,044 steps**. Both dashboards below use the same saved session. Only the screenshots are included here.

### Statistics

Choose **Latest** for one walk or **Live** for the current one. Select a date range to see totals across walks. The speed and distance lines show the latest walk in that range.

![Statistics with 10,044 steps, 8.03 km, average speed of 4.8 km/h and speed and distance charts](docs/screenshots/statistics.png)

### Deep statistics

This layout shows cadence, average step length, steps per kilometre, and time in each speed zone. The cadence chart shows how the change in speed affected step frequency.

![Deep statistics with 99.1 steps per minute, 79.9 cm per step and 1 hour 32 minutes 3 seconds at 4 km/h or faster](docs/screenshots/deep-statistics.png)

Drag a card to reorder it. Click a card to change what it shows. On either statistics page, use **+ Add**, change the **Width**, or move a card to the other page. Choose from 28 metrics and 12 charts. Hover over a chart to read individual values.

## Local data and troubleshooting

Hojica stores walks and samples in `walks.sqlite3`, card layouts in `layout.json`, speed presets in `presets.json`, the saved Bluetooth address in `device.json`, and the selected speed unit in `settings.json`. The default folder depends on your platform.

- Linux uses `~/.local/share/hojica`.
- Windows uses `%LOCALAPPDATA%\Hojica`.
- macOS uses `~/Library/Application Support/Hojica`.

Setting `XDG_DATA_HOME` overrides the folder with `$XDG_DATA_HOME/hojica`. Close Hojica before copying this folder for a backup. **Together** is a preview. The app has no sharing service.

- **The pad is missing.** Check Bluetooth permissions and wake the pad. On Linux, check that BlueZ is running. Disconnect other controllers and scan again. If you have multiple Linux Bluetooth adapters, try `WALKPAD_ADAPTER=hci1 ./run`. The default is `hci0`.
- **You already know the address.** Set `WALKPAD_ADDRESS` to the pad’s Bluetooth identifier (a UUID on macOS) before launching. This overrides discovery without changing the saved device.
- **The start button is disabled.** Check manual mode and wait for fresh status readings.
- **The display stopped updating.** Use the remote to check the belt. Hojica saves progress during the walk. If readings resume in the same app session with continuing counters, the recorder includes the gap. It cannot reconstruct speed changes it missed.
- **You connected partway through a walk.** Recording uses changes since the first reading. A new countdown or reset counters can mark a new walk.

## Open-source components and credits

| Project | Role |
| --- | --- |
| [Python](https://www.python.org/) and [Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/) | Desktop interface, controls, and custom charts |
| [qasync](https://github.com/CabbageDevelopment/qasync) | Runs asynchronous Bluetooth work alongside the Qt event loop |
| [Bleak](https://github.com/hbldh/bleak) and [BlueZ](https://github.com/bluez/bluez) | Bluetooth Low Energy discovery and communication. Bleak uses BlueZ on Linux, WinRT on Windows, and Core Bluetooth on macOS |
| [SQLite](https://www.sqlite.org/) | Local workout history and samples |

Hojica implements the WalkingPad protocol in [pad.py](pad.py). The tested pad uses service `FEE7`, status characteristic `FE01`, and command characteristic `FE02`. [ph4-walkingpad](https://github.com/ph4r05/ph4-walkingpad) documents the protocol. [tim-oster/walkingpad](https://github.com/tim-oster/walkingpad) is another community controller. Neither project is a runtime dependency.

[Keychron Launcher](https://launcher.keychron.com/) inspired the interface. The WalkingPad and remote photos come from the [Toorx product page](https://www.toorx.it/en/products/tapis-roulant-ultra-compact/walkingpad/). This project is independent of Toorx and Keychron.

### Run the tests

From the repository root, run the Qt and controller tests with simulated hardware and a temporary data directory.

```sh
XDG_DATA_HOME="$(mktemp -d)" QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -v
```

## License

Hojica’s original code is available under the [MIT License](LICENSE). Third-party software, trademarks, and Toorx photography retain their own terms. See the [distribution notices](release/licenses/NOTICE.txt) for Qt, PySide6, and Shiboken6 source and replacement information.
