"""Isolated upgrade, local admission and real Reports warehouse compatibility."""
import asyncio
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from ocpp_reports.warehouse.ingestion import ingest_page
from ledger_test import START, METER, STOP
from server_test import BOOT, server, exchange, connect, receive


def run(*args, ok=True):
    result = subprocess.run(args, capture_output=True, timeout=8)
    assert (result.returncode == 0) == ok, result.stderr
    return result.stdout


def install(root):
    original = Path(sys.argv[1])
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    target = root / "bin/ocpp-server"
    args = ["bash", "install.sh", original, target.parent]
    run(*args, digest)
    first = target.stat()
    run(*args, digest)
    assert first.st_ino == target.stat().st_ino
    target.write_bytes(b"interrupted")
    run(*args, "0"*64, ok=False)
    assert target.read_bytes() == b"interrupted"
    run(*args, digest)
    assert target.read_bytes() == original.read_bytes()
    return str(target)


async def send(path, line):
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(line + b"\n")
    await writer.drain()
    result = await reader.readline()
    writer.close()
    await writer.wait_closed()
    return result


async def test(root):
    exe = sys.argv[1] = install(root)
    sock = root / "control.sock"
    db = root / "ledger"
    dest = root / "reports"
    async with server("--db", str(db), "--socket", str(sock)) as (url, output):
        assert sock.stat().st_mode & 0o777 == 0o600
        async with connect(url + "/LAB") as ws:
            assert (await exchange(ws, BOOT))[0] == 3
            assert (await output.readline()).endswith(b"connected\n")
            assert (await output.readline()).endswith(b"boot\n")
            assert await send(sock, b"2 ClearCache {}") == b"refused target\n"
            assert await send(sock, b"1 Reset {}") == b"refused invalid\n"
            receipt = (await send(sock, b"1 ClearCache {}")).decode().split()
            assert receipt[0] == "sent"
            assert await receive(ws) == [2, receipt[1], "ClearCache", {}]
            await ws.send(json.dumps([3, receipt[1], {"status": "Accepted"}]))
            for frame in (START, METER, STOP):
                assert (await exchange(ws, frame))[0] == 3
            assert json.loads(run(exe,"--export",db,"0","3"))["data"]["transactions"][0]["energy_wh"] == 40
    run(exe,"--socket",sock,ok=False)
    assert sock.is_socket()
    # Model a P3 ledger that predates the persistent export identity.
    with sqlite3.connect(db) as conn:
        conn.executescript("DROP TABLE identity; PRAGMA user_version=1;")
    run(exe,"--export",db,"0","1",ok=False)
    async with server("--db", str(db)):
        pass
    for after in range(4):
        page = json.loads(run(exe,"--export",db,str(after),"1"))
        data = page["data"]
        if after == 0:
            identity = data["source_id"]
            assert "TEST" not in json.dumps(page)
        assert data["source_id"] == identity
        assert data["cursor"] == {"after":after,"next":min(3,after+1),"more":after<2}
        if after == 1:
            assert data["energy"][0]["energy_wh"] == 135
        for _ in range(2):
            assert ingest_page(dest,page) == min(3,after+1)
    async with server("--db", str(db)):
        assert json.loads(run(exe,"--export",db,"3","1"))["data"]["source_id"] == identity
    for after,limit in [("4","1"),("-1","2"),("0","101"),("0","0")]:
        run(exe,"--export",db,after,limit,ok=False)
    with sqlite3.connect(dest) as warehouse:
        assert warehouse.execute("SELECT count(*) FROM events").fetchone() == (3,)
    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA user_version=99")
    run(exe,"--db",db,ok=False)
    assert conn.execute("PRAGMA user_version").fetchone() == (99,)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("tests require assertions")
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(asyncio.wait_for(test(Path(tmp)), 40))
    print("PASS Reports ingestion, cursor replay, socket, install and forward repair")
