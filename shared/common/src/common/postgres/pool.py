"""One asyncpg pool for a process, usable from any event loop: :class:`Database`,
:class:`DatabaseNotConfigured` and :func:`create_schema`.

    Database          the pool owner. ``init()`` / ``close()`` are driven by the
                      service's lifespan; ``acquire()`` is what every store calls
                      (``async with database.acquire() as conn``). Built with no
                      pool, so the stores can hold a reference to it from their own
                      import and the pool appears when ``init()`` runs.
    create_schema()   run a store's ``CREATE … IF NOT EXISTS`` under an advisory
                      lock, so two first writers can never race on the catalog
                      (concurrent ``CREATE TABLE IF NOT EXISTS`` can fail with a
                      unique violation on ``pg_type``).
    DatabaseNotConfigured
                      raised when there is no DSN, with the sentence the service
                      gave (``not_configured`` — naming its own variables).

**Why ``acquire()`` is not just ``pool.acquire()``.** An asyncpg pool belongs
to the event loop it was created on; using it from another loop fails. In a
service there is usually exactly one loop and every call takes the pool. But a
caller on ANOTHER loop — a test that does ``asyncio.run(store.get(…))`` while
the app runs inside a ``TestClient``, an operator script, a store's lazy table
creation before the lifespan ran — gets a one-off connection that is opened and
closed around its block instead, so a store can be driven from any loop without
the caller knowing which one owns the pool. A one-off connection is the
exception, never the hot path.

asyncpg is imported at call time (the ``postgres`` extra, or the consumer's own
asyncpg). This module logs through its own logger. Used by ``classifier``
(``database.connection.database``, the one pool its job queue, references and
usage rows share).
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Optional, Union

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

logger = logging.getLogger(__name__)


class DatabaseNotConfigured(RuntimeError):
    """There is no DSN: there is no database to talk to."""


class Database:
    """One asyncpg pool, usable from the loop that created it, plus one-off
    connections for any other loop.

    Args:
        dsn:             ``postgresql://…`` — ``None`` (or empty) when the service
                         has no database configured, in which case every use raises
                         :class:`DatabaseNotConfigured` with ``not_configured``.
        min_size:        Connections the pool keeps open while idle.
        max_size:        The pool's ceiling — or a function returning it, called
                         when the pool is created (a size that needs what is only
                         loaded at startup; the classifier's counts its models'
                         slots).
        close_timeout_s: Seconds :meth:`close` waits for borrowed connections to
                         come back before it terminates the pool.
        not_configured:  The :class:`DatabaseNotConfigured` message.
    """

    def __init__(
        self,
        dsn: Optional[str],
        *,
        min_size: int = 1,
        max_size: Union[int, Callable[[], int]] = 10,
        close_timeout_s: float = 10.0,
        not_configured: str = "there is no Postgres DSN to connect to",
    ) -> None:
        self.dsn = dsn
        self.min_size = max(0, int(min_size))
        self.max_size: Union[int, Callable[[], int]] = (
            max_size if callable(max_size) else max(1, int(max_size))
        )
        self.close_timeout_s = close_timeout_s
        self.not_configured = not_configured
        self._pool: Optional[asyncpg.Pool] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def configured(self) -> bool:
        """True when there is a DSN to connect to."""
        return bool(self.dsn)

    @property
    def pooled(self) -> bool:
        """True when the pool exists AND belongs to the running loop — i.e.
        ``acquire()`` would borrow rather than open a one-off connection."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        return self._pool is not None and self._loop is loop

    def _require_dsn(self) -> str:
        if not self.dsn:
            raise DatabaseNotConfigured(self.not_configured)
        return self.dsn

    async def init(self) -> None:
        """Create the pool on the running loop. Idempotent on the same loop.

        Raises:
            DatabaseNotConfigured: There is no DSN.
            OSError / asyncpg errors: the database is unreachable or refuses
                the credentials — startup fails loudly rather than leaving
                workers that cannot claim anything.
        """
        dsn = self._require_dsn()
        loop = asyncio.get_running_loop()
        if self._pool is not None and self._loop is loop:
            return
        # A pool left over from a loop that has since ended (a TestClient
        # that exited without the lifespan closing it) cannot be closed from
        # here — its transports belong to that loop. Drop the reference.
        max_size = self.max_size() if callable(self.max_size) else self.max_size
        import asyncpg

        self._pool = await asyncpg.create_pool(
            dsn, min_size=min(self.min_size, max_size), max_size=max_size,
        )
        self._loop = loop
        logger.info("db: pool ready (max_size=%d)", max_size)

    async def close(self) -> None:
        """Close the pool. Idempotent. Waits up to ``close_timeout_s`` for
        borrowed connections, then terminates the rest."""
        pool, loop = self._pool, self._loop
        self._pool, self._loop = None, None
        if pool is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not loop:
            pool.terminate()
            return
        try:
            await asyncio.wait_for(pool.close(), timeout=self.close_timeout_s)
        except asyncio.TimeoutError:
            logger.warning(
                "db: pool did not close within %.0fs — terminating", self.close_timeout_s
            )
            pool.terminate()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        """``async with database.acquire() as conn`` — a pooled connection on
        the pool's own loop, a one-off connection anywhere else (see the
        module docstring).

        Raises:
            DatabaseNotConfigured: There is no DSN.
        """
        pool = self._pool
        if pool is not None and self._loop is asyncio.get_running_loop():
            async with pool.acquire() as conn:
                yield conn
            return
        import asyncpg

        conn = await asyncpg.connect(self._require_dsn())
        try:
            yield conn
        finally:
            await conn.close()


async def create_schema(conn: Any, lock_name: str, ddl: str) -> None:
    """Run ``ddl`` (one or more idempotent statements) in a transaction that
    first takes ``pg_advisory_xact_lock(hashtext(lock_name))``.

    Concurrent ``CREATE TABLE IF NOT EXISTS`` is not race-free in Postgres —
    two sessions can both pass the existence check and one fails with a
    unique violation on ``pg_type``. A service that creates its tables in
    order at startup only meets this in a store's lazy first-use creation,
    but the lock is one cheap round trip and makes the order irrelevant.
    """
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", lock_name)
        await conn.execute(ddl)
