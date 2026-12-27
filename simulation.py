"""Linux loopback simulator. Spawn only local processes and synthetic stations."""
import argparse
import asyncio
import hashlib
import json
from contextlib import AsyncExitStack
import os
import platform
import signal
import sqlite3
import sys
import time
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path

import websockets

BOOT, HEART, STATUS, START, METER, STOP = map(
    json.loads, Path("frames.jsonl").read_text().splitlines()
)
def clock():
    # Include suspend time so a sleeping host cannot hide a traffic gap.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def metrics(pid):
    root = Path("/proc") / str(pid)
    fields = (root / "stat").read_text().rsplit(")", 1)[1].split()
    io = dict(line.split() for line in (root / "io").read_text().splitlines())
    return dict(cpu_ticks=int(fields[11]) + int(fields[12]),
                rss_bytes=int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
                write_bytes=int(io["write_bytes:"]), fds=len(list((root / "fd").iterdir())))


def cpu_seconds(start, end):
    return (end["cpu_ticks"] - start["cpu_ticks"]) / os.sysconf("SC_CLK_TCK")


@asynccontextmanager
async def service(binary, root, python=False, expect_kill=False):
    db = root / "lab.db"
    cmd = ([sys.executable, "reference_server.py", str(root)] if python
           else [binary, "--db", str(db)])
    before = clock()
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE)
    drain = None
    try:
        banner = (await asyncio.wait_for(proc.stdout.readline(), 20)).decode().split(maxsplit=2)
        ready = (clock() - before) * 1000
        check(banner and banner[0] == "port", "missing readiness banner")
        if python:
            db = Path(banner[2].strip())

        async def discard():
            while await proc.stdout.read(65536):
                pass

        drain = asyncio.create_task(discard())
        yield f"ws://127.0.0.1:{int(banner[1])}", db, proc.pid, ready
        if expect_kill:
            check(await asyncio.wait_for(proc.wait(), 5) == -signal.SIGKILL, "expected SIGKILL")
        else:
            check(proc.returncode is None, "server exited")
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        if drain:
            await drain


def connect(url, station):
    return websockets.connect(url + "/" + station, subprotocols=["ocpp1.6"],
                              compression=None, open_timeout=5, close_timeout=2)


async def call(ws, frame, uid, **changes):
    async with asyncio.timeout(5):
        await ws.send(json.dumps([2, str(uid), frame[2], {**frame[3], **changes}]))
        reply = json.loads(await ws.recv())
    check(reply[:2] == [3, str(uid)] and len(reply) == 3, "unexpected reply")
    body = reply[2]
    if frame is START:
        check(body["transactionId"] > 0 and body["idTagInfo"]["status"] == "Accepted",
              "start rejected")
    elif frame is BOOT:
        check(body["status"] == "Accepted", "boot rejected")
    elif frame is HEART:
        check("currentTime" in body, "missing clock")
    elif frame is METER or frame is STATUS:
        check(body == {}, "invalid acknowledgement")
    return body


def verify(db, stations, meters, python=False, retries=0):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        check(conn.execute("PRAGMA integrity_check").fetchone() == ("ok",), "integrity")
        rows = conn.execute("SELECT transaction_id,charger_id,state FROM transactions").fetchall()
        check(len(rows) == len(stations) and all(
            stations.get(cp) == tx and state == "stopped" for tx, cp, state in rows
        ), "transaction projection")
        sql = """SELECT charger_id,transaction_id,action,count(*) FROM events
                 WHERE action IN ('StartTransaction','MeterValues','StopTransaction')"""
        if python:
            sql += " AND direction='in'"
        counts = {(cp, tx, action): n for cp, tx, action, n in
                  conn.execute(sql + " GROUP BY charger_id,transaction_id,action")}
        expected = {(cp, tx, action): n for cp, tx in stations.items()
                    for action, n in [("StartTransaction", 1 + retries),
                                      ("StopTransaction", 1), ("MeterValues", meters)] if n}
        if not python:
            distinct = conn.execute("""SELECT count(*) FROM (
                SELECT DISTINCT charger_id, unique_id FROM events WHERE action='MeterValues'
            )""").fetchone()[0]
            check(distinct == meters * len(stations), "missing or duplicate meter IDs")
        check(counts == expected, f"evidence mismatch {counts}")


async def benchmark(binary, root, python):
    replies = []
    async with service(binary, root, python) as (url, db, pid, startup):
        async with connect(url, "LAB") as ws:
            boot = await call(ws, BOOT, "b")
            datetime.fromisoformat(boot.pop("currentTime"))
            start_reply = await call(ws, START, "s")
            tx = start_reply.pop("transactionId")
            replies.extend([boot, start_reply])
            for i in range(10):
                await call(ws, METER, f"warm{i}", transactionId=tx)
            idle = metrics(pid)
            await asyncio.sleep(1)
            start = metrics(pid)
            times = []
            before = clock()
            for i in range(1200):
                t = clock()
                ack = await call(ws, METER, i, transactionId=tx)
                times.append((clock() - t) * 1000)
                replies.append(ack)
            elapsed = clock() - before
            end = metrics(pid)
            replies.append(await call(ws, STOP, "end", transactionId=tx))
    verify(db, {"LAB": tx}, 1210, python)
    times.sort()
    return dict(engine="python" if python else "blood", startup_ms=startup,
                normalized_reply_sha256=hashlib.sha256(json.dumps(
                    replies, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                cpu_ticks=end["cpu_ticks"]-start["cpu_ticks"],
                warm_rss_bytes=start["rss_bytes"], idle_cpu_seconds=cpu_seconds(idle, start),
                idle_write_bytes=start["write_bytes"] - idle["write_bytes"],
                cpu_us_message=cpu_seconds(start, end)*1e6/len(times),
                write_bytes=end["write_bytes"] - start["write_bytes"],
                messages_s=len(times)/elapsed, p50_ms=times[599], p95_ms=times[1139],
                p99_ms=times[1187], messages=len(times))


async def faults(binary, root):
    # Abort the transport without consuming the ACK. Confirm commit independently
    # before killing the server, then retry with another CALL ID after restart.
    async with service(binary, root) as (url, db, _, _):
        async with connect(url, "LOSS") as ws:
            await call(ws, BOOT, "boot")
            await ws.send(json.dumps(START))
            async with asyncio.timeout(4):
                with closing(sqlite3.connect(db)) as conn:
                    while not conn.execute("SELECT count(*) FROM transactions").fetchone()[0]:
                        await asyncio.sleep(.01)
            ws.transport.abort()
            await asyncio.wait_for(ws.wait_closed(), 3)
    async with service(binary, root, expect_kill=True) as (url, db, pid, _):
        async with connect(url, "LOSS") as ws:
            await call(ws, BOOT, "boot")
            tx = (await call(ws, START, "retry"))["transactionId"]
            await call(ws, METER, "durable", transactionId=tx)
            # SIGKILL after the meter ACK, before a clean WebSocket close.
            os.kill(pid, signal.SIGKILL)
            await asyncio.wait_for(ws.wait_closed(), 5)
    async with service(binary, root) as (url, db, _, _):
        async with connect(url, "LOSS") as ws:
            await call(ws, BOOT, "recover")
            await call(ws, STOP, "stop", transactionId=tx)
    verify(db, {"LOSS": tx}, 1, retries=1)


def meter_digest_step(digest, uid, payload):
    digest.update(json.dumps([str(uid), payload], sort_keys=True,
                             separators=(",", ":")).encode() + b"\n")


def check_meter_streams(db, sent):
    # Stream the evidence in arrival order, independent of station interleaving.
    actual = {cp: hashlib.sha256() for cp in sent}
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        for cp, uid, payload in conn.execute(
                "SELECT charger_id,unique_id,payload_json FROM events "
                "WHERE action='MeterValues' ORDER BY id"):
            meter_digest_step(actual[cp], uid, json.loads(payload))
    expected = {cp: h.hexdigest() for cp, h in sent.items()}
    check({cp: h.hexdigest() for cp, h in actual.items()} == expected,
          "meter payload or ordering mismatch")
    return expected


async def soak(binary, root, seconds):
    stations = {}
    samples = 0
    async with service(binary, root) as (url, db, pid, _):
        async with AsyncExitStack() as stack:
            peers = {}
            for cp in ("SIM1", "SIM2", "SIM3", "SIM4"):
                ws = peers[cp] = await stack.enter_async_context(connect(url, cp))
                await call(ws, BOOT, "boot")
                await call(ws, STATUS, "ready")
                stations[cp] = (await call(ws, START, "start", timestamp=datetime.now(UTC).isoformat()))["transactionId"]
            sent = {cp: hashlib.sha256() for cp in peers}
            start = clock()
            first = metrics(pid)
            peak = first["rss_bytes"]
            report_at = start + 60
            last = start
            while clock() - start < seconds:
                check(clock() - last < 15, "traffic interruption")
                last = clock()
                stamp = datetime.now(UTC).isoformat()
                sample = [{"timestamp": stamp, "sampledValue": [
                    {"value": str(100 + samples), "unit": "Wh"}]}]
                await asyncio.gather(*(call(ws, METER, samples, transactionId=stations[cp],
                                            meterValue=sample) for cp, ws in peers.items()))
                for cp in peers:
                    meter_digest_step(sent[cp], samples, dict(METER[3],
                                      transactionId=stations[cp], meterValue=sample))
                samples += 1
                current = metrics(pid)
                peak = max(peak, current["rss_bytes"])
                if clock() >= report_at:
                    print(json.dumps(dict(elapsed_s=clock()-start, samples=samples,
                                          **current)), flush=True)
                    report_at = clock() + 60
                await asyncio.sleep(min(5, max(0, start+seconds-clock())))
            elapsed = clock() - start
            check(clock() - last < 15, "final traffic interruption")
            for cp, ws in peers.items():
                await call(ws, STOP, "stop", transactionId=stations[cp], meterStop=100+samples,
                           timestamp=datetime.now(UTC).isoformat())
    verify(db, stations, samples)
    return dict(meter_sha256=check_meter_streams(db, sent),
                continuous_seconds=elapsed, endurance_168h=seconds >= 604800 and elapsed >= 604800,
                chargers=len(peers), samples_per_station=samples, peak_sampled_rss=peak,
                first=first, last=current)


def publish(output, root, result, status):
    result.update(status=status, finished_utc=datetime.now(UTC).isoformat())
    receipt = root / "receipt.json"
    with receipt.open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    # Atomic, no overwrite. The run directory is a sibling on the same filesystem.
    os.link(receipt, output)
    for directory in (root, root.parent):
        fd = os.open(directory, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


async def main(args):
    os.umask(0o077)
    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel, "SIGTERM")
    binary = args.binary.resolve()
    result = dict(arch=platform.machine(), source=os.getenv("SOURCE_HEAD"),
                  frames_sha256=hashlib.sha256(Path("frames.jsonl").read_bytes()).hexdigest(), reference=os.getenv("REFERENCE"),
                  ticks_s=os.sysconf("SC_CLK_TCK"), trials=[])
    root = args.output.absolute().with_name(args.output.name + ".run")
    root.mkdir(mode=0o700)
    result.update(started_utc=datetime.now(UTC).isoformat(), requested_seconds=args.seconds,
                  run_dir=root.name, phase="setup")
    try:
        result.update(sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                      binary_bytes=binary.stat().st_size)
        if args.seconds >= 604800 and os.getenv("GITHUB_ACTIONS") == "true":
            raise RuntimeError("weekly endurance requires a dedicated isolated host")
        if args.compare:
            for i, python in enumerate([False, True, True, False]):
                result["phase"] = f"benchmark-{i}"
                folder = root / str(i)
                folder.mkdir()
                result["trials"].append(await benchmark(binary, folder, python))
            check(len({t["normalized_reply_sha256"] for t in result["trials"]}) == 1,
                  "normalized benchmark reply mismatch")
        result["phase"] = "faults"
        await faults(binary, root)
        result["phase"] = "soak"
        result["recovered_acknowledged_meter"] = True
        folder = root / "soak"
        folder.mkdir()
        result["soak"] = await soak(binary, folder, args.seconds)
    except BaseException as exc:
        result.update(error_type=type(exc).__name__, error=str(exc)[:512])
        publish(args.output, root, result, "failed")
        raise
    publish(args.output, root, result, "passed")
    print("PASS simulation", json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds < 1 or os.path.lexists(args.output):
        parser.error("positive duration and unused output path required")
    asyncio.run(main(args))
