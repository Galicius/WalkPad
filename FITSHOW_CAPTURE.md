# FitShow capture for a VEVOR S7Y

`fitshow_capture.py` is a read-only Windows capture tool. It scans for likely
treadmills, records the complete GATT service and characteristic table, and
subscribes to notification characteristics. It never writes a treadmill
protocol frame and never starts, stops, pauses, or changes speed or incline.

The capture is useful even when the device sends no notifications. The
`manifest.json` file still records the advertised services, GATT UUIDs, handles,
and characteristic properties. FitShow devices often require an app poll, so a
silent notification file is evidence that a later active capture is needed.

## Windows steps

1. Close FitShow and every other treadmill app.
2. Wake the S7Y and keep the physical remote nearby.
3. Install Python 3.11 or newer from python.org if `py` is not already present.
4. Open PowerShell in this folder and run:

   ```powershell
   py -m pip install bleak
   py .\fitshow_capture.py --seconds 120
   ```

5. During the two-minute capture, use only the physical remote. Leave the belt
   stopped for about 20 seconds, then use the remote to start, change speed,
   pause, resume, and stop. Do not pair the treadmill in the Windows Bluetooth
   settings.
6. Send the entire newly created folder under `captures\`.

The folder contains `manifest.json` and `notifications.jsonl`. Do not edit the
hex bytes before sending them. A local AI can summarize the files, but the raw
files are the source of truth.

If the scan lists several devices, rerun with the address shown by the scan:

```powershell
py .\fitshow_capture.py --address AA:BB:CC:DD:EE:FF --seconds 120
```

## Safety and limitations

The utility does not test control commands. It only tests discovery, GATT
enumeration, and unsolicited notifications. A FitShow treadmill can accept
only one BLE client, so the official FitShow app must be closed during capture.
If the file has no notifications, that does not prove that the treadmill lacks
FitShow. The official protocol can be poll-driven. An active capture that
replays the official app's read-only polling sequence requires separate
authorization before any treadmill protocol writes are considered.
