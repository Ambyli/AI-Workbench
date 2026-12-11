# `database`

The classifier-db connection: the DSN settings (DB_DSN, built by common.postgres.dsn.build_dsn), the pool size rule (pool_max) and the one process-wide pool every store shares (database.connection.database, a common.postgres.pool.Database).

## Modules

| Module | What it holds |
|---|---|
| `connection.py` | `database`, the process-wide pool (a common.postgres.pool.Database — the pool class, DatabaseNotConfigured and create_schema are common.postgres.pool's), pool_max (workers + every model's max_concurrent + headroom) and the not-configured message. |
| `settings.py` | CLASSIFIER_DB_* (host / port compose-fixed), DB_DSN (the quoted postgresql:// DSN, common.postgres.dsn.build_dsn), the pool headroom and close timeout, and CLASSIFIER_MAX_CONCURRENT (the worker count, which also sizes the pool). |

## Environment variables

- CLASSIFIER_DB_HOST / _PORT (compose-fixed)
- CLASSIFIER_DB_USER / _PASSWORD / _NAME
- CLASSIFIER_MAX_CONCURRENT (the worker count; it also sizes the pool)

## Rules

- Postgres is the only store; ONE pool; pool_max = CLASSIFIER_MAX_CONCURRENT + every model's max_concurrent + DB_POOL_HEADROOM; DB unset or unreachable stops startup; jobs.result is JSON, not JSONB
