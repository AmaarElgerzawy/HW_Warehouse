"""Live updates across every app server, carried by PostgreSQL LISTEN/NOTIFY."""
import asyncio
import json
import logging
import threading

import psycopg
from psycopg import sql

from .db import database_url, schema_name

log = logging.getLogger("hw.events")


def channel() -> str:
    return f"{schema_name()}_events"


def publish(conn: psycopg.Connection, entity: str) -> None:
    """Queued inside the transaction: PostgreSQL delivers it only if the transaction commits."""
    conn.execute("SELECT pg_notify(%s, %s)", (channel(), json.dumps({"entity": entity})))


class Hub:
    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._listen, name="pg-listen", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def add(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._clients.add(queue)
        return queue

    def remove(self, queue: asyncio.Queue) -> None:
        self._clients.discard(queue)

    def _fan_out(self, payload: str) -> None:
        for queue in self._clients:
            # A full queue already holds a pending refresh, which is all a slow client needs.
            if not queue.full():
                queue.put_nowait(payload)

    def _listen(self) -> None:
        while not self._stop.is_set():
            try:
                with psycopg.connect(database_url(), autocommit=True) as conn:
                    conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel())))
                    # Anything sent while disconnected was missed, so make every client reload.
                    self._emit(json.dumps({"entity": "resync"}))
                    while not self._stop.is_set():
                        for note in conn.notifies(timeout=1):
                            self._emit(note.payload)
            except psycopg.Error as exc:
                log.warning("Live-update connection lost, retrying: %s", type(exc).__name__)
                self._stop.wait(3)

    def _emit(self, payload: str) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._fan_out, payload)


hub = Hub()
