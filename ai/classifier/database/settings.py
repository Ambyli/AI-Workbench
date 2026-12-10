"""CLASSIFIER_DB_* (host / port compose-fixed), DB_DSN (build_dsn: the quoted postgresql:// DSN),
the pool headroom and close timeout, and CLASSIFIER_MAX_CONCURRENT (the worker count, which also
sizes the pool).
"""

from __future__ import annotations

import os
from typing import Optional
from urllib.parse import quote

from common import env

# Every row the classifier keeps — the job queue (`jobs`), saved references
# (`reference_examples`) and one row per vision-model request (`llm_calls`) —
# lives in ONE Postgres database, the compose-managed `classifier-db`
# container — a networked database, so Trino can federate all of it as the
# `postgres_classifier` catalog and Superset can chart it.
# `database.connection` owns the one connection pool all three stores share.
#
# CLASSIFIER_DB_HOST is REQUIRED — there is no default and no other store:
# `database.connection.database.init()` (main's lifespan) refuses to start with a
# message naming the variables when it is empty. The compose file sets it to
# `classifier-db`; the unit tests point it at a throwaway database on
# TEST_POSTGRES_DSN. User / password / name default to `classifier`, the
# same dev-default convention as ROOFIX_DB_*.
#
# The DSN is built with urllib.parse.quote on the user and the password, so
# a password containing `@`, `:` or `/` cannot break it.
DB_HOST: str = os.environ.get("CLASSIFIER_DB_HOST", "").strip()
DB_PORT: int = env.env_int("CLASSIFIER_DB_PORT", 5432, empty_is_default=True)
DB_USER: str = os.environ.get("CLASSIFIER_DB_USER", "classifier")
DB_PASSWORD: str = os.environ.get("CLASSIFIER_DB_PASSWORD", "classifier")
DB_NAME: str = os.environ.get("CLASSIFIER_DB_NAME", "classifier")


def build_dsn(host: str, port: int, user: str, password: str, name: str) -> str:
    """``postgresql://user:password@host:port/name`` with the user, password
    and database name percent-quoted (``safe=""``), so no character in a
    credential can be read as DSN punctuation."""
    auth = quote(user, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    return f"postgresql://{auth}@{host}:{int(port)}/{quote(name, safe='')}"


DB_DSN: Optional[str] = (
    build_dsn(DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME) if DB_HOST else None
)

# CLASSIFIER_MAX_CONCURRENT: the worker tasks, each claiming one pending job at a time
# (config.py § Job queue + workers). It is read here because the pool is sized from it
# (database.connection.pool_max).
MAX_CONCURRENT: int = env.env_int("CLASSIFIER_MAX_CONCURRENT", 4, minimum=1)

# The one asyncpg pool's ceiling is computed in database.connection (``pool_max()``):
# MAX_CONCURRENT + the model registry's Σ max_concurrent + DB_POOL_HEADROOM —
# every worker, every model slot (each call writes one llm_calls row), plus
# headroom. It needs the registry, which this module does not load.
#
# The headroom is the connections that are neither a worker nor a model slot:
# the HTTP routes (GET /jobs polls, /references, /usage), each running job's
# progress flush and cancel check (CANCEL_CHECK_INTERVAL_S — a short read,
# once a second), and the artifact sweeper. A round number, not a measured
# one: a pool that is too small never errors (a caller waits for a
# connection), and the whole ceiling sits far under Postgres's default
# max_connections of 100 — classifier-db's only client is this service.
DB_POOL_HEADROOM: int = 8

# Seconds the pool's close() (database.connection.Database.close, main's
# lifespan on shutdown) waits for borrowed connections to come back before it
# terminates the pool. Shutdown cancels the workers first, so this only bites
# on a request that is still mid-query when the container stops.
DB_POOL_CLOSE_TIMEOUT_S: float = 10.0
