"""Real classic handlers, isolated peer traffic, and a one-way native shadow."""
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import tempfile
from pathlib import Path

import websockets
from ocpp_csms.evidence.store import EventStore
from ocpp_csms.session import ChargePointSession
from ocpp_csms.transactions.archive import TransactionArchive

from server_test import BOOT, HEART, STATUS, connect, exchange
from ledger_test import START, METER, STOP, change, snapshot
from shadow.tap import Feed, Mirror


def run(records, code=0, *flags):
    data = b"".join(json.dumps(x).encode() + b"\n" for x in records)
    result = subprocess.run([sys.argv[1], *flags], input=data, capture_output=True, timeout=15)
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)
    assert b"SECRET" not in result.stdout + result.stderr
    if code == 2:
        assert not result.stdout
        return
    return json.loads(result.stdout)


def offline(root):
    ok = {"idTagInfo": {"status": "Accepted"}}
    start = change(START, idTag="SECRET")
    records = [
        [1, "A", start, [3, "04", {**ok, "transactionId": 99}]],
        [2, "A", change(METER, transactionId=99), [3, "05", {}]],
        [3, "A", change(STOP, transactionId=99), [3, "06", {}]],
    ]
    summary = run(records)
    assert summary["meter_checks"] == summary["start_meter_checks"] == 1
    for low, high in ((0, 0), (123456789, 123456790), (999, 1)):
        first = [1, "A", change(start, meterStart=low), records[0][3]]
        last = [2, "A", change(STOP, transactionId=99, meterStop=high), records[2][3]]
        receipt = run([first, last])
        assert receipt["start_meter_checks"] == receipt["meter_checks"] == 1
        assert receipt["matched"] == 2
    assert run(records[:1] + [[2, "B", records[1][2], [3, "05", {}]]], 1)["unmapped"] == 1
    assert run([[1, "A", HEART, [3, "02", {"currentTime": "2026-02-01T00:00:00Z",
                                             "extra": 1}]]], 1)["different"] == 1
    policy = root / "policy"
    policy.write_text("SECRET,test,false\n")
    assert run(records[:1], 1, "--rfid", str(policy))["different"] == 1
    run(records[1:], 2)
    run(records, 2, "--pipe")
    run([[1, "A", [2, "x", "Reset", {"type": "Soft"}], [3, "x", {}]]], 1)
    run([[1, "A", start, [3, "wrong", ok]]], 2)
    run([[1, "A", "X"*4100, {}]], 2)
    many = [[i, "A", HEART, [3, "02", {"currentTime":"2026-01-01T00:00:00Z"}]]
            for i in range(1, 4097)]
    print("Shadow heartbeats", run(many))
    window = records[:1]
    for i in range(2, 4096):
        window.append([i, "A", [2, str(i), "MeterValues", records[1][2][3]],
                       [3, str(i), {}]])
    window.append([4096, *records[-1][1:]])
    result = run(window)
    assert result["matched"] == 4096 and result["meter_checks"] == 1
    assert 0 < result["peak_kib"] < 32768 and result["cpu_us"] > 0
    print("Shadow meters", result)
    read, write = os.pipe()
    os.set_blocking(write, False)
    feed = Feed(write)
    cost = 0
    for _, station, request, reply in window:
        raw, response = json.dumps(request), json.dumps(reply)
        before = time.thread_time_ns()
        feed.copy(station, raw, response)
        cost += time.thread_time_ns() - before
        assert not feed.dropped and os.read(read, 4096)
    assert feed.finish()
    os.close(read)
    print("Publisher mean CPU us/pair", round(cost / 4096000, 2))
    run(many + [[4097, *many[0][1:]]], 2)


async def online(root, mode):
    read, write = os.pipe()
    os.set_blocking(write, False)
    feed = Feed(write)
    if mode == "live":
        child = await asyncio.create_subprocess_exec(
            sys.argv[1], "--pipe", stdin=read, stdout=asyncio.subprocess.PIPE)
        os.close(read)
    elif mode == "closed":
        os.close(read)
    else:
        while True:
            try:
                os.write(write, b"x"*4096)
            except BlockingIOError:
                break
    store = EventStore(root)

    async def handle(ws):
        mirror = Mirror(ws, "LAB", feed)
        session = ChargePointSession("LAB", mirror, TransactionArchive(root), store)
        async for raw in ws:
            await mirror.route(session, raw)

    async with websockets.serve(handle, "127.0.0.1", 0, subprotocols=["ocpp1.6"]) as listener:
        url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}/LAB"
        async with connect(url) as ws:
            for msg in (BOOT, HEART, STATUS, [2, "auth", "Authorize", {"idTag":"TEST"}],
                        START, METER, STOP):
                assert (await exchange(ws, msg))[0] == 3
    rows, events = snapshot(store.path, python=True)
    assert len(rows) == 1 and rows[0][6] == "stopped" and rows[0][7] == 140
    assert len(events) >= 3
    if mode == "live":
        assert feed.finish() and feed.sent == 7
        out, _ = await child.communicate()
        assert child.returncode == 0 and json.loads(out)["matched"] == 7, out
    else:
        assert feed.dropped == 7 and not feed.finish()
        if mode == "full":
            os.close(read)


async def main():
    logging.disable(logging.INFO)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        offline(root)
        for mode in ("live", "full", "closed"):
            path = root / mode
            path.mkdir()
            await asyncio.wait_for(online(path, mode), 15)
    print("PASS classic side-by-side, shadow comparison, full and disconnected pipes")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    asyncio.run(main())
