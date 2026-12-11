"""The classifier-db connection: the DSN settings (DB_DSN, built by common.postgres.dsn.build_dsn),
the pool size rule (pool_max) and the one process-wide pool every store shares
(database.connection.database, a common.postgres.pool.Database).
"""
