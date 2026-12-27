"""Disposable client/observer contract. No modifications to the classic loader."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

import websockets
from ocpp_csms.evidence.store import EventStore
from ocpp_csms.server import CSMSServer
from ocpp_csms.transactions.archive import TransactionArchive
from ocpp_csms.rfid.authorization import load_rfid_authorization
from server_test import BOOT, connect, exchange
from ledger_test import START, METER, STOP, change


def absent(directory):
    # Only a missing leaf under a readable existing directory can opt in.
    parent = directory.stat()
    try:
        (directory / "rfid.csv").lstat()
    except FileNotFoundError:
        policy = load_rfid_authorization(directory)
        if directory.is_dir() and policy.valid and policy.allow_all:
            return parent.st_dev, parent.st_ino
    raise ValueError("observer policy mismatch")


async def exercise(root, mode):
    policy = root / "rfid.csv"
    server = CSMSServer("127.0.0.1", 0, TransactionArchive(root), EventStore(root))
    identity = absent(root)
    if mode != "baseline":
        from ocpp_csms import transaction_shadow as arm

        # Model the proposed producer mode using #447's session hook, queue,
        # transaction selection, framing and FIFO delivery. No production switch.
        class Fixture(arm.Trial):
            def check(self):
                try:
                    if self.failed.is_set() or absent(self.directory) != identity:
                        raise ValueError
                except (ValueError, OSError):
                    self.failed.set()
                    raise

        observer = root / "observer"
        observer.mkdir()
        trial = Fixture("LAB", root, observer)
        trial.digest = "ABSENT-V1"
        trial.armed.set()
        object.__setattr__(server, "_trial", trial)

    async with websockets.serve(server.accept, "127.0.0.1", 0,
                                subprotocols=["ocpp1.6"]) as listener:
        url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        async with connect(url+"/LAB") as ws:
            assert (await exchange(ws, BOOT))[0] == 3
            accepted = (await exchange(ws, START))[2]
            tx = accepted["transactionId"]
            assert tx > 0 and accepted["idTagInfo"]["status"] == "Accepted"
            for frame in (METER, STOP):
                assert (await exchange(ws, change(frame,transactionId=tx)))[0] == 3
            assert (await exchange(ws, [2,"after","Heartbeat",{}]))[0] == 3
            if mode == "baseline":
                print("PASS classic absent direct start, meter, stop and heartbeat")
                return
            for i in range(3):
                trial.check()
                assert trial.observe(*trial.pending.get_nowait()) == (i==2)
            assert trial.types == dict(Authorize=0, StartTransaction=1, MeterValues=1,
                                       StopTransaction=1)
            if mode == "drift":
                for kind in ("file", "empty", "symlink"):
                    probe = Fixture("LAB", root, observer)
                    if kind == "file":
                        policy.write_text("TEST,Example,false\n")
                    elif kind == "empty":
                        policy.touch()
                    else:
                        policy.symlink_to(root / "missing")
                    try:
                        probe.check()
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("drift accepted")
                    policy.unlink()
                    assert probe.failed.is_set()
                    try:
                        probe.check()
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("drift reset")
                assert (await exchange(ws, [2,"still","Heartbeat",{}]))[0] == 3
                print("PASS appearance and dangling symlink abort comparison")
                return
            if mode == "wrong":
                trial.digest = "0"*64
            try:
                await asyncio.to_thread(trial.deliver)
            except BrokenPipeError:
                if mode != "wrong":
                    raise
                return
            print("PASS direct transaction delivered", trial.types)


if __name__ == "__main__":
    if not __debug__ or os.getenv("OCPP_TRANSACTION_SHADOW_STATION"):
        raise RuntimeError
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(asyncio.wait_for(exercise(Path(root), sys.argv[1]), 25))
