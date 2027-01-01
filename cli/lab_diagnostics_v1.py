"""Blood lab only. Typed, immutable local diagnostic images, no filesystem adapter."""
from contextlib import closing
import hashlib
import sqlite3

import lab_projection_v1 as p

VERSION = 1
MAX_BYTES = 65536
TTL = 60


def _image(seq, captured, rows):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE generation(
                producer TEXT NOT NULL, source TEXT NOT NULL, charger TEXT NOT NULL,
                session TEXT NOT NULL, seq INTEGER NOT NULL, captured INTEGER NOT NULL,
                expires INTEGER NOT NULL, coverage TEXT NOT NULL, total INTEGER NOT NULL
            ) STRICT;
            CREATE TABLE requests(
                created INTEGER PRIMARY KEY,
                result TEXT NOT NULL CHECK(result IN
                    ('requested','acknowledged','response_unconfirmed'))
            ) STRICT;
        """)
        with db:
            db.execute("INSERT INTO generation VALUES('local',?,?,?,?,?,?,'complete',?)",
                       (*p.SCOPE, seq, captured, captured + TTL, len(rows)))
            db.executemany("INSERT INTO requests VALUES(?,?)",
                           ((r[0], r[1]) for r in rows))
        raw = db.serialize()
        p.require(len(raw) <= MAX_BYTES)
        return raw


class LocalDiagnostics:
    """One trusted harness generation. No key material, paths or external input."""
    def __init__(self, clock):
        self.clock = clock
        self.last = self.seq = 0
        self.captured = self.digest = self.raw = None

    def tick(self):
        now = self.clock()
        p.require(type(now) is int and self.last <= now <= 253402300799)
        self.last = now
        if self.captured is not None and now >= self.captured + TTL:
            self.raw = self.digest = None
        return now

    def publish(self, producer, scope, seq, captured, rows):
        p.require(producer is p.LOCAL and scope == p.SCOPE)
        now = self.tick()
        p.require(type(seq) is int and self.seq <= seq < 2**63)
        p.require(type(captured) is int and captured >= 0)
        p.require(self.captured is None or captured >= self.captured)
        # Reuse the lab allowlist before discarding the explicitly empty fields.
        p.ProjectionV1(lambda: now).publish(p.LOCAL, scope, seq, captured, rows)
        raw = _image(seq, captured, rows)
        if seq == self.seq:
            p.require(raw == self.raw)
            return "duplicate"
        if self.raw is not None:
            current = {r[0]: r[1] for r in rows}
            for created, state, *_ in self.read(p.READER, p.LOCAL):
                p.require(created in current)
                p.require(state == "requested" or current[created] == state)
        p.require(self.last < captured + TTL)
        self.seq, self.captured = seq, captured
        self.digest, self.raw = hashlib.sha256(raw).digest(), raw
        return "applied"

    def read(self, reader, actor):
        p.require(reader is p.READER and actor is p.LOCAL)
        now = self.tick()
        raw = self.raw
        p.require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES)
        p.require(hashlib.sha256(raw).digest() == self.digest)
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(raw)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            p.require(db.execute("PRAGMA user_version").fetchone() == (VERSION,))
            meta = db.execute("SELECT * FROM generation LIMIT 2").fetchall()
            records = db.execute(
                "SELECT created,result FROM requests ORDER BY created DESC LIMIT 101"
            ).fetchall()
            p.require(meta == [("local", *p.SCOPE, self.seq, self.captured,
                               self.captured + TTL, "complete", len(records))])
        rows = tuple((t, state, None, (), ()) for t, state in records)
        p.ProjectionV1(lambda: now).publish(p.LOCAL, p.SCOPE, self.seq, self.captured, rows)
        return rows
