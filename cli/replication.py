"""Page-local telemetry and transaction-wide evidence for sealed snapshots."""
import hashlib
import json
from datetime import datetime, timezone
from math import isfinite

from history import bounded, instant, iso

REGISTER = "Energy.Active.Import.Register"
CHANNELS = {
    "SoC": ("soc", "Percent", 0, 100),
    "Voltage": ("voltage_v", "V", 0, 1e6),
    "Current.Import": ("current_import_a", "A", 0, 1e6),
    "Current.Offered": ("current_offered_a", "A", 0, 1e6),
    "Temperature": ("temperature_c", "Celsius", -273.15, 1000),
}


def utc(value, precision="auto"):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec=precision).replace("+00:00", "Z")


def number(sample):
    try:
        value = float(sample["value"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return None
    return value if isfinite(value) else None


def register(samples, name, unit):
    values = {}
    for sample in samples:
        if sample.get("measurand") != name or sample.get("unit") not in (unit, "k" + unit):
            continue
        value = number(sample)
        if value is not None:
            values[sample.get("phase") or None] = value if sample["unit"] == unit else value * 1000
    if values:
        return values[None] if None in values else sum(values.values())


def channels(samples):
    items, scalars = [], {}
    for sample in samples[:64]:
        name = sample.get("measurand")
        if name not in CHANNELS or isinstance(sample.get("value"), bool):
            continue
        key, unit, low, high = CHANNELS[name]
        value = number(sample)
        if sample.get("unit") != unit or value is None or not low <= value <= high:
            continue
        phase = sample.get("phase")
        item = dict(measurand=name, unit=unit, value=value)
        if phase is None:
            scalars.setdefault(key, set()).add(value)
        elif isinstance(phase, str) and 1 <= len(phase) <= 32:
            item["phase"] = phase
        else:
            continue
        for field in ("context", "location"):
            label = sample.get(field)
            if isinstance(label, str) and 1 <= len(label) <= 64:
                item[field] = label
        items.append(item)
    if not items:
        return {}
    out = {k: next(iter(v)) for k, v in scalars.items() if len(v) == 1}
    out["meter_channels"] = items
    if "soc" in out:
        out["soc_provenance"] = "ocpp-meter-values"
    return out


def energy(rows):
    for row in rows:
        if row["action"] != "MeterValues":
            continue
        payload = json.loads(row["payload_json"])
        for index, entry in enumerate(payload.get("meterValue", [])):
            samples = entry.get("sampledValue", [])
            power = register(samples, "Power.Active.Import", "W")
            wh = register(samples, REGISTER, "Wh")
            telemetry = channels(samples)
            if power is None and wh is None and not telemetry:
                continue
            try:
                at = iso(instant(entry["timestamp"]))
            except (KeyError, ValueError):
                continue
            yield dict(source_event_id=row["id"], sample_index=index, at=at,
                       charger_id=row["charger_id"], connector_id=payload.get("connectorId"),
                       transaction_id=row["transaction_id"] or payload.get("transactionId"),
                       power_w=power, energy_wh=wh, **telemetry)


def projections(db, page):
    wanted = {(r["charger_id"], r["transaction_id"]) for r in page if r["transaction_id"]}
    if not wanted:
        return []
    ids = sorted({tx for _, tx in wanted})
    marks = ",".join("?" for _ in ids)
    txs = bounded(db.execute(f"SELECT * FROM transactions WHERE transaction_id IN ({marks}) ORDER BY transaction_id", ids))
    meters = {i: [] for i in ids}
    for row in bounded(db.execute(f"""SELECT charger_id,transaction_id,received_at,payload_json
        FROM events WHERE action='MeterValues' AND transaction_id IN ({marks}) ORDER BY id""", ids)):
        if (row["charger_id"], row["transaction_id"]) in wanted:
            meters[row["transaction_id"]].append(row)
    result = []
    for tx in txs:
        key = (tx["charger_id"], tx["transaction_id"])
        if key not in wanted or any(i == key[1] and cp != key[0] for cp, i in wanted):
            raise ValueError("ambiguous transaction owner")
        result.append(project(tx, meters[key[1]]))
    return result


def project(tx, meters):
    active = tx["state"] == "open"
    initial, final = tx["meter_start"], tx["meter_stop"]
    readings, times = [], []
    latest = delta = None
    activity = [instant(tx[k]) for k in ("started_at", "stopped_at") if tx[k]]
    for i, row in enumerate(meters):
        for j, entry in enumerate(json.loads(row["payload_json"]).get("meterValue", [])):
            stamp = utc(entry.get("timestamp"))
            times.append(dict(payload_index=i, sample_index=j, event_at=stamp,
                              received_at=utc(row["received_at"])))
            if stamp:
                activity.append(instant(stamp))
            for sample in entry.get("sampledValue", []):
                value = number(sample)
                if value is None:
                    continue
                if (sample.get("measurand") == "SoC" and sample.get("unit", "Percent") == "Percent"
                        and 0 <= value <= 100):
                    readings.append(round(value))
                if not stamp or sample.get("measurand") != REGISTER:
                    continue
                unit = sample.get("unit", "Wh")
                if unit not in ("Wh", "kWh") or sample.get("context") in ("Transaction.Begin", "Transaction.End"):
                    continue
                wh = value * (1000 if unit == "kWh" else 1)
                if initial >= 0 and wh >= initial and (latest is None or instant(stamp) > latest):
                    latest, delta = instant(stamp), round(wh - initial)
    item = dict(id=tx["transaction_id"], charger_id=tx["charger_id"], connector_id=tx["connector_id"],
                rfid=tx["id_tag"], state=tx["state"], active=active,
                started_at=utc(tx["started_at"], "milliseconds"), stopped_at=utc(tx["stopped_at"], "milliseconds"),
                meter_start_wh=initial, meter_stop_wh=final, energy_wh=None if final is None else final - initial,
                last_activity_at=iso(max(activity)), start_event_at=utc(tx["started_at"]),
                stop_event_at=utc(tx["stopped_at"]), start_received_at=utc(tx["start_received_at"]),
                stop_received_at=utc(tx["stop_received_at"]), meter_sample_times=times,
                soc_start=readings[0] if len(readings) > 1 else None, soc_end=readings[-1] if readings else None,
                quality=dict(active=active, incomplete=active, missing_meter=final is None))
    if active:
        reason = "missing_start" if initial < 0 else "missing_sample"
        item.update(live_energy_wh=delta, live_energy_observed_at=iso(latest) if latest else None,
                    live_energy_reason=reason if delta is None else None, live_energy_measurand=REGISTER)
    canonical = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    item["revision_fingerprint"] = hashlib.sha256(canonical.encode()).hexdigest()
    return item
