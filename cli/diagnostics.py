"""Inbound alerts and faults from sealed diagnostics snapshots."""
import json
import heapq
from history import MAX_ROWS, bounds, instant


def classify(row, faults):
    payload = json.loads(row["payload_json"])
    status = payload.get("status")
    action = row["action"]
    error = payload.get("errorCode")
    info = payload.get("info")
    cp = row["charger_id"]
    cid = payload.get("connectorId")
    if faults:
        if action == "StatusNotification" and status == "Faulted":
            return dict(received_at=row["received_at"], charger_id=cp, connector_id=cid,
                        charger_at=payload.get("timestamp"), status=status, error_code=error,
                        info=info, vendor_id=payload.get("vendorId"), vendor_error_code=payload.get("vendorErrorCode"))
        return None
    if action == "StatusNotification" and (status == "Faulted" or error not in (None, "", "NoError")):
        if (status, error, info) == ("Faulted", "InternalError", "EmergencyStop"):
            category, message = "emergency_stop", "Emergency stop detected"
        else:
            category, message = "charger_fault", "Charger reported a fault"
    elif action == "DiagnosticsStatusNotification" and status == "UploadFailed":
        category, message = "diagnostics", "Diagnostics upload failed"
    elif action == "FirmwareStatusNotification" and status in ("DownloadFailed", "InstallationFailed"):
        category, message = "firmware", f"Firmware {status}"
    else:
        return None
    details = dict(status=status, error_code=error, info=info, vendor_id=payload.get("vendorId"),
                   vendor_error_code=payload.get("vendorErrorCode"), reason=payload.get("reason"), connector_id=cid)
    item = dict(source_event_id=row["id"], source_kind="ocpp", at=row["received_at"], charger_id=cp,
                severity="error", category=category, message=message, action=action,
                details={k: v for k, v in details.items() if v not in (None, "")})
    if cid is not None:
        item["connector_id"] = cid
    if row["transaction_id"]:
        item["transaction_id"] = row["transaction_id"]
    return item


def diagnostics(db, a):
    faults = a.command == "faults"
    if not faults:
        if a.transaction is not None and a.transaction < 0:
            raise ValueError("--transaction/--txn must be zero or greater")
        if a.raw and not a.json:
            raise ValueError("--raw requires --json")
        if a.verbose and a.json:
            raise ValueError("--verbose cannot be combined with --json")
    if a.limit < 1:
        raise ValueError("--limit must be positive")
    if a.limit > MAX_ROWS and not getattr(a, "duration", None) and (faults or not a.no_limit):
        raise ValueError("Blood page limit exceeded")
    lower, upper = bounds(a)
    # The immutable CLI connection is dedicated to this invocation. Bound
    # SQLite work even when almost no rows pass the indexed filters.
    ticks = iter(range(5000))
    db.set_progress_handler(lambda: next(ticks, None) is None, 1000)
    try:
        result = latest(db, a, faults, lower, upper)
    finally:
        db.set_progress_handler(None, 0)
    if a.json:
        obj = {"faults": result} if faults else dict(schema="ocpp-csms/alert/v1", data=dict(alerts=result))
        print(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return

    def stamp(value):
        return instant(value).astimezone().isoformat(timespec="seconds") if a.local_time else value

    if not result:
        print("No recorded fault notifications." if faults else "No matching alerts.")
    for r in result:
        if faults:
            fields = [stamp(r["received_at"]), r["charger_id"], f"C{r['connector_id']}", "Faulted",
                      r["error_code"] or "UnknownError"]
            for key in ("charger_at", "info", "vendor_id", "vendor_error_code"):
                if r[key] not in (None, ""):
                    fields.append(f"{key}={stamp(r[key]) if key == 'charger_at' else r[key]}")
            lines = ["  ".join(fields)]
        else:
            lines = [f"{stamp(r['at'])} ERROR {r['charger_id']} {r['message']}"]
            fields = [f"{k}={r[k]}" for k in ("connector_id", "transaction_id") if k in r]
            fields.extend(f"{k}={v}" for k, v in r["details"].items())
            if fields:
                lines.append("  " + " ".join(fields))
        if not all(line.isprintable() for line in lines):
            raise ValueError("invalid display value")
        print(*lines, sep="\n")


def latest(db, a, faults, lower, upper):
    clauses = ["action='StatusNotification'" if faults else
               "action IN ('StatusNotification','FirmwareStatusNotification','DiagnosticsStatusNotification')"]
    values = []
    if a.charger is not None:
        clauses.append("charger_id=?")
        values.append(a.charger)
    if not faults and a.transaction is not None:
        clauses.append("transaction_id=? AND transaction_id<>0")
        values.append(a.transaction)
    sql = """SELECT id,received_at,charger_id,transaction_id,action,
             CASE WHEN length(CAST(payload_json AS BLOB))<=65536 THEN payload_json END AS payload_json
             FROM events WHERE """ + " AND ".join(clauses) + " LIMIT 10001"
    heap = []
    remaining = 16 * 1024 * 1024
    for index, row in enumerate(db.execute(sql, values)):
        if index == 10000:
            raise ValueError("Blood diagnostic scan exceeds 10000 candidates")
        at = instant(row["received_at"])
        if (lower and at < lower) or (upper and at > upper):
            continue
        payload = row["payload_json"]
        if payload is None or not isinstance(payload, str):
            raise ValueError("invalid or oversized diagnostic evidence")
        remaining -= len(payload.encode())
        if remaining < 0:
            raise ValueError("Blood diagnostic payload budget exceeded")
        item = classify(row, faults)
        if item is None:
            continue
        # Match classic receive timestamp and integer event ID ordering.
        entry = (row["received_at"], row["id"], item)
        if len(heap) < a.limit:
            heapq.heappush(heap, entry)
            if len(heap) > MAX_ROWS:
                raise ValueError("Blood page limit exceeded")
        else:
            heapq.heappushpop(heap, entry)
    return [item for _, _, item in sorted(heap)]
