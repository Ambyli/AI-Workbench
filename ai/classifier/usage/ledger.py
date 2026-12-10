"""Model usage records: one row per model request, linked to its job."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

import asyncpg
from common.postgres.pool import Database, create_schema
from common.postgres.row import iso_utc, utc_datetime

from database.connection import database
from service.log import logger
from usage import accounting
from usage.metrics import llm_usage_write_errors
from usage.queries import (
    BY_CRITERION,
    BY_DAY,
    BY_KIND,
    BY_MODEL_ID,
    BY_OUTCOME,
    COLUMNS,
    DELETE_JOB_CALLS,
    INSERT_CALL,
    JOB_ID_IS,
    JOB_TYPE_IS,
    MODEL_ID_IS,
    SCHEMA,
    SELECT_JOB_CALLS,
    SELECT_JOB_SPAN,
    STARTED_BEFORE,
    STARTED_FROM,
    TOKEN_COLUMNS,
    _Where,
    aggregate_sql,
    count_jobs_sql,
    models_sql,
)


def _block(row: asyncpg.Record) -> dict[str, Any]:
    """One aggregate row → the totals dict every view returns."""
    out: dict[str, Any] = {
        "calls": int(row["calls"]),
        "errors": int(row["errors"]),
        "seconds": round(float(row["seconds"] or 0.0), 3),
    }
    for column in TOKEN_COLUMNS:
        value = row[column]
        out[column] = int(value) if value is not None else None
    return out


def _call(row: asyncpg.Record) -> dict[str, Any]:
    """One ``llm_calls`` row → the API's call entry (``started_at`` as an ISO
    string, ``usage`` decoded)."""
    out = {key: row[key] for key in row.keys() if key != "usage"}
    out["started_at"] = iso_utc(row["started_at"])
    usage = row["usage"]
    if isinstance(usage, str):
        try:
            usage = json.loads(usage)
        except json.JSONDecodeError:
            usage = None
    out["usage"] = usage if isinstance(usage, dict) else None
    return out


class UsageStore:
    """The ``llm_calls`` table.

    The table is created by :meth:`init` (``main``'s lifespan) and, failing
    that, lazily by the first write or read — so a test or a script that
    calls the model without the app's lifespan still records, instead of
    logging an "undefined table" warning per call.

    Args:
        db: The classifier's pool (``database.connection.database``, a
            :class:`common.postgres.pool.Database`) — the one pool shared with the jobs table
            and ``reference_examples``.
    """

    def __init__(self, db: Database) -> None:
        self.db = db
        self._ready = False

    async def init(self) -> None:
        """Create the table and its indexes. Idempotent."""
        async with self.db.acquire() as conn:
            await create_schema(conn, "classifier.llm_calls", SCHEMA)
        self._ready = True

    async def _ensure(self) -> None:
        if not self._ready:
            await self.init()

    # ── Writes ────────────────────────────────────────────────────────────
    async def record(self, row: dict[str, Any]) -> bool:
        """Insert one call. NEVER raises: a failure is logged, counted in
        ``classifier_llm_usage_write_errors_total`` and reported as False."""
        try:
            await self._insert(row)
            return True
        except Exception as exc:  # noqa: BLE001 — accounting must never fail a call
            llm_usage_write_errors.inc()
            logger.warning(
                "usage: could not record llm call job=%s label=%s: %s",
                row.get("job_id") if isinstance(row, dict) else None,
                row.get("label") if isinstance(row, dict) else None,
                exc,
            )
            return False

    async def _insert(self, row: dict[str, Any]) -> None:
        await self._ensure()
        values: list[Any] = []
        for column in COLUMNS:
            value = row.get(column)
            if column == "started_at":
                value = utc_datetime(value)
            elif column == "usage":
                value = json.dumps(value) if value is not None else None
            values.append(value)
        async with self.db.acquire() as conn:
            await conn.execute(INSERT_CALL, *values)

    async def delete_job(self, job_id: str) -> int:
        """Remove every call of one job; the number removed."""
        await self._ensure()
        async with self.db.acquire() as conn:
            status = await conn.execute(DELETE_JOB_CALLS, job_id)
        try:
            return int(status.rsplit(" ", 1)[-1])
        except ValueError:
            return 0

    # ── Reads ─────────────────────────────────────────────────────────────
    async def calls(self, job_id: str) -> list[dict[str, Any]]:
        """Every call of one job, in the order they were made."""
        await self._ensure()
        async with self.db.acquire() as conn:
            rows = await conn.fetch(SELECT_JOB_CALLS, job_id)
        return [_call(row) for row in rows]

    async def _aggregate(
        self, where: _Where, group_by: Optional[str] = None,
    ) -> list[tuple[Any, dict[str, Any]]]:
        """``[(group key, totals block)]`` for the rows matching ``where``.

        A grouped list is ordered by its key with NULL FIRST, so
        ``by_criterion`` lists the calls that belong to no criterion
        (selection, describe) first.
        """
        await self._ensure()
        async with self.db.acquire() as conn:
            rows = await conn.fetch(aggregate_sql(where.sql, group_by), *where.args)
        return [(row["grp"], _block(row)) for row in rows]

    async def _models(self, where: _Where) -> list[str]:
        """The distinct models that answered (reported name, else requested)."""
        async with self.db.acquire() as conn:
            rows = await conn.fetch(models_sql(where.sql), *where.args)
        return [row["model"] for row in rows]

    async def _by_model(self, where: _Where) -> list[dict[str, Any]]:
        """The totals block per registry id (``model_id``), as a LIST like
        ``by_criterion``: rows written before the registry have no id, and
        ``null`` cannot be a JSON object key."""
        return [
            {"model": model_id, **block}
            for model_id, block in await self._aggregate(where, BY_MODEL_ID)
        ]

    async def totals(self, job_id: str) -> dict[str, Any]:
        """One job's totals, plus the same block per kind, outcome, criterion
        and model.

        Returns ``{"totals", "by_kind", "by_outcome", "by_criterion",
        "by_model"}``. ``totals`` also carries ``models`` and
        ``first_call_at`` / ``last_call_at``. ``by_criterion`` is a LIST of
        blocks each with its ``criterion`` — the per-item selection and the
        describe call belong to no criterion, and ``null`` cannot be a JSON
        object key; ``by_model`` is a list of blocks each with its ``model``
        (the registry id) for the same reason.
        """
        where = _Where().add(JOB_ID_IS, job_id)
        ((_, totals),) = await self._aggregate(where)
        totals["models"] = await self._models(where)
        async with self.db.acquire() as conn:
            span = await conn.fetchrow(SELECT_JOB_SPAN, job_id)
        totals["first_call_at"], totals["last_call_at"] = iso_utc(span["first"]), iso_utc(span["last"])
        return {
            "totals": totals,
            "by_kind": dict(await self._aggregate(where, BY_KIND)),
            "by_outcome": dict(await self._aggregate(where, BY_OUTCOME)),
            "by_criterion": [
                {"criterion": name, **block}
                for name, block in await self._aggregate(where, BY_CRITERION)
            ],
            "by_model": await self._by_model(where),
        }

    async def summary(
        self,
        *,
        since: Optional[str | datetime] = None,
        until: Optional[str | datetime] = None,
        job_type: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        """Totals across jobs, grouped by kind, by model and by UTC day.

        Args:
            since:    Inclusive lower bound on ``started_at`` (an ISO string,
                      as ``common.jobs.progress.now_iso`` writes it, or a datetime).
            until:    Exclusive upper bound.
            job_type: Only calls made by jobs of this type.
            model:    Only calls addressed to this registry id.
        """
        where = _Where()
        if since is not None:
            where.add(STARTED_FROM, utc_datetime(since))
        if until is not None:
            where.add(STARTED_BEFORE, utc_datetime(until))
        if job_type is not None:
            where.add(JOB_TYPE_IS, job_type)
        if model is not None:
            where.add(MODEL_ID_IS, model)
        ((_, totals),) = await self._aggregate(where)
        totals["models"] = await self._models(where)
        async with self.db.acquire() as conn:
            jobs = await conn.fetchval(count_jobs_sql(where.sql), *where.args)
        totals["jobs"] = int(jobs or 0)
        return {
            "totals": totals,
            "by_kind": dict(await self._aggregate(where, BY_KIND)),
            "by_model": await self._by_model(where),
            "by_day": [
                {"day": day, **block}
                for day, block in await self._aggregate(where, BY_DAY)
            ],
        }

    async def job_usage(self, job_id: str) -> dict[str, Any]:
        """The compact block ``handle_job`` puts in a job's result as ``usage``."""
        totals = (await self.totals(job_id))["totals"]
        return {**totals, "usage_url": f"/jobs/{job_id}/usage"}


usage_store = UsageStore(database)


async def record_call(**fields: Any) -> None:
    """Build the row for one request and write it. NEVER raises.

    Called by ``inference.transport._post`` once per request with
    :func:`usage.accounting.build_row`'s arguments. The store is looked up on this module at
    call time, so a test that replaces ``usage.ledger.usage_store`` captures every call.
    """
    try:
        row = accounting.build_row(**fields)
    except Exception as exc:  # noqa: BLE001 — accounting must never fail a call
        llm_usage_write_errors.inc()
        logger.warning("usage: could not build the llm call row (%s): %s",
                       fields.get("label"), exc)
        return
    await usage_store.record(row)
