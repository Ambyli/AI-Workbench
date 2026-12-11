"""Tests for common.postgres: build_dsn (dsn), iso_utc / utc_datetime (row) — stdlib — and
Database / create_schema (pool) against the Postgres on ``TEST_POSTGRES_DSN`` (those skip without
it; a run that skipped them has not passed)."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from common import postgres
from common.postgres import dsn, pool, row

_DSN = os.environ.get("TEST_POSTGRES_DSN")
needs_postgres = pytest.mark.skipif(not _DSN, reason="TEST_POSTGRES_DSN not set")


# ---------------------------------------------------------------------------
# dsn
# ---------------------------------------------------------------------------


def test_build_dsn_quotes_every_credential_and_the_name():
    assert dsn.build_dsn("db", 5432, "classifier", "classifier", "classifier") == (
        "postgresql://classifier:classifier@db:5432/classifier"
    )
    assert dsn.build_dsn("db", "5433", "u@x", "p:a/s@s", "my db") == (
        "postgresql://u%40x:p%3Aa%2Fs%40s@db:5433/my%20db"
    )


def test_build_dsn_without_a_password_leaves_it_out():
    assert dsn.build_dsn("h", 1, "u", "", "n") == "postgresql://u@h:1/n"


def test_build_dsn_ints_the_port():
    assert dsn.build_dsn("h", 5432.0, "u", "p", "n") == "postgresql://u:p@h:5432/n"
    with pytest.raises(ValueError):
        dsn.build_dsn("h", "port", "u", "p", "n")


# ---------------------------------------------------------------------------
# row
# ---------------------------------------------------------------------------


def test_iso_utc_is_utc_with_microseconds():
    aware = datetime(2026, 12, 10, 9, 30, 5, tzinfo=timezone(timedelta(hours=-7)))
    assert row.iso_utc(aware) == "2026-12-10T16:30:05.000000+00:00"
    assert row.iso_utc(datetime(2026, 1, 2, 3, 4, 5, 6)) == "2026-01-02T03:04:05.000006+00:00"


def test_iso_utc_passes_none_and_strs_anything_else():
    assert row.iso_utc(None) is None
    assert row.iso_utc("2026-01-01") == "2026-01-01"
    assert row.iso_utc(date(2026, 1, 1)) == "2026-01-01"
    assert row.iso_utc(5) == "5"


def test_utc_datetime_reads_iso_text_and_datetimes_as_utc():
    want = datetime(2026, 12, 10, 16, 30, 5, tzinfo=timezone.utc)
    assert row.utc_datetime("2026-12-10T16:30:05Z") == want
    assert row.utc_datetime(" 2026-12-10T09:30:05-07:00 ") == want
    assert row.utc_datetime("2026-12-10T16:30:05") == want
    assert row.utc_datetime(datetime(2026, 12, 10, 16, 30, 5)) == want
    assert row.utc_datetime("2026-12-10") == datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert row.utc_datetime(None) is None


def test_utc_datetime_refuses_what_is_not_iso():
    with pytest.raises(ValueError):
        row.utc_datetime("yesterday")


def test_the_two_are_each_others_inverse_on_an_aware_datetime():
    at = datetime(2026, 3, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
    assert row.utc_datetime(row.iso_utc(at)) == at


def test_the_package_exports_the_same_objects():
    assert postgres.build_dsn is dsn.build_dsn
    assert postgres.Database is pool.Database
    assert postgres.DatabaseNotConfigured is pool.DatabaseNotConfigured
    assert postgres.create_schema is pool.create_schema
    assert postgres.iso_utc is row.iso_utc
    assert postgres.utc_datetime is row.utc_datetime


# ---------------------------------------------------------------------------
# pool
# ---------------------------------------------------------------------------


def test_no_dsn_refuses_every_use_with_the_given_sentence():
    db = pool.Database(None, not_configured="set FOO_DB_HOST")
    assert db.configured is False
    with pytest.raises(pool.DatabaseNotConfigured, match="set FOO_DB_HOST"):
        asyncio.run(db.init())

    async def borrow():
        async with db.acquire():
            pass

    with pytest.raises(pool.DatabaseNotConfigured, match="set FOO_DB_HOST"):
        asyncio.run(borrow())


def test_sizes_are_clamped_and_a_size_function_is_kept():
    assert pool.Database("x", min_size=-3, max_size=0).min_size == 0
    assert pool.Database("x", max_size=0).max_size == 1

    def size() -> int:
        return 7

    assert pool.Database("x", max_size=size).max_size is size


def test_pooled_is_false_outside_a_loop_and_before_init():
    db = pool.Database("postgresql://nowhere/x")
    assert db.pooled is False

    async def inside() -> bool:
        return db.pooled

    assert asyncio.run(inside()) is False


@needs_postgres
def test_init_acquire_close_on_one_loop_and_one_off_elsewhere(caplog):
    calls: list[int] = []

    def size() -> int:
        calls.append(1)
        return 3

    db = pool.Database(_DSN, max_size=size, close_timeout_s=5)

    async def run() -> tuple:
        await db.init()
        await db.init()  # idempotent on the same loop: the size is asked once
        pooled = db.pooled
        async with db.acquire() as conn:
            one = await conn.fetchval("SELECT 1")
        await db.close()
        await db.close()  # idempotent
        return pooled, one

    with caplog.at_level(logging.INFO, logger="common.postgres.pool"):
        pooled, one = asyncio.run(run())
    assert (pooled, one, calls) == (True, 1, [1])
    assert any(r.name == "common.postgres.pool" and r.getMessage() == "db: pool ready (max_size=3)"
               for r in caplog.records)

    async def elsewhere() -> int:
        async with db.acquire() as conn:  # no pool on this loop: a one-off connection
            return await conn.fetchval("SELECT 2")

    assert asyncio.run(elsewhere()) == 2


@needs_postgres
def test_a_pool_from_another_loop_is_terminated_not_awaited():
    db = pool.Database(_DSN, max_size=2)
    owner = asyncio.new_event_loop()  # the pool's loop, still open (not running) at the close
    try:
        owner.run_until_complete(db.init())

        async def close_here() -> bool:
            await db.close()
            return db.pooled

        assert asyncio.run(close_here()) is False
        assert db._pool is None
        owner.run_until_complete(asyncio.sleep(0.05))  # let the aborted transports finish
    finally:
        owner.close()


@needs_postgres
def test_close_terminates_after_the_timeout(caplog):
    db = pool.Database(_DSN, max_size=2, close_timeout_s=0.2)

    async def run() -> None:
        await db.init()
        held = await db._pool.acquire()  # a borrowed connection never comes back
        try:
            await db.close()
        finally:
            await asyncio.sleep(0)
            del held

    with caplog.at_level(logging.WARNING, logger="common.postgres.pool"):
        asyncio.run(run())
    assert any("did not close within 0s" in r.getMessage() for r in caplog.records)


@needs_postgres
def test_create_schema_runs_the_ddl_under_the_lock():
    table = f"common_postgres_test_{uuid.uuid4().hex[:8]}"
    db = pool.Database(_DSN)

    async def run() -> bool:
        async with db.acquire() as conn:
            await pool.create_schema(conn, "common.test", f"CREATE TABLE IF NOT EXISTS {table} (id INT)")
            await pool.create_schema(conn, "common.test", f"CREATE TABLE IF NOT EXISTS {table} (id INT)")
            exists = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", table)
            await conn.execute(f"DROP TABLE {table}")
            return exists

    assert asyncio.run(run()) is True
