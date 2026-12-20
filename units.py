import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from history import data_dir

SPEED_UNITS = ("km/h", "mph")
DEFAULT_SPEED_UNIT = SPEED_UNITS[0]
MPH_PER_KMH = 0.621371192237334


def valid_speed_unit(unit):
    return unit in SPEED_UNITS


def convert_speed(kmh, unit):
    return kmh if unit == "km/h" else kmh * MPH_PER_KMH


def speed_value(kmh, unit):
    return f"{convert_speed(kmh, unit):.1f} {unit}"


def speed_number(kmh, unit):
    value = convert_speed(kmh, unit)
    return f"{value:g}" if unit == "km/h" else f"{value:.1f}"


def preset_value(kmh, unit):
    return f"{speed_number(kmh, unit)} {unit}"


def speed_unit_title(key, unit):
    titles = {
        "speed": f"Speed · {unit}",
        "trend": f"Average speed by walk · {unit}",
        "avg": f"Average speed · {unit}",
        "peak": f"Top speed · {unit}",
        "fast": f"Fastest walk avg · {unit}",
    }
    if key in titles:
        return titles[key]
    return None


def speed_zones(unit):
    easy = speed_number(2, unit)
    brisk = speed_number(4, unit)
    return [
        f"<{easy} {unit}",
        f"{easy} to <{brisk} {unit}",
        f"{brisk}+ {unit}",
    ]


def load_speed_unit():
    try:
        settings = json.loads((data_dir() / "settings.json").read_text())
        unit = settings.get("speed_unit")
        if valid_speed_unit(unit):
            return unit
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return DEFAULT_SPEED_UNIT


def save_speed_unit(unit):
    if not valid_speed_unit(unit):
        raise ValueError(unit)
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=directory, delete=False) as file:
        json.dump({"speed_unit": unit}, file)
    Path(file.name).replace(directory / "settings.json")
