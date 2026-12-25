"""Optional single-writer adapter for an already open, trusted pipe.

Wrap only the OCPP connection. The host calls route() for inbound frames.
Never retry, wait for a reader, or expose the mirrored content in logs.
"""
import contextvars
import json
import os
import stat

_current = contextvars.ContextVar("shadow_call", default=None)


class Feed:
    def __init__(self, fd):
        if not stat.S_ISFIFO(os.fstat(fd).st_mode) or os.get_blocking(fd):
            raise ValueError("dedicated nonblocking pipe required")
        self.fd = fd
        self.limit = min(4096, os.fpathconf(fd, "PC_PIPE_BUF"))
        self.sent = self.dropped = self.skipped = 0

    @classmethod
    def open_live(cls):
        fd = os.open("/run/ocpp-blood-shadow/in", os.O_WRONLY | os.O_NONBLOCK |
                     os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            return cls(fd)
        except Exception:
            os.close(fd)
            raise

    def finish(self):
        try:
            if self.dropped or not self.sent:
                return False
            end = f"END {self.sent}\n".encode()
            return os.write(self.fd, end) == len(end)
        except OSError:
            return False
        finally:
            os.close(self.fd)
            self.fd = -1

    def copy(self, station, raw, reply):
        if self.dropped:
            self.dropped += 1
            return
        try:
            if max(len(raw), len(reply), len(station)) > self.limit:
                raise ValueError
            request = json.loads(raw)
            if request[0] != 2:
                self.skipped += 1
                return
            response = json.loads(reply)
            if response[0] not in (3, 4) or response[1] != request[1]:
                raise ValueError
            line = json.dumps([self.sent + 1, station, request, response],
                              separators=(",", ":"), allow_nan=False).encode() + b"\n"
            if len(line) > self.limit or os.write(self.fd, line) != len(line):
                raise ValueError
            self.sent += 1
        except Exception:
            # A missing transaction boundary invalidates the rest of this window.
            self.dropped += 1


class Mirror:
    def __init__(self, connection, station, feed):
        self.connection, self.station, self.feed = connection, station, feed

    def __getattr__(self, key):
        return getattr(self.connection, key)

    async def route(self, session, raw):
        token = _current.set((self, raw))
        try:
            await session.route_message(raw)
        finally:
            _current.reset(token)

    async def send(self, reply):
        await self.connection.send(reply)
        current = _current.get()
        if current and current[0] is self:
            self.feed.copy(self.station, current[1], reply)

