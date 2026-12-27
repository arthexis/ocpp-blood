"""Bounded offline text rendering. Only print a report after validating its lines."""
import re
from pathlib import Path
from history import instant


def output(lines):
    if any(line and not line.isprintable() for line in lines):
        raise ValueError("invalid display value")
    print(*lines, sep="\n")


def state(c):
    return c["derived_status"] or c["status"] or "Unknown"


def seen(c):
    return re.sub(r"(\d\d:\d\d:\d\d)\.\d+", r"\1", c["last_seen"] or "-")


def details(c, indent=""):
    lines = []
    if c["error_code"] and c["error_code"] != "NoError":
        lines.append(indent + "Error: " + c["error_code"])
    if c["info"]:
        lines.append(indent + "Info: " + c["info"])
    return lines


def print_status(data, a):
    chargers = data["chargers"]
    if a.charger is not None:
        if not chargers:
            return output([f"{a.charger}: no recorded activity"])
        c = chargers[0]
        lines = [c["id"], "Connected: no", "Connected since: -", "Protocol: not negotiated",
                 "Last seen: " + seen(c), "Status: " + state(c)]
        if c["derived_status"] != c["status"]:
            lines.append("OCPP status: " + (c["status"] or "not reported"))
        lines.extend(details(c))
        if not c["connectors"]:
            lines.extend(("Charging: no", "Transaction: -", "RFID: -", "Started: -"))
        else:
            lines.append("Connectors:")
        for connector in c["connectors"]:
            lines.append(f"Connector {connector['id']}: {state(connector)}")
            lines.extend(details(connector, "  "))
            tx = connector["transaction"] or {}
            charging = "unknown"
            if connector["status"] == "Charging":
                charging = "yes"
            elif connector["status"] in ("Available", "Finishing", "Unavailable", "Faulted"):
                charging = "no"
            lines.extend(("  Charging: " + charging, f"  Transaction: {tx.get('id', '-')}",
                          "  RFID: " + (tx.get("rfid") or "-"), "  Started: " + (tx.get("started_at") or "-")))
        return output(lines)
    lines = ["CSMS: stopped", "Started: -", "Database: ok", "Schema (code): 2", "Schema (database): 2",
             "JSON archive: missing", "RFID authorization: offline-unknown (invalid)",
             f"Data dir: {a.directory}", ""]
    if a.command == "cps":
        lines = []
    if not chargers:
        return output(lines + ["No chargers recorded."])
    columns = sorted({x["id"] for c in chargers for x in c["connectors"]})
    headers = [f"State C{i}" for i in columns] or ["Status"]
    widths = [max(12, len(h)) for h in headers]
    width = max(22, max(len(c["id"]) + 2 for c in chargers))

    def line(name, connected, cells, last):
        return (f"{name:<{width}} {connected:<10} " +
                "  ".join(f"{v:<{w}}" for v, w in zip(cells, widths)) + "  " + last)

    if a.command != "cps":
        lines.append("Chargers:")
    lines.append(line("ID", "Connected", headers, "Last seen"))
    for c in chargers:
        states = {x["id"]: state(x) for x in c["connectors"]}
        lines.append(line(c["id"], "no", [states.get(i, "-") for i in columns] or [state(c)], seen(c)))
    output(lines)


def summarize(item, received):
    energy = item["energy_wh"]
    estimated = energy is None or energy < 0
    if estimated:
        energy = None
    meters = item.get("meters", [])
    dates, soc, latest = [], [], {}
    count = 0
    for at, entries in meters:
        if received:
            dates.append(at)
        for entry in entries:
            if not received and entry.get("timestamp"):
                dates.append(entry["timestamp"])
            for sample in entry.get("sampledValue", []):
                count += 1
                key, unit, raw = (sample.get(k) for k in ("measurand", "unit", "value"))
                if isinstance(raw, str) and isinstance(unit, str):
                    if key == "Energy.Active.Import.Register":
                        latest["energy"] = f"{raw} {unit}"
                    if key == "Power.Active.Import":
                        latest["power"] = f"{raw} {unit}"
                try:
                    value = float(raw)
                except (TypeError, ValueError, OverflowError):
                    continue
                if key == "SoC" and unit in (None, "Percent") and 0 <= value <= 100:
                    soc.append(round(value))
                if estimated and key == "Energy.Active.Import.Register" and unit in (None, "Wh", "kWh"):
                    delta = value * (1000 if unit == "kWh" else 1) - item["meter_start_wh"]
                    if 0 <= delta < float("inf"):
                        energy = round(delta)
    return dict(energy=energy, estimated=estimated, messages=len(meters), samples=count, latest=latest,
                first=min(dates, default=None), last=max(dates, default=None),
                soc=f"{soc[0] if len(soc)>1 else '-'} {soc[-1] if soc else '-'}")


def detail(item, a):
    def display(value):
        if value and a.local_time:
            return instant(value).astimezone().isoformat()
        return value or "-"

    m = summarize(item, a.receive_time)
    start, stop = item["started_at"], item["stopped_at"]
    lines = [f"Transaction {item['id']}", f"Status:       {item['state']}", "Origin:       local",
             f"Charger:      {item['charger_id']}", f"Connector:    {item['connector_id']}",
             f"RFID:         {item['rfid'] or '-'}", "", f"Started:      {display(start)}",
             f"Stopped:      {display(stop)}"]
    if start and stop and instant(stop) >= instant(start):
        minutes, seconds = divmod(int((instant(stop) - instant(start)).total_seconds()), 60)
        hours, minutes = divmod(minutes, 60)
        duration = (f"{hours}h " if hours else "") + (f"{minutes}m " if hours or minutes else "") + f"{seconds}s"
        lines.append(f"Duration:     {duration}")
    at = item["last_activity_at"]
    stamp = (at.astimezone() if a.local_time else at).isoformat(timespec="minutes")
    lines.extend(("Event time:   " + (stamp if a.local_time else stamp.replace("+00:00", "Z")),
                  f"Meter start:  {item['meter_start_wh']}",
                  f"Meter stop:   {item['meter_stop_wh'] if item['meter_stop_wh'] is not None else '-'}"))
    wh = m["energy"]
    if wh is not None:
        value = f"{wh / 1000:.3f} kWh" if wh >= 1000 else f"{wh} Wh"
        lines.append("Energy:       " + value + (" (live)" if m["estimated"] else ""))
    lines.extend(("", "MeterValues:", f"  messages:   {m['messages']}", f"  samples:    {m['samples']}",
                  "  first:      " + display(m["first"]), "  last:       " + display(m["last"])))
    for name in ("energy", "power"):
        if name in m["latest"]:
            lines.append(f"  latest {name}: {m['latest'][name]}")
    return lines + ["", f"Archive:      {Path(a.directory).expanduser() / 'blood.db'}"]
