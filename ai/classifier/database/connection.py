"""The classifier's one Postgres connection pool (the ``classifier-db`` container):
``database``, a ``common.postgres.pool.Database`` on ``database.settings.DB_DSN``, sized by
``pool_max()``.

Every row the classifier keeps lives in one database: the job queue
(``jobs``, ``common.jobs.postgres.PostgresRegistry``) with each job's
progress history (``job_progress``,
``common.jobs.progress_postgres.PostgresProgressStore``), saved references
(``reference_examples``, ``references.store.ReferenceRegistry``) and one row
per vision-model request (``llm_calls``, ``usage.ledger.UsageStore``). They share
ONE pool rather than one each, so the connection count is sized once
(``pool_max()``) and the stores can never starve each other's
connection budget separately.

    database          the process-wide pool. Built at import time with no pool
                      yet — the stores hold a reference to it from their own
                      import, and the pool appears when the lifespan runs:
                      ``main`` drives ``init()`` / ``close()`` (which waits up to
                      ``database.settings.DB_POOL_CLOSE_TIMEOUT_S`` for borrowed
                      connections); every store calls
                      ``async with database.acquire() as conn``. With
                      CLASSIFIER_DB_HOST unset every use raises
                      ``common.postgres.pool.DatabaseNotConfigured`` with
                      ``_NOT_CONFIGURED`` — there is no other store, so the
                      classifier refuses to start.
    pool_max()        the pool's ceiling (every worker, every model slot, the
                      headroom), computed when the pool is created.

The pool class itself — a pool on the loop that created it and a one-off
connection on any other loop (a test doing ``asyncio.run(store.get(…))`` while
the app runs in a ``TestClient``), ``create_schema``'s advisory lock — is
``common.postgres.pool``.

Process flow position: imported by the three stores; ``main`` calls
``database.init()`` first thing in its lifespan and ``database.close()`` last.
"""

from __future__ import annotations

from common.postgres.pool import Database

from database.settings import DB_DSN, DB_POOL_CLOSE_TIMEOUT_S, DB_POOL_HEADROOM, MAX_CONCURRENT


def pool_max() -> int:
    """The pool's ceiling: every worker (a claim or a write each), every model
    slot in the registry (each model call writes one ``llm_calls`` row after
    its slot is released), and ``DB_POOL_HEADROOM`` for the rest (the HTTP
    routes, progress flushes, the sweeper — see ``database.settings``). A pool
    that is too small never errors; a caller just waits for a connection.

    Read when the pool is created, not at import: it needs the model registry
    (``models.registry``), which is loaded and validated at startup.
    """
    from models import registry as models_registry

    return MAX_CONCURRENT + models_registry.get_registry().total_concurrency() + DB_POOL_HEADROOM


_NOT_CONFIGURED = (
    "the classifier keeps its job queue, references and model-usage rows in "
    "Postgres (the classifier-db container) and has no other store, but "
    "CLASSIFIER_DB_HOST is not set. Set CLASSIFIER_DB_HOST / _PORT / _USER / "
    "_PASSWORD / _NAME — ai/classifier/docker-compose.classifier.yml sets them "
    "for the container; the unit tests derive them from TEST_POSTGRES_DSN."
)


database = Database(
    DB_DSN,
    min_size=1,
    max_size=pool_max,
    close_timeout_s=DB_POOL_CLOSE_TIMEOUT_S,
    not_configured=_NOT_CONFIGURED,
)
