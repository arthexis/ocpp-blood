"""No input paths, persistent credentials or external services."""
from contextlib import closing
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from lab_reservation_store import LabStore, sign


def check(rows, classic, reject):
    writer, reader = secrets.token_bytes(32), secrets.token_bytes(32)
    now = start = 1800000000
    with TemporaryDirectory() as folder:
        def reopen(create=False):
            return LabStore(Path(folder), writer, reader, lambda: now, create=create)

        store = reopen(True)

        def publish(seq, at, data, key=writer):
            return store.publish(seq, at, data, sign(key, "publish", seq, at, data))

        def read(cmd, key=reader):
            argv = cmd.split()
            proof = sign(key, "read", store.challenge(), argv)
            return store.read(argv, proof)

        cmd = "reserve --all -j"
        reject(read, cmd)
        reject(publish, 1, now, rows, reader)
        assert publish(1, now, rows) == "applied"
        store = reopen()
        def tamper(sql):
            with closing(store.connect()) as db:
                db.execute(sql)
                reject(store.restore, db, now)
                db.rollback()
        for sql in ("UPDATE state SET body='[]'", "UPDATE state SET captured=0",
                    "UPDATE state SET last=0", "DELETE FROM guard"):
            tamper(sql)
        for args in (cmd, "reserve -j", "reserve 1 -j", "reserve --cp SIM -j"):
            assert read(args) == classic(args)
        reject(read, cmd, writer)
        argv = cmd.split()
        proof = sign(reader, "read", store.challenge(), argv)
        reject(store.read, ["reserve", "-j"], proof)
        reject(store.read, argv, proof)
        proof = sign(reader, "read", store.challenge(), argv)
        now += 5
        reject(store.read, argv, proof)
        assert publish(1, start, rows) == "duplicate"
        reject(publish, 1, start, ())
        reject(publish, 2, now, rows[:1])
        resolved = (rows[0], (*rows[1][:4], "Accepted"))
        assert publish(2, now, resolved) == "applied"
        reject(publish, 3, now, rows)
        reject(publish, 1, now, rows)
        store = reopen()
        assert read(cmd)[0]["response"] == "Accepted"
        now -= 1
        reject(reopen)
        now = start + 64
        assert publish(2, start + 5, resolved) == "duplicate"
        now += 1
        store = reopen()
        reject(read, cmd)
        reject(publish, 2, now, resolved)
        tamper("UPDATE state SET seq=0")
        with closing(store.connect()) as db, db:
            assert db.execute("SELECT seq,captured,body,mac FROM state").fetchone() == (2,None,None,None)
            db.execute("PRAGMA user_version=2")
        reject(reopen)
    assert not Path(folder).exists()
    print("Lab reservation v1 authentication, reopen, reconciliation and expiry passed")
