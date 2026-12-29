"""Synthetic reservation snapshots only. Deliberately absent from public CLI."""
import hmac
import json
import os
import secrets
import sqlite3
import stat
from contextlib import closing
import lab_projection_v1 as p

DOMAIN = ("reservation-lab/v1", p.SCOPE, 60)


def sign(key, role, *fields):
    raw = json.dumps((DOMAIN, role, fields), separators=(",", ":"), allow_nan=False)
    p.require(len(raw) <= 32768)
    return hmac.digest(key, raw.encode(), "sha256")


class LabStore:
    """Single lab reader session. Separate test principals share verifier keys."""
    def __init__(self, root, writer, reader, clock, *, create=False):
        p.require(len(writer) == len(reader) == 32 and writer != reader)
        self.writer, self.reader, self.clock = writer, reader, clock
        self.pending = None
        self.file = root / "reservation-lab-v1.sqlite"
        d = root.lstat()
        p.require(stat.S_ISDIR(d.st_mode) and d.st_uid == os.geteuid() and not d.st_mode & 0o077)
        if create:
            self.file.touch(mode=0o600, exist_ok=False)
            with closing(self.connect()) as db, db:
                db.execute("CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1), "
                           "last INTEGER, seq INTEGER, captured INTEGER, body TEXT, mac BLOB) STRICT")
                db.execute("INSERT INTO state VALUES(1,?,0,NULL,NULL,NULL)", (clock(),))
                db.execute("CREATE TABLE guard(id INTEGER PRIMARY KEY CHECK(id=1), tag BLOB NOT NULL) STRICT")
                self.seal(db)
                db.execute("PRAGMA user_version=1")
        self.sweep()

    def connect(self):
        s = self.file.lstat()
        p.require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == os.geteuid()
                  and not s.st_mode & 0o077)
        db = sqlite3.connect(self.file.as_uri() + "?mode=rw", uri=True)
        db.execute("PRAGMA secure_delete=ON")
        return db

    def state_tag(self, db):
        row = db.execute("SELECT last,seq,captured,body,hex(mac) FROM state WHERE id=1").fetchone()
        p.require(row is not None)
        return sign(self.writer, "reservation-state-v1", *row)

    def seal(self, db):
        db.execute("INSERT OR REPLACE INTO guard VALUES(1,?)", (self.state_tag(db),))

    def verify(self, db):
        row = db.execute("SELECT tag FROM guard WHERE id=1").fetchone()
        p.require(row is not None and hmac.compare_digest(row[0], self.state_tag(db)))

    def sweep(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            p.require(db.execute("PRAGMA user_version").fetchone() == (1,))
            self.verify(db)
            now = self.clock()
            last, at = db.execute("SELECT last,captured FROM state").fetchone()
            p.require(type(now) is int and last <= now <= 253402300799)
            if at is not None and now >= at + 60:
                db.execute("UPDATE state SET captured=NULL,body=NULL,mac=NULL")
            db.execute("UPDATE state SET last=?", (now,))
            self.seal(db)
        return now

    def restore(self, db, now):
        self.verify(db)
        seq, at, body, mac = db.execute(
            "SELECT seq,captured,body,mac FROM state WHERE last=?", (now,)).fetchone() or (None,)*4
        p.require(seq is not None)
        view = p.ProjectionV1(lambda: now)
        rows = ()
        if body is not None:
            rows = tuple(map(tuple, json.loads(body)))
            p.require(hmac.compare_digest(mac, sign(self.writer, "publish", seq, at, rows)))
            view.publish(p.CONTROLLER, p.SCOPE, seq, at, rows)
        return view, seq, at, rows

    def publish(self, seq, at, rows, proof):
        p.require(hmac.compare_digest(proof, sign(self.writer, "publish", seq, at, rows)))
        now = self.sweep()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _, high, previous, old = self.restore(db, now)
            p.ProjectionV1(lambda: now).publish(p.CONTROLLER, p.SCOPE, seq, at, rows)
            if seq == high:
                p.require((at, rows) == (previous, old))
                return "duplicate"
            p.require(high < seq < 2**63 and (previous is None or at >= previous))
            current = {r[0]: r for r in rows}
            for row in old:
                new = current.get(row[0])
                p.require(new and new[:4] == row[:4] and row[4] in (None, new[4]))
            db.execute("UPDATE state SET seq=?,captured=?,body=?,mac=?",
                       (seq, at, json.dumps(rows), proof))
            self.seal(db)
        return "applied"

    def challenge(self):
        self.pending = (secrets.token_hex(16), self.sweep())
        return self.pending[0]

    def read(self, argv, proof):
        pending, self.pending = self.pending, None
        now = self.sweep()
        p.require(pending and now < pending[1] + 5 and argv[:1] == ["reserve"])
        p.require(hmac.compare_digest(proof, sign(self.reader, "read", pending[0], argv)))
        with closing(self.connect()) as db:
            db.execute('BEGIN')
            view, _, _, _ = self.restore(db, now)
        return p.query(view, p.READER, argv)
