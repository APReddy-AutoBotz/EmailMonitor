"""Fixed-target TCP relay that publishes the API port (WP-1.5e, document 96 section 3.5).

Docker does not publish ports of a container attached only to an ``internal``
network, and on Docker Desktop a bridge with masquerading disabled still reaches
the internet. So the API stays on ``em-internal`` only, and this relay is the one
container with a published port (``127.0.0.1:8443``). It forwards bytes to the
fixed target ``api:8443`` and back: TLS is end-to-end between the browser and the
API, the relay never sees plaintext, holds no secret and reads no configuration.
Connections are capped and idle connections are closed.
"""

from __future__ import annotations

import asyncio
import signal

TARGET_HOST = "api"
TARGET_PORT = 8443
LISTEN_PORT = 8443
MAX_CONNECTIONS = 64
IDLE_SECONDS = 300.0
CHUNK = 65_536


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, idle: float) -> None:
    try:
        while True:
            data = await asyncio.wait_for(reader.read(CHUNK), timeout=idle)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (TimeoutError, ConnectionError, OSError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (ConnectionError, OSError, RuntimeError):
            pass


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except (ConnectionError, OSError):
        pass


class Relay:
    def __init__(
        self,
        target_host: str = TARGET_HOST,
        target_port: int = TARGET_PORT,
        *,
        max_connections: int = MAX_CONNECTIONS,
        idle_seconds: float = IDLE_SECONDS,
    ) -> None:
        if not 1 <= max_connections <= 1024 or not 1 <= idle_seconds <= 3600:
            raise ValueError("Bounded relay settings required")
        self.target = (target_host, target_port)
        self.slots = asyncio.Semaphore(max_connections)
        self.idle = idle_seconds
        self.refused = 0

    async def handle(
        self, client_reader: asyncio.StreamReader, client: asyncio.StreamWriter
    ) -> None:
        if self.slots.locked():
            self.refused += 1
            await _close(client)
            return
        async with self.slots:
            try:
                upstream_reader, upstream = await asyncio.wait_for(
                    asyncio.open_connection(*self.target), timeout=10
                )
            except (TimeoutError, OSError):
                await _close(client)
                return
            try:
                await asyncio.gather(
                    _pipe(client_reader, upstream, self.idle),
                    _pipe(upstream_reader, client, self.idle),
                )
            finally:
                await _close(upstream)
                await _close(client)


async def serve(relay: Relay, host: str, port: int, stop: asyncio.Event) -> None:
    server = await asyncio.start_server(relay.handle, host, port)
    async with server:
        await stop.wait()


def main() -> int:
    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        # Inside the container; Compose publishes it on 127.0.0.1 only.
        await serve(Relay(), "0.0.0.0", LISTEN_PORT, stop)  # noqa: S104

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
