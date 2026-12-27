"""Nominal ratings are explicit operator metadata, never inferred from samples."""
import json
import os
from pathlib import Path
import stat
from human import output


def watts(value):
    return type(value) is int and 0 < value <= 10_000_000


def load(directory):
    path = Path(directory).expanduser() / "charger-ratings.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    except OSError:
        raise ValueError("Unsafe charger ratings file") from None
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > 65536):
            raise ValueError("Unsafe charger ratings file")
        rows = json.loads(file.read(65537))
    if not isinstance(rows, dict):
        raise ValueError("Charger ratings must be a JSON object")
    for cp, config in rows.items():
        if not cp or not cp.isprintable() or not isinstance(config, dict):
            raise ValueError("Invalid charger rating entry")
        if set(config) - {"default_w", "connectors"}:
            raise ValueError("Unknown charger rating field")
        if config.get("default_w") is not None and not watts(config["default_w"]):
            raise ValueError("Invalid charger default rating")
        overrides = config.get("connectors", {})
        if not isinstance(overrides, dict):
            raise ValueError("Invalid connector rating mapping")
        for key, value in overrides.items():
            if not key.isascii() or not key.isdecimal() or key.startswith("0") or not watts(value):
                raise ValueError("Invalid connector nominal power rating")
    return rows


def attach(data, directory):
    rows = load(directory)
    for cp in data["chargers"]:
        config = rows.get(cp["id"], {})
        default = config.get("default_w")
        cp["rated_power_w"] = default
        for c in cp["connectors"]:
            override = config.get("connectors", {}).get(str(c["id"]))
            c["rated_power_w"] = override or default
            c["rating_scope"] = "connector" if override else "charger" if default else None


def show(db, a, status):
    rows = load(a.directory)
    if a.command == "rating show":
        cp = a.cp
        if not cp:
            ids = db.execute("SELECT DISTINCT charger_id FROM events LIMIT 2").fetchall()
            if len(ids) != 1:
                raise ValueError("Specify --cp unless exactly one charge point is known")
            cp = ids[0][0]
        if a.connector == "all":
            known = status(db, cp)["chargers"]
            if not any(x["id"] > 0 for c in known for x in c["connectors"]):
                raise ValueError("No known physical connectors; specify an explicit --connector")
        elif a.connector is not None and (not a.connector.isdecimal() or int(a.connector) < 1):
            raise ValueError("Connector must be a positive integer or 'all'; connector 0 is a charge-point aggregate")
        rows = {cp: rows.get(cp, {})}
    if a.json:
        print(json.dumps(rows, sort_keys=True))
        return
    lines = []
    for cp, config in rows.items():
        if not config:
            lines.append(f"{cp}: no nominal rating configured")
        if config.get("default_w") is not None:
            lines.append(f"{cp}: default {config['default_w']/1000:g} kW (charger-wide)")
        for key, value in sorted(config.get("connectors", {}).items(), key=lambda pair: int(pair[0])):
            lines.append(f"{cp}: C{key} {value/1000:g} kW (connector override)")
    if lines:
        output(lines)
