"""Benchmark adapter around pinned, unmodified Python handlers and storage."""
import asyncio
import logging
import sys

import websockets

from ocpp_csms.evidence.store import EventStore
from ocpp_csms.session import ChargePointSession
from ocpp_csms.transactions.archive import TransactionArchive


async def main(root):
    store = EventStore(root)

    async def handle(ws):
        session = ChargePointSession(ws.path[1:], ws, TransactionArchive(root), store)
        async for raw in ws:
            await session.route_message(raw)

    async with websockets.serve(
        handle, "127.0.0.1", 0, subprotocols=["ocpp1.6"], compression=None
    ) as listener:
        print("port", listener.sockets[0].getsockname()[1], store.path, flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    asyncio.run(main(sys.argv[1]))
