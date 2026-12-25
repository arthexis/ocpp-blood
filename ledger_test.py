"""P3 fault and differential tests. Every database lives in a fresh lab directory."""

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from ocpp_csms.evidence.store import EventStore
from ocpp_csms.session import ChargePointSession
from ocpp_csms.transactions.archive import TransactionArchive
from websockets.exceptions import ConnectionClosed

from differential import Wire
from server_test import connect, exchange, server

START, METER, STOP = [
    json.loads(s) for s in Path("frames.jsonl").read_text().splitlines()[3:]
]
RETRY = [2, "different-id", START[2], dict(reversed(list(START[3].items())))]


def change(frame, **fields):
    return [*frame[:3], {**frame[3], **fields}]


def snapshot(path, *, python=False):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        transactions = db.execute(
            """SELECT transaction_id,charger_id,connector_id,id_tag,meter_start,
                      started_at,state,meter_stop,stopped_at
               FROM transactions ORDER BY transaction_id"""
        ).fetchall()
        events = db.execute(
            "SELECT charger_id,action,transaction_id FROM events "
            + ("WHERE direction='in' " if python else "")
            + "ORDER BY id"
        ).fetchall()
        return transactions, events


async def parity(root):
    path = root / "native.db"
    isolated = root / "python"
    unassigned = change(METER)
    del unassigned[3]["transactionId"]
    history = []
    for batch in (
        [
            ("A", change(STOP, transactionId=55)),
            ("A", change(METER, transactionId=1)),
            ("A", change(STOP, transactionId=1)),
            ("A", START),
            ("A", RETRY),
            ("B", START),
            ("B", STOP),
            ("A", unassigned),
            ("A", METER),
        ],
        [
            ("A", RETRY),
            ("A", STOP),
            ("A", change(STOP, meterStop=888)),
            ("A", METER),
            ("A", RETRY),
            ("A", change(START, reservationId=0)),
            ("A", change(START, idTag="ré'essai")),
            ("B", change(STOP, transactionId=2)),
        ],
    ):
        store = EventStore(isolated)
        sessions = {}
        async with (
            server("--db", str(path)) as (url, _),
            connect(url + "/A") as a,
            connect(url + "/B") as b,
        ):
            for cp, frame in batch:
                if cp not in sessions:
                    wire = Wire()
                    wire.responses = []
                    sessions[cp] = ChargePointSession(
                        cp, wire, TransactionArchive(isolated), store
                    )
                ref = sessions[cp]
                raw = json.dumps(frame)
                await ref.route_message(raw)
                expected = json.loads(ref.connection.responses[-1])
                actual = await exchange(a if cp == "A" else b, frame)
                assert actual == expected and actual[0] == 3, (
                    frame,
                    expected,
                    actual,
                )
                history.append(raw)
                # A second reader must see the same committed projection at ACK.
                assert snapshot(path) == snapshot(store.path, python=True), (
                    frame,
                    snapshot(path),
                    snapshot(store.path, python=True),
                )
        with closing(sqlite3.connect(path)) as db:
            assert [
                r[0] for r in db.execute("SELECT wire FROM events ORDER BY id")
            ] == history
    assert snapshot(path)[0][0][-2] == 140
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT COUNT(DISTINCT session_id) FROM events"
        ).fetchone() == (4,)


async def crash(path, frame, after):
    flag = "DIE_AFTER_COMMIT" if after else "DIE_BEFORE_COMMIT"
    p = await asyncio.create_subprocess_exec(
        sys.argv[2],
        "--db",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        env={**os.environ, flag: "1"},
    )
    try:
        port = int((await p.stdout.readline()).split()[1])
        async with connect(f"ws://127.0.0.1:{port}/A") as ws:
            await ws.send(json.dumps(frame))
            try:
                await ws.recv()
                raise AssertionError("unexpected acknowledgement at crash boundary")
            except ConnectionClosed:
                pass
        assert await p.wait() == (82 if after else 81)
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()


async def recovery(path):
    for frame in [START, METER, STOP]:
        before = snapshot(path) if path.exists() else ([], [])
        await crash(path, frame, False)
        assert snapshot(path) == before
        await crash(path, frame, True)
        rows, events = snapshot(path)
        assert len(events) == len(before[1]) + 1 and events[-1] == ("A", frame[2], 1)
        assert len(rows) == 1 and rows[0][6] == ("stopped" if frame == STOP else "open")
        async with server("--db", str(path)) as (url, _), connect(url + "/A") as ws:
            reply = await exchange(ws, frame)
            assert reply[0] == 3
            if frame == START:
                assert reply[2]["transactionId"] == 1
        assert len(snapshot(path)[1]) == len(before[1]) + 2


async def competing_writers(path):
    # Separate processes use independent SQLite connections to the same lab DB.
    async with (
        server("--db", str(path)) as (left, _),
        server("--db", str(path)) as (right, _),
        connect(left + "/A") as a,
        connect(right + "/A") as b,
    ):
        replies = await asyncio.gather(exchange(a, START), exchange(b, RETRY))
        assert [r[2]["transactionId"] for r in replies] == [1, 1]
        replies = await asyncio.gather(
            exchange(a, change(START, connectorId=2)),
            exchange(b, change(START, connectorId=3)),
        )
        assert sorted(r[2]["transactionId"] for r in replies) == [2, 3]
        rows, events = snapshot(path)
        assert len(rows) == 3 and len(events) == 4


async def failure_paths(root):
    async with server() as (url, _), connect(url + "/A") as ws:
        assert (await exchange(ws, START))[:3] == [4, START[1], "InternalError"]
    path = root / "failure.db"
    async with server("--db", str(path)) as (url, _), connect(url + "/A") as ws:
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            assert (await exchange(ws, START))[2] == "InternalError"
            writer.rollback()
            assert snapshot(path) == ([], [])
            assert (await exchange(ws, START))[2]["transactionId"] == 1
            before = snapshot(path)
            writer.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON events
                              BEGIN SELECT RAISE(ABORT,'lab'); END""")
            for frame in (STOP, change(START, meterStart=777), METER):
                assert (await exchange(ws, frame))[2] == "InternalError"
                assert snapshot(path) == before
            writer.execute("DROP TRIGGER reject_event")
            writer.execute(
                "UPDATE sqlite_sequence SET seq=2147483647 WHERE name='transactions'"
            )
            writer.commit()
            assert (await exchange(ws, change(START, meterStart=777)))[
                2
            ] == "InternalError"
            assert snapshot(path) == before
            assert (await exchange(ws, RETRY))[2]["transactionId"] == 1
    foreign = root / "foreign.db"
    with closing(sqlite3.connect(foreign)) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER)")
    for target in (foreign, root / "link.db"):
        if target != foreign:
            target.symlink_to(path)
        old = target.read_bytes()
        p = await asyncio.create_subprocess_exec(
            sys.argv[1],
            "--db",
            str(target),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, _ = await asyncio.wait_for(p.communicate(), 3)
            assert p.returncode == 1 and not out and target.read_bytes() == old
        finally:
            if p.returncode is None:
                p.kill()
                await p.wait()


async def main():
    if not __debug__:
        raise RuntimeError("tests require assertions")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        async with asyncio.timeout(50):
            await parity(root)
            await recovery(root / "recovery.db")
            await competing_writers(root / "concurrent.db")
            await failure_paths(root)
    print(
        "PASS SQLite CSMS parity, six crash boundaries, retries, orphan evidence and write failures"
    )


if __name__ == "__main__":
    asyncio.run(main())
