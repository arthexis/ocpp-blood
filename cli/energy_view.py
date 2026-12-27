"""Offline energy statistics. Sample times and transaction completion times are distinct."""
from datetime import datetime, timezone, timedelta
from math import isfinite
from history import bounded, MAX_ROWS, instant
from replication import energy


def show(db, a, emit):
    if a.connector is not None and a.connector < 0:
        raise ValueError("-c/--connector must be zero or greater")
    lower = instant(a.since) if a.since is not None else None
    upper = instant(a.until) if a.until is not None else None
    if lower and upper and lower > upper:
        raise ValueError("--since must not be later than --until")

    def matches(at):
        return (not lower or at >= lower) and (not upper or at <= upper)

    count = total = 0
    completed = db.execute("""SELECT meter_stop-meter_start, coalesce(stopped_at,stop_received_at,last_activity_at)
        FROM transactions WHERE meter_stop IS NOT NULL AND (? IS NULL OR charger_id=?)
        AND (? IS NULL OR connector_id=?)""", (a.charger, a.charger, a.connector, a.connector))
    for delta, stamp in bounded(completed):
        if delta >= 0 and matches(instant(stamp)):
            count += 1
            total += delta

    rows = db.execute("""SELECT * FROM events WHERE action='MeterValues'
        AND (? IS NULL OR charger_id=?) ORDER BY id""", (a.charger, a.charger))
    series, fresh = [], {}
    now = datetime.now(timezone.utc)
    for sample in energy(bounded(rows)):
        if a.connector is not None and sample["connector_id"] != a.connector:
            continue
        at = instant(sample["at"])
        power, wh = sample["power_w"], sample["energy_wh"]
        if not matches(at) or (power is None and wh is None):
            continue
        if any(v is not None and not isfinite(v) for v in (power, wh)):
            raise ValueError("nonfinite meter reading")
        if len(series) >= MAX_ROWS:
            raise ValueError("Blood snapshot query exceeds 1000 rows")
        series.append({k: sample[k] for k in ("at", "charger_id", "connector_id", "transaction_id",
                                             "power_w", "energy_wh")})
        key = sample["charger_id"], sample["connector_id"]
        if power is not None and now - timedelta(seconds=120) <= at <= now:
            if key not in fresh or sample["at"] > fresh[key][0]:
                fresh[key] = sample["at"], power
    series.sort(key=lambda r: (r["at"], r["charger_id"], r["connector_id"] or -1))
    summary = dict(energy_wh=total, transactions=count, sample_count=len(series),
                   power_freshness_seconds=120, current_power_w=sum(p for _, p in fresh.values()) if fresh else None,
                   first_sample_at=series[0]["at"] if series else None,
                   last_sample_at=series[-1]["at"] if series else None)
    if a.json:
        return emit(dict(schema="ocpp-csms/energy/v1", data=dict(summary=summary, series=series)))
    print(f"Completed energy: {total} Wh")
    print(f"Completed transactions: {count}")
    print(f"Telemetry samples: {len(series)}")
    if series:
        for title, index in (("First", 0), ("Last", -1)):
            stamp = series[index]["at"]
            if a.local_time:
                stamp = instant(stamp).astimezone().isoformat(timespec="seconds")
            print(f"{title} sample: {stamp}")
