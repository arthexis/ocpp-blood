"""Compare two owner-only saved snapshots. No live or write mode."""
import argparse
import json
import os
from pathlib import Path
import stat

from config_evidence import protected
from human import output


def read(path):
    fd = os.open(Path(path).expanduser(), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size > 262144):
            raise ValueError("private configuration snapshot required")
        data = json.loads(f.read(262145))
    if not isinstance(data, dict) or not isinstance(data.get("configuration"), list):
        raise ValueError(f"invalid configuration snapshot: {path}")
    cp = data.get("charger")
    if cp is not None and not isinstance(cp, str):
        raise ValueError("invalid snapshot charger")
    rows = {}
    for item in data["configuration"]:
        if (not isinstance(item, dict) or not isinstance(item.get("key"), str)
                or type(item.get("readonly")) is not bool):
            raise ValueError("invalid configuration snapshot entry")
        key, value = item["key"], item.get("value")
        if not key.isprintable():
            raise ValueError("invalid configuration snapshot key")
        if value is not None and not isinstance(value, str):
            raise ValueError("invalid configuration snapshot value")
        if key in rows:
            raise ValueError(f"duplicate configuration key: {key}")
        rows[key] = dict(value="[REDACTED]" if protected(key) else value, readonly=item["readonly"])
    return cp, rows


def compare_files(argv):
    parser = argparse.ArgumentParser(prog="ocpp-csms config", allow_abbrev=False, add_help=False)
    parser.add_argument("--cp")
    parser.add_argument("-j", "--json", action="store_true")
    parser.add_argument("items", nargs="*")
    a = parser.parse_intermixed_args(argv)
    if len(a.items) != 3 or a.items[0] != "diff":
        raise ValueError("Blood supports config diff with two private files only")
    if a.cp:
        raise ValueError("--cp is only valid when comparing one file with the live charger")
    left, old = read(a.items[1])
    right, new = read(a.items[2])
    changes = []
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) != new.get(key):
            kind = "added" if key not in old else "removed" if key not in new else "changed"
            changes.append(dict(key=key, change=kind, before=old.get(key), after=new.get(key)))
    if a.json:
        print(json.dumps(dict(mode="files", before=left, after=right,
                              different=bool(changes), changes=changes), ensure_ascii=False))
    else:
        lines = [f"Configuration diff (files): {len(changes)} difference(s)"]
        for row in changes:
            first, last = [row[k]["value"] if row[k] else "(missing)" for k in ("before", "after")]
            lines.append(f"  {row['key']}: {first} -> {last} [{row['change']}]")
        output(lines)
    return int(bool(changes))
