"""Optional lab evidence in a sealed copy. This module has no capture or write path."""
import json
import re

PRIVATE = set("rfidtagfreecharging tykey lpin simpin simcardpin pincode luser vpnuser key".split())
FRAGMENTS = ("password passwd pwd passphrase secret token psk authorizationkey authkey privatekey "
             "apikey accesskey clientsecret credential privatecredential securitykey sessionkey "
             "encryptkey softkey ssid").split()


def protected(key):
    name = "".join(c for c in key.lower() if c.isalnum())
    if name in {"ssid", "apssid", "simurfid"}:
        return False
    return (name in PRIVATE or bool(re.fullmatch(r"key\d+", name))
            or any(part in name for part in FRAGMENTS))


def clean(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    entries = obj.get("configurationKey")
    missing = obj.get("unknownKey")
    if entries is None:
        entries = []
    if missing is None:
        missing = []
    if not isinstance(entries, list) or not isinstance(missing, list) or not (entries or missing):
        return None
    if not all(isinstance(name, str) for name in missing):
        return None
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        key, readonly, value = (entry.get(k) for k in ("key", "readonly", "value"))
        if not isinstance(key, str) or type(readonly) is not bool:
            return None
        if value is not None and not isinstance(value, str):
            return None
        result.append(dict(key=key, readonly=readonly, value="[REDACTED]" if protected(key) else value))
    return dict(configuration=result, unknown=missing)


def configuration_history(db, after, limit):
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("Invalid historical configuration cursor or limit")
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='lab_config_v1'").fetchone():
        raise ValueError("no captured configuration history in this Blood snapshot")
    source = db.execute("SELECT source FROM identity").fetchone()[0]
    page = db.execute("""SELECT id,charger_id,received_at,coverage,body FROM lab_config_v1
                         WHERE id>? ORDER BY id LIMIT ?""", (after, limit+1)).fetchall()
    snapshots = []
    for row in page[:limit]:
        fields = clean(row["body"])
        if fields is None:
            continue
        if row["coverage"] not in ("full", "partial", "unknown"):
            raise ValueError("invalid configuration coverage")
        snapshots.append(dict(source_event_id=row["id"], charger_id=row["charger_id"],
                              at=row["received_at"], coverage=row["coverage"], **fields))
    cursor = dict(after=after, next=page[min(limit, len(page))-1]["id"] if page else after,
                  more=len(page) > limit)
    return dict(source_id=source, cursor=cursor, configuration_snapshots=snapshots)
