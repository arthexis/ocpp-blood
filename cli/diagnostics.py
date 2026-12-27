"""Inbound alerts and faults from sealed diagnostics snapshots."""
import json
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
        if a.no_limit:
            raise ValueError("unsupported by Blood offline CLI")
        if a.transaction is not None and a.transaction < 0:
            raise ValueError("--transaction/--txn must be zero or greater")
        if a.raw and not a.json:
            raise ValueError("--raw requires --json")
        if a.verbose and a.json:
            raise ValueError("--verbose cannot be combined with --json")
    if a.limit < 1:
        raise ValueError("--limit must be positive")
    if a.limit > MAX_ROWS and not getattr(a, "duration", None):
        raise ValueError("Blood page limit exceeded")
    lower, upper = bounds(a)
    result = []
    for row in db.execute("""SELECT * FROM events WHERE action IN
            ('StatusNotification','FirmwareStatusNotification','DiagnosticsStatusNotification')
            AND (? IS NULL OR charger_id=?) ORDER BY received_at DESC,id DESC""", (a.charger, a.charger)):
        if not faults and a.transaction is not None and a.transaction != (row["transaction_id"] or None):
            continue
        at = instant(row["received_at"])
        if (lower and at < lower) or (upper and at > upper):
            continue
        if item := classify(row, faults):
            result.append(item)
            if len(result) > MAX_ROWS:
                raise ValueError("Blood page limit exceeded")
            if len(result) == a.limit:
                break
    result.reverse()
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
