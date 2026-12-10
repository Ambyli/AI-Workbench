"""The llm_calls SQL that is not a statement of UsageStore's: the DDL (_SCHEMA), the column lists
(COLUMNS, TOKEN_COLUMNS), the aggregate / day fragments and the $n WHERE builder (_Where).
UsageStore's eight statements are written inline in usage.ledger.
"""

from __future__ import annotations

from typing import Any

# Token columns are INTEGER (a per-call count never nears 2^31) so a SUM over
# them is a BIGINT — a Python int — rather than NUMERIC, which asyncpg would
# hand back as Decimal.
_SCHEMA = """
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

# The UTC calendar day of a call — GET /usage's per-day grouping. Explicitly
# UTC: date_trunc / ::date on a TIMESTAMPTZ use the SESSION time zone, which
# is whatever the server or the role was configured with.
_DAY = "to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')"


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
