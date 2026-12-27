"""Inbound observations only. No maintenance requests or collector access."""
import json
from datetime import datetime, timezone
from history import bounded, instant, MAX_ROWS


def show(db, a):
    diag = a.command == "diagnose"
    if diag:
        if a.location is not None:
            if a.list:
                raise ValueError("--list cannot be combined with --location")
            raise ValueError("offline history only")
        if a.until or a.retries is not None or a.retry_interval is not None:
            raise ValueError("--until, --retries and --retry-interval require --location")
    limit = getattr(a, "limit", MAX_ROWS)
    if limit < 1:
        raise ValueError("--limit must be at least one" if diag else "--limit must be positive")
    if limit > MAX_ROWS:
        raise ValueError("Blood page limit exceeded")
    since = instant(a.since, datetime.now(timezone.utc)) if a.since else None
    action = "DiagnosticsStatusNotification" if diag else "FirmwareStatusNotification"
    rows = bounded(db.execute("""SELECT * FROM events WHERE action=?
        AND (? IS NULL OR charger_id=?) ORDER BY received_at, id""",
        (action, a.charger, a.charger)))
    items = []
    for row in rows:
        if since and instant(row["received_at"]) < since:
            continue
        payload = json.loads(row["payload_json"])
        state = payload.get("status") if isinstance(payload, dict) else None
        if not isinstance(state, str) or not state.isascii() or not state.isalpha() or len(state) > 64:
            raise ValueError("invalid recorded notification")
        item = dict(at=row["received_at"], cp=row["charger_id"], action=action,
                    direction="in", status=state)
        if diag:
            item.update(file_name=None, event_id=row["id"])
        else:
            item.update(id=row["id"], retrieve_date=None)
        items.append(item)
    if not items:
        raise ValueError("no matching notification evidence in snapshot")
    if a.command == "firmware status":
        items = list({item["cp"]: item for item in items}.values())
    items = items[-limit:]
    if a.json:
        print(json.dumps({"events": items}, ensure_ascii=False))
        return
    for item in items:
        direction = " (in)" if diag else ""
        print(f"{item['at']} {item['cp']} {action}{direction} {item['status']}")
    if diag:
        print("Notifications are observations; without OCPP message IDs, request/notification association is not guaranteed.")
    else:
        print("Recorded observations; not confirmation of firmware compatibility or successful installation.")
