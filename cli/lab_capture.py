"""SIM-only GetConfiguration experiment. No transport or live database input."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

VISIBLE = {"HeartbeatInterval", "MeterValueSampleInterval", "NumberOfConnectors"}
MASK = "[REDACTED]"


def sanitize(body):
    if type(body) is not dict or set(body) - {"configurationKey", "unknownKey"}:
        raise ValueError("invalid configuration")
    rows = body.get("configurationKey", [])
    missing = body.get("unknownKey", [])
    if type(rows) is not list or type(missing) is not list or not 1 <= len(rows)+len(missing) <= 64:
        raise ValueError("invalid entries")
    out, unknown, seen = [], [], set()
    for row in rows:
        if type(row) is not dict or set(row) - {"key", "value", "readonly"}:
            raise ValueError("invalid entry")
        key, flag, value = row.get("key"), row.get("readonly"), row.get("value")
        if type(key) is not str or not 1 <= len(key) <= 128 or key in seen or type(flag) is not bool:
            raise ValueError("invalid fields")
        seen.add(key)
        if value is not None and (type(value) is not str or len(value) > 256):
            raise ValueError("invalid value")
        if key not in VISIBLE:
            continue
        if value is None or not (value.isascii() and value.isdecimal() and len(value) <= 9):
            value = MASK
        out.append(dict(key=key, readonly=flag, value=value))
    for key in missing:
        if type(key) is not str or not 1 <= len(key) <= 128 or key in seen:
            raise ValueError("invalid unknown key")
        seen.add(key)
        if key in VISIBLE:
            unknown.append(key)
    if not out and not unknown:
        raise ValueError("no permitted evidence")
    return dict(configurationKey=out, unknownKey=unknown)


class Experiment:
    def __init__(self):
        self.scratch = TemporaryDirectory()
        self.path = Path(self.scratch.name) / "blood.db"
        self.path.touch(mode=0o600)
        self.session = 0
        self.pending = {}
        self.last_request = self.last_event = self.clock = 0
        with self.connection() as db:
            db.executescript("""
              PRAGMA application_id=1329746000;
              PRAGMA user_version=2;
              CREATE TABLE identity(source TEXT PRIMARY KEY) STRICT;
              INSERT INTO identity VALUES(lower(hex(randomblob(16))));
              CREATE TABLE lab_config_v1(id INTEGER PRIMARY KEY, charger_id TEXT,
                received_at TEXT, coverage TEXT, body TEXT, expires INTEGER) STRICT;
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA secure_delete=ON")
            with db:
                yield db
        finally:
            db.close()

    def reconnect(self):
        self.session += 1
        self.pending.clear()

    def advance(self, tick):
        if type(tick) is not int or tick < self.clock:
            raise ValueError("invalid lab clock")
        self.clock = tick
        self.pending = {k: v for k, v in self.pending.items() if v[0] > tick}
        with self.connection() as db:
            return db.execute("DELETE FROM lab_config_v1 WHERE expires<=?", (tick,)).rowcount

    def request(self, sequence, keys=()):
        if (type(sequence) is not int or sequence <= self.last_request or len(self.pending) >= 8
                or type(keys) is not tuple or len(keys) > 3
                or any(type(k) is not str or k not in VISIBLE for k in keys)
                or len(set(keys)) != len(keys)):
            raise ValueError("invalid request")
        self.last_request = sequence
        token = ("SIM", self.session, str(sequence))
        self.pending[token] = (self.clock + 6, keys)
        return token

    def reply(self, token, event, at, body, *, error=False):
        from datetime import datetime
        if (type(token) is not tuple or len(token) != 3 or type(token[1]) is not int
                or type(token[0]) is not str or type(token[2]) is not str or token not in self.pending):
            raise ValueError("unmatched reply")
        _, keys = self.pending.pop(token)
        if error:
            raise ValueError("call error")
        if type(event) is not int or event <= self.last_event:
            raise ValueError("invalid event")
        # Only trusted receiver metadata, never a timestamp from the body.
        if type(at) is not datetime or at.utcoffset() is None:
            raise ValueError("invalid receipt")
        safe = sanitize(body)
        selected = {r["key"] for r in safe["configurationKey"]} | set(safe["unknownKey"])
        if keys and not selected <= set(keys):
            raise ValueError("unexpected response key")
        timestamp = at.isoformat(timespec="microseconds").replace("+00:00", "Z")
        with self.connection() as db:
            db.execute("INSERT INTO lab_config_v1 VALUES(?,?,?,?,?,?)",
                       (event, "SIM", timestamp, "partial" if keys else "full",
                        json.dumps(safe), self.clock + 60))
        self.last_event = event

    def close(self):
        self.pending.clear()
        self.scratch.cleanup()
