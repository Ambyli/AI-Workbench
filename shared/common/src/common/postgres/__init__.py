"""common.postgres — the pieces every asyncpg-backed store repeats.

    dsn     ``build_dsn``: a ``postgresql://`` DSN from host / port / user / password / name,
            the user, the password and the database name percent-quoted
    pool    ``Database`` (one asyncpg pool on the event loop that created it, plus a one-off
            connection for any other loop), ``DatabaseNotConfigured`` (there is no DSN) and
            ``create_schema`` (a store's idempotent DDL under an advisory lock)
    row     a ``TIMESTAMPTZ`` both ways: ``iso_utc`` (as asyncpg returns it -> ISO 8601 UTC with
            microseconds) and ``utc_datetime`` (an ISO string or a datetime -> an aware UTC
            datetime for a parameter)

``dsn`` and ``row`` are stdlib only; ``pool`` imports asyncpg at call time (the ``postgres``
extra, or the consumer's own asyncpg), so this package imports without it. A caller imports the
module it means (``from common.postgres.pool import Database``); the names are also exported
here. Used by ``classifier`` (its classifier-db pool, ``database.connection``, and the usage
ledger's timestamps) and by ``common.jobs.progress_postgres`` (``iso_utc``).
"""

from .dsn import build_dsn
from .pool import Database, DatabaseNotConfigured, create_schema
from .row import iso_utc, utc_datetime

__all__ = ["Database", "DatabaseNotConfigured", "build_dsn", "create_schema", "iso_utc", "utc_datetime"]
