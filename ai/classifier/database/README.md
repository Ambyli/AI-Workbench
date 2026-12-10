# `database`

The classifier-db connection: the DSN settings (build_dsn), the pool class (Database, DatabaseNotConfigured, create_schema), the pool size rule (pool_max) and the one process-wide Database every store shares (database.connection.database).

## Modules

| Module | What it holds |
|---|---|
| `connection.py` | The pool class (Database, DatabaseNotConfigured, create_schema), pool_max (workers + every model's max_concurrent + headroom), the not-configured message, and `database`, the process-wide pool. |
| `settings.py` | CLASSIFIER_DB_* (host / port compose-fixed), DB_DSN (build_dsn: the quoted postgresql:// DSN), the pool headroom and close timeout, and CLASSIFIER_MAX_CONCURRENT (the worker count, which also sizes the pool). |

## Environment variables

- CLASSIFIER_DB_HOST / _PORT (compose-fixed)
- CLASSIFIER_DB_USER / _PASSWORD / _NAME
- CLASSIFIER_MAX_CONCURRENT (the worker count; it also sizes the pool)

## Rules

- Postgres is the only store; ONE pool; pool_max = CLASSIFIER_MAX_CONCURRENT + every model's max_concurrent + DB_POOL_HEADROOM; DB unset or unreachable stops startup; jobs.result is JSON, not JSONB
