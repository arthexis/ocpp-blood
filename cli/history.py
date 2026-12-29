"""Read bounded Blood transaction projections without touching a service."""
from datetime import datetime, timedelta, timezone
import json
import re

MAX_ROWS = 1000
UTC = timezone.utc
DURATION = re.compile(r"([0-9]+(?:\.[0-9]+)?)([smhdw])", re.I)


def instant(value, now=None):
    match = DURATION.fullmatch(value.strip()) if now else None
    if match:
        scale = dict(s=1, m=60, h=3600, d=86400, w=604800)[match[2].lower()]
        return now - timedelta(seconds=float(match[1]) * scale)
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Invalid timestamp: {value}") from None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def bounds(a):
    now = datetime.now(UTC)
    if a.command == "txn":
        shortcuts = sum((bool(a.between), a.at is not None, a.today))
        if shortcuts and (a.since or a.until):
            raise ValueError("--between/--at/--today cannot be combined with --since or --until")
        if shortcuts > 1:
            raise ValueError("--between, --at, and --today are mutually exclusive")
        if a.today or a.at is not None:
            day = now if a.today else instant(a.at, now)
            start = day.replace(hour=0, minute=0, second=0, microsecond=0)
            return start, start + timedelta(days=1, microseconds=-1)
    first, last = getattr(a, "between", None) or (a.since, a.until)
    lower = instant(first, now) if first else None
    upper = instant(last, now) if last else None
    if getattr(a, "duration", None):
        floor = instant(a.duration, upper or now)
        lower = max(lower, floor) if lower else floor
    if lower and upper and lower > upper:
        if a.command in ("events", "alerts", "faults"):
            raise ValueError("--since must be earlier than or equal to --until")
        raise ValueError("lower time bound must not be after upper time bound")
    return lower, upper


def bounded(cursor):
    rows = cursor.fetchmany(MAX_ROWS + 1)
    if len(rows) > MAX_ROWS:
        raise ValueError("Blood snapshot query exceeds 1000 rows")
    return rows


def select(db, a):
    if a.events and a.json:
        raise ValueError("--events is not available with --json")
    if a.transaction_id is not None and a.transaction_id < 0:
        raise ValueError("transaction ID must be zero or greater")
    if a.connector is not None and a.connector < 0:
        flag = "--connector/--c" if a.json else "-c/--connector"
        raise ValueError(flag + " must be zero or greater")
    if a.limit is not None and a.limit < 1:
        raise ValueError("--limit must be at least 1")
    if a.events and a.transaction_id is None:
        raise ValueError("--events requires a transaction ID")
    if a.transaction_id is not None and any((a.active, a.last, a.charger, a.connector is not None,
            a.id_tag, a.since, a.until, a.between, a.at, a.today, a.limit, a.no_limit)):
        raise ValueError("transaction ID cannot be combined with list filters or selectors")
    if (a.limit or 0) > MAX_ROWS:
        raise ValueError("unsupported by Blood offline CLI")
    lower, upper = bounds(a)
    clauses, values = ["1"], []
    for key, value in (("transaction_id", a.transaction_id), ("connector_id", a.connector),
                       ("charger_id", a.charger), ("id_tag", a.id_tag)):
        if value is not None:
            clauses.append(key + "=?")
            values.append(value)
    if a.active:
        clauses.append("state='open'")
    scope = "SELECT * FROM transactions WHERE " + " AND ".join(clauses)
    windowed = lower is not None or upper is not None
    scan_limit = 10000 if windowed else MAX_ROWS
    budget = scan_limit
    complete = a.active or a.no_limit
    take = 1 if a.last else MAX_ROWS if complete else a.limit or 20
    selected = []
    remaining_meters = budget
    remaining_bytes = 16 * 1024 * 1024
    # Stream one ordered SQLite cursor. Never restart at OFFSET or prune
    # by start time: a later meter can move an old transaction into range.
    cursor = db.execute(scope + " ORDER BY transaction_id LIMIT ?", [*values, budget + 1])
    while rows := cursor.fetchmany(128):
        budget -= len(rows)
        if budget < 0:
            raise ValueError(f"Blood snapshot query exceeds {scan_limit} rows")
        items = page_items(rows, a)
        # Drive the join from this page so the native (charger, tx, id)
        # history index can seek to each transaction independently.
        meters = db.execute(f"""SELECT e.charger_id,e.transaction_id,e.received_at,
            CASE WHEN length(CAST(e.payload_json AS BLOB)) <= ? THEN e.payload_json END AS payload_json
            FROM ({scope} AND transaction_id BETWEEN ? AND ?) t CROSS JOIN events e
            WHERE e.charger_id=t.charger_id AND e.transaction_id=t.transaction_id
              AND e.action='MeterValues' ORDER BY t.transaction_id,e.id LIMIT ?""",
            [remaining_bytes, *values, rows[0]["transaction_id"], rows[-1]["transaction_id"], remaining_meters + 1])
        for r in meters:
            remaining_meters -= 1
            if remaining_meters < 0:
                raise ValueError(f"Blood snapshot query exceeds {scan_limit} rows")
            if r["payload_json"] is None:
                raise ValueError("Blood meter payload budget exceeded")
            remaining_bytes -= len(r["payload_json"].encode("utf-8"))
            if remaining_bytes < 0:
                raise ValueError("Blood meter payload budget exceeded")
            item = items[(r["charger_id"], r["transaction_id"])]
            entries = [] if a.json and a.receive_time else json.loads(r["payload_json"]).get("meterValue", [])
            if not a.json:
                item.setdefault("meters", []).append((r["received_at"], entries))
            stamps = [r["received_at"]] if a.receive_time else [m["timestamp"] for m in entries]
            for value in stamps:
                item["last_activity_at"] = max(item["last_activity_at"], instant(value))
        selected.extend(item for item in items.values()
                        if (not lower or lower <= item["last_activity_at"])
                        and (not upper or upper >= item["last_activity_at"]))
        if complete and not a.last and len(selected) > MAX_ROWS:
            raise ValueError("Blood snapshot query exceeds 1000 rows")
        selected.sort(key=lambda item: (item["last_activity_at"], item["id"]), reverse=True)
        del selected[take:]
    return selected


def page_items(rows, a):
    items = {}
    for r in rows:
        start = r["start_received_at"] if a.receive_time else r["started_at"]
        stop = r["stop_received_at"] if a.receive_time else r["stopped_at"]
        stamp = max(instant(v) for v in (start, stop, r["last_activity_at"] if a.receive_time else None) if v)
        energy = None if r["meter_stop"] is None else r["meter_stop"] - r["meter_start"]
        items[(r["charger_id"], r["transaction_id"])] = dict(
            id=r["transaction_id"], charger_id=r["charger_id"], connector_id=r["connector_id"],
            rfid=r["id_tag"], state=r["state"], active=r["state"] == "open",
            started_at=start, stopped_at=stop, meter_start_wh=r["meter_start"],
            meter_stop_wh=r["meter_stop"], energy_wh=energy, last_activity_at=stamp)
    return items


def transactions(db, a, render):
    from human import detail, output
    rows = select(db, a)
    if a.json:
        for item in rows:
            item["last_activity_at"] = iso(item["last_activity_at"])
        print(json.dumps(dict(schema="ocpp-csms/transactions/v1", data=dict(transactions=rows)),
                         sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        return
    if a.transaction_id is not None:
        if rows:
            lines = detail(rows[0], a)
            if a.events:
                events = bounded(db.execute("""SELECT * FROM events WHERE transaction_id=?
                    ORDER BY received_at,id""", (a.transaction_id,)))
                if any(row["charger_id"] != rows[0]["charger_id"] for row in events):
                    raise ValueError("ambiguous transaction owner")
                lines.append("")
                if events:
                    lines.extend((f"Transaction {a.transaction_id} OCPP events", ""))
                    lines.extend(render(events, local=a.local_time))
                else:
                    lines.append("No matching events.")
            return output(lines)
        print(f"Transaction {a.transaction_id} not found.")
        return
    print_table(rows, a)


def tagged_report(db, a):
    if not a.id_tag or not a.id_tag.isprintable() or len(a.id_tag) > 20:
        raise ValueError("expected a printable OCPP 1.6 tag")
    rows = select(db, a)
    known = [r["energy_wh"] for r in rows
             if r["energy_wh"] is not None and r["energy_wh"] >= 0]
    wh = sum(known)
    total = f"{wh / 1000:.3f} kWh" if wh >= 1000 else f"{wh} Wh"
    if len(known) != len(rows):
        total += f" ({len(known)} of {len(rows)} transactions)"
    print(f"RFID {a.id_tag}\n")
    print_table(rows, a)
    print(f"\nTransactions: {len(rows)}\nEnergy:       {total}")


def print_table(rows, a):
    from human import summarize
    if not rows:
        print("No transactions.")
        return
    table = [("TXN", "STATUS", "CHARGER", "C", "RFID", "KWH", "SoC %", "EVENT TIME")]
    for item in rows:
        at = item["last_activity_at"]
        label = (at.astimezone() if a.local_time else at).isoformat(timespec="minutes")
        meter = summarize(item, a.receive_time)
        energy = meter["energy"]
        table.append((str(item["id"]), item["state"], item["charger_id"], str(item["connector_id"]),
                      item["rfid"] or "-", "-" if energy is None else f"{energy / 1000:.2f}",
                      meter["soc"], label if a.local_time else label.replace("+00:00", "Z")))
    if any(not cell.isprintable() for row in table for cell in row):
        raise ValueError("invalid transaction display value")
    widths = [max(map(len, column)) for column in zip(*table)]
    for row in table:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())
