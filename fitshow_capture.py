#!/usr/bin/env python3
"""Read-only BLE inventory and notification capture for FitShow treadmills.

This program never writes a treadmill protocol frame. It only scans, connects,
reads the GATT service table exposed by the device, enables notifications on
characteristics that advertise notify or indicate, and records the bytes that
the device sends by itself.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from bleak import BleakClient, BleakScanner


LIKELY_NAME = re.compile(r"(?:s7y|vevor|fitshow|^fs[-_]|walking\s*pad|treadmill)", re.I)


def short_uuid(value: str) -> str:
    value = value.lower()
    if value.startswith("0000") and value.endswith("-0000-1000-8000-00805f9b34fb"):
        return value[4:8]
    return value


@dataclass(frozen=True)
class Candidate:
    address: str
    name: str
    rssi: int | None
    advertised_services: tuple[str, ...]


def likely_treadmill(name: str, services: list[str] | tuple[str, ...]) -> bool:
    return bool(LIKELY_NAME.search(name)) or any(
        short_uuid(value) in {"fff0", "ffe0", "ae00", "1826"}
        for value in services
    )


def candidates_from_scan(found: dict) -> list[Candidate]:
    candidates = []
    for device, advertisement in found.values():
        name = (advertisement.local_name or device.name or "").strip()
        services = tuple(sorted({str(value).lower() for value in advertisement.service_uuids}))
        if not likely_treadmill(name, services):
            continue
        candidates.append(
            Candidate(
                address=device.address,
                name=name or "(unnamed)",
                rssi=advertisement.rssi,
                advertised_services=services,
            )
        )
    return sorted(candidates, key=lambda item: (item.name.casefold(), item.address.casefold()))


def safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return value or "device"


def output_directory(root: Path, name: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = root / f"fitshow-capture-{safe_name(name)}-{stamp}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_json_line(output, kind: str, **fields) -> None:
    output.write(json.dumps({"kind": kind, **fields}, sort_keys=True) + "\n")
    output.flush()


async def scan() -> list[Candidate]:
    found = await BleakScanner.discover(return_adv=True)
    return candidates_from_scan(found)


def choose(candidates: list[Candidate], address: str | None) -> Candidate:
    if address:
        wanted = address.casefold()
        for item in candidates:
            if item.address.casefold() == wanted:
                return item
        raise SystemExit(f"No likely treadmill with address {address!r} was found.")
    if not candidates:
        raise SystemExit(
            "No likely treadmill was found. Wake the treadmill, close FitShow, "
            "and run the capture again."
        )
    print("Likely treadmill devices")
    for index, item in enumerate(candidates, 1):
        rssi = "?" if item.rssi is None else str(item.rssi)
        services = ", ".join(item.advertised_services) or "none advertised"
        print(f"  {index}. {item.name}  {item.address}  RSSI {rssi}  services {services}")
    if len(candidates) == 1:
        return candidates[0]
    try:
        selected = int(input("Choose a device number: ")) - 1
        return candidates[selected]
    except (ValueError, EOFError, IndexError) as error:
        raise SystemExit("No valid device was selected.") from error


async def capture(candidate: Candidate, destination: Path, seconds: float) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    events_path = destination / "notifications.jsonl"
    manifest_path = destination / "manifest.json"
    disconnected = asyncio.Event()
    started = monotonic()

    def on_disconnect(_client) -> None:
        disconnected.set()

    client = BleakClient(candidate.address, disconnected_callback=on_disconnect)
    try:
        await client.connect()
        services = []
        notify_chars = []
        for service in client.services:
            chars = []
            for characteristic in service.characteristics:
                properties = sorted(characteristic.properties)
                item = {
                    "uuid": characteristic.uuid,
                    "handle": characteristic.handle,
                    "properties": properties,
                }
                chars.append(item)
                if "notify" in properties or "indicate" in properties:
                    notify_chars.append(characteristic)
            services.append({"uuid": service.uuid, "handle": service.handle, "characteristics": chars})

        manifest = {
            "capture_version": 1,
            "read_only": True,
            "device": asdict(candidate),
            "connected_address": client.address,
            "services": services,
            "notification_characteristics": [item.uuid for item in notify_chars],
            "note": "No treadmill protocol writes are performed. Notification subscriptions only.",
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        with events_path.open("w", encoding="utf-8") as events:
            write_json_line(events, "capture_started", monotonic_seconds=0.0)

            def on_notify(characteristic, data) -> None:
                write_json_line(
                    events,
                    "notification",
                    monotonic_seconds=round(monotonic() - started, 6),
                    characteristic=characteristic.uuid,
                    handle=characteristic.handle,
                    hex=bytes(data).hex(" "),
                )

            subscribed = []
            for characteristic in notify_chars:
                try:
                    await client.start_notify(characteristic, on_notify)
                    subscribed.append(characteristic.uuid)
                except Exception as error:
                    write_json_line(
                        events,
                        "subscription_error",
                        characteristic=characteristic.uuid,
                        error=repr(error),
                    )
            write_json_line(events, "subscriptions", characteristics=subscribed)
            print(f"Connected. Recording unsolicited notifications for {seconds:g} seconds.")
            print("Use the physical remote for idle, start, speed, pause, and stop changes.")
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=seconds)
            except asyncio.TimeoutError:
                pass
            write_json_line(events, "capture_finished", monotonic_seconds=round(monotonic() - started, 6))
    finally:
        if client.is_connected:
            await client.disconnect()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", help="BLE address shown by a previous scan")
    parser.add_argument("--seconds", type=float, default=90, help="capture duration, default 90")
    parser.add_argument("--output", type=Path, default=Path("captures"), help="output folder")
    return parser.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.seconds <= 0:
        raise SystemExit("--seconds must be positive")
    print("Scanning for likely FitShow or treadmill BLE devices...")
    candidate = choose(await scan(), args.address)
    destination = output_directory(args.output, candidate.name)
    print(f"Writing capture to {destination}")
    await capture(candidate, destination, args.seconds)
    print(f"Capture complete. Send the entire folder {destination}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main(sys.argv[1:])))
    except KeyboardInterrupt:
        raise SystemExit("Capture cancelled.")
