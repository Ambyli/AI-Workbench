"""Every llm_calls SQL text: the DDL (SCHEMA), UsageStore's statements (INSERT_CALL,
DELETE_JOB_CALLS, SELECT_JOB_CALLS, SELECT_JOB_SPAN) and the builders of its filtered ones
(aggregate_sql, models_sql, count_jobs_sql — over the $n WHERE clause _Where builds from the
predicates JOB_ID_IS, STARTED_FROM, STARTED_BEFORE, JOB_TYPE_IS, MODEL_ID_IS), the grouping
columns (BY_KIND, BY_OUTCOME, BY_CRITERION, BY_MODEL_ID, BY_DAY), the column lists (COLUMNS,
TOKEN_COLUMNS) and the aggregate fragment. usage.ledger only runs them: it writes no SQL of its
own.
"""

from __future__ import annotations

from typing import Any

# Token columns are INTEGER (a per-call count never nears 2^31) so a SUM over
# them is a BIGINT — a Python int — rather than NUMERIC, which asyncpg would
# hand back as Decimal.
SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
    id                BIGSERIAL PRIMARY KEY,
    job_id            TEXT,
    job_type          TEXT,
    request_id        TEXT,
    started_at        TIMESTAMPTZ NOT NULL,
    label             TEXT,
    kind              TEXT NOT NULL,
    criterion         TEXT,
    item              INTEGER,
    document          INTEGER,
    attempt           INTEGER,
    model_requested   TEXT,
    model_reported    TEXT,
    api_url           TEXT,
    max_tokens        INTEGER,
    outcome           TEXT NOT NULL,
    http_status       INTEGER,
    error             TEXT,
    finish_reason     TEXT,
    seconds           DOUBLE PRECISION NOT NULL,
    prompt_tokens     INTEGER,
    cached_tokens     INTEGER,
    completion_tokens INTEGER,
    reasoning_tokens  INTEGER,
    total_tokens      INTEGER,
    usage             JSONB,
    model_id          TEXT
);
-- model_id (the models.yaml registry id) arrived with the model registry; a
-- table created before it gains the column here. Rows written before it have
-- NULL — model_requested / api_url still say what they called.
ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS model_id TEXT;
CREATE INDEX IF NOT EXISTS llm_calls_job ON llm_calls (job_id);
CREATE INDEX IF NOT EXISTS llm_calls_started ON llm_calls (started_at);
"""

# Insert order; every key of a row built by usage.accounting.build_row, ``id`` aside.
COLUMNS: tuple[str, ...] = (
    "job_id", "job_type", "request_id", "started_at", "label", "kind",
    "criterion", "item", "document", "attempt", "model_requested",
    "model_reported", "api_url", "max_tokens", "outcome", "http_status",
    "error", "finish_reason", "seconds", "prompt_tokens", "cached_tokens",
    "completion_tokens", "reasoning_tokens", "total_tokens", "usage", "model_id",
)

# The token columns, in the order every totals block lists them.
TOKEN_COLUMNS: tuple[str, ...] = (
    "prompt_tokens", "cached_tokens", "completion_tokens", "reasoning_tokens", "total_tokens",
)

# One aggregate expression list, shared by every grouping so the job view,
# the per-kind / per-criterion / per-day breakdowns and GET /usage can never
# disagree on what "calls" or "seconds" means. SUM over a token column is
# NULL when no call in the group reported it — deliberately not 0.
_AGGREGATES = (
    "COUNT(*) AS calls, "
    "COUNT(*) FILTER (WHERE outcome = 'error') AS errors, "
    "COALESCE(SUM(seconds), 0) AS seconds, "
    + ", ".join(f"SUM({c}) AS {c}" for c in TOKEN_COLUMNS)
)

# The columns the job and summary views group by (aggregate_sql's ``group_by``).
BY_KIND = "kind"
BY_OUTCOME = "outcome"
BY_CRITERION = "criterion"
BY_MODEL_ID = "model_id"
# The UTC calendar day of a call — GET /usage's per-day grouping. Explicitly
# UTC: date_trunc / ::date on a TIMESTAMPTZ use the SESSION time zone, which
# is whatever the server or the role was configured with.
BY_DAY = "to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')"


class _Where:
    """A WHERE clause built from ``$n`` placeholders, numbered as clauses are
    added — asyncpg has no ``?``, and every reader here composes its filter
    piece by piece."""

    def __init__(self) -> None:
        self.clauses: list[str] = []
        self.args: list[Any] = []

    def add(self, template: str, value: Any) -> "_Where":
        """``template`` holds one ``{}`` for this value's placeholder."""
        self.args.append(value)
        self.clauses.append(template.format(f"${len(self.args)}"))
        return self

    @property
    def sql(self) -> str:
        return " AND ".join(self.clauses) if self.clauses else "TRUE"


# The predicates the readers filter on, each added through _Where (its ``{}`` is the value's
# $n): one job's calls, a started_at window (from inclusive, before exclusive), a job type, a
# registry id.
JOB_ID_IS = "job_id = {}"
STARTED_FROM = "started_at >= {}"
STARTED_BEFORE = "started_at < {}"
JOB_TYPE_IS = "job_type = {}"
MODEL_ID_IS = "model_id = {}"


# One call's row: every column of COLUMNS, as $1..$n — the usage column cast to JSONB.
INSERT_CALL = (
    f"INSERT INTO llm_calls ({', '.join(COLUMNS)}) VALUES ("
    + ", ".join(
        f"${n}::jsonb" if column == "usage" else f"${n}"
        for n, column in enumerate(COLUMNS, start=1)
    )
    + ")"
)

# Every call of one job ($1), and only that job's, removed.
DELETE_JOB_CALLS = "DELETE FROM llm_calls WHERE job_id = $1"

# Every call of one job ($1), in the order they were made.
SELECT_JOB_CALLS = "SELECT * FROM llm_calls WHERE job_id = $1 ORDER BY started_at, id"

# One job's ($1) first and last call.
SELECT_JOB_SPAN = (
    "SELECT MIN(started_at) AS first, MAX(started_at) AS last "
    "FROM llm_calls WHERE job_id = $1"
)


def aggregate_sql(where_sql: str, group_by: str | None = None) -> str:
    """The totals block (_AGGREGATES) of the rows matching ``where_sql``, as one row (``grp``
    NULL), or one row per ``group_by`` value (``grp``) ordered by it, NULL first."""
    select = f"{group_by} AS grp, " if group_by else "NULL AS grp, "
    sql = f"SELECT {select}{_AGGREGATES} FROM llm_calls WHERE {where_sql}"
    if group_by:
        sql += f" GROUP BY {group_by} ORDER BY {group_by} NULLS FIRST"
    return sql


def models_sql(where_sql: str) -> str:
    """The distinct models that answered the rows matching ``where_sql`` (reported name, else
    requested), sorted."""
    return (
        "SELECT DISTINCT COALESCE(model_reported, model_requested) AS model "
        f"FROM llm_calls WHERE {where_sql} "
        "AND COALESCE(model_reported, model_requested) IS NOT NULL ORDER BY 1"
    )


def count_jobs_sql(where_sql: str) -> str:
    """How many distinct jobs the rows matching ``where_sql`` belong to."""
    return f"SELECT COUNT(DISTINCT job_id) FROM llm_calls WHERE {where_sql}"
