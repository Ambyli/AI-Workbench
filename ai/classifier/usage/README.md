# `usage`

The llm_calls table: which job / unit a call belongs to, one row per model request, its SQL (usage.queries: the DDL, every statement UsageStore runs, its filters and groupings), the never-raising UsageStore, a job's usage totals.

## Modules

| Module | What it holds |
|---|---|
| `accounting.py` | A row from a response: build_row (its token counts read with common.chat.completion.usage_counts). |
| `attribution.py` | The call-attribution context vars (job_id_var, job_type_var, unit_var) and unit_scope. |
| `ledger.py` | UsageStore (the llm_calls store: it runs usage.queries' statements with its filters and groupings, a TIMESTAMPTZ to / from ISO through common.postgres.row), the process-wide usage_store and record_call (the one write path). |
| `metrics.py` | classifier_llm_usage_write_errors_total. |
| `queries.py` | Every llm_calls SQL text: the DDL (SCHEMA), UsageStore's statements (INSERT_CALL, DELETE_JOB_CALLS, SELECT_JOB_CALLS, SELECT_JOB_SPAN) and the builders of its filtered ones (aggregate_sql, models_sql, count_jobs_sql), the $n WHERE builder (_Where) and the predicates it numbers (JOB_ID_IS, STARTED_FROM, STARTED_BEFORE, JOB_TYPE_IS, MODEL_ID_IS), the grouping columns (BY_KIND, BY_OUTCOME, BY_CRITERION, BY_MODEL_ID, BY_DAY), the column lists (COLUMNS, TOKEN_COLUMNS) and the aggregate fragment. |
| `settings.py` | LLM_CALL_ERROR_MAX_CHARS. |
| `totals.py` | A finished job's usage totals added to its result. |

## Environment variables

None.

## Rules

- llm_calls outlives its job on purpose; the logprob payload is never stored (usage / finish_reason only)
- Every llm_calls SQL text — the statements, the filter predicates, the grouping columns — is usage/queries.py; UsageStore only runs it (scripts/check_sql.py reports a SQL statement written anywhere else; it cannot tell a predicate or a column name from other text)

## From llm/usage.py

Each row names the registry model it was addressed to (``model_id``, from
``models.yaml``) and the URL it was actually posted to (``api_url``); the
job and summary views group by it (``by_model``) and ``GET /usage`` filters
on it (``?model=``).

The Prometheus counters ``inference.metrics`` keeps are process-wide and labelled by
call KIND only — they answer "where does the model's time go", never "what did
job abc123 cost". This package answers the second question, durably:

    job_id_var / job_type_var  (usage.attribution) which job made the call. Set once per job by
                               ``jobs.queue.ClassifierQueue.handle_job``.
    unit_var                   which unit of that job: ``{"criterion", "item",
                               "document"}``. Set by ``analysis.scheduler`` —
                               item and document in ``run_item`` BEFORE the
                               ``references: "auto"`` selection call (which
                               serves every criterion on the item, so it
                               carries the item and no criterion), and the
                               criterion too in ``_evaluate`` /
                               ``_evaluate_document``.
    unit_scope()               the context manager the scheduler sets
                               ``unit_var`` with.
    UsageStore                 (usage.ledger) the ``llm_calls`` table, in the SAME
                               ``classifier-db`` Postgres as the jobs table.
                               asyncpg, through the one pool
                               ``database.connection.database`` owns, exactly like
                               ``references.store.ReferenceRegistry``.
    usage_store                the process-wide instance. Every reader looks
                               it up on ``usage.ledger`` at call time, so a test
                               can swap it for one of its own.
    record_call()              what ``inference.transport._post`` calls once per request,
                               ok or error, after the request's model-limit
                               slot is released. NEVER raises.

Why ContextVars rather than arguments: the call sites that reach ``_post`` —
the scoring call, the box loop's ask / refine / verify, the selection and the
describe call — are four modules deep below the scheduler, and threading a
job id through every one of them would touch every signature for a concern
none of them has. asyncio copies the current context into every child task
(``gather``, ``create_task``, ``to_thread``), and every scheduler unit is its
own task under ``gather``, so a value set once at the top of a job or a unit
reaches every call underneath it — and two concurrent units can never see each
other's. A call made outside a job (none today) is still recorded, with a
NULL ``job_id``.

**Retention: the rows outlive the job.** The artifact sweeper prunes job rows
and directories past JOB_TTL_HOURS and never touches ``llm_calls`` — a cost
record is worth more after the job is gone than while it is fresh. The only
thing that removes a job's rows is ``DELETE /jobs/{id}`` (``main`` wires
:meth:`UsageStore.delete_job` into the jobs router's ``on_delete`` hook).

**Accounting can never fail a model call.** ``record_call`` catches
everything — building the row, reaching the database, the insert — logs a
warning and counts it in ``classifier_llm_usage_write_errors_total``. The
write happens after the slot is released, so a slow database never holds a
model slot either.

The ``usage`` column (``JSONB``) keeps the response's ``usage`` object
verbatim, so whatever vLLM reports beyond the five token columns (multimodal
token counts, a future field) is not lost — and Trino / ``psql`` can read a
field of it without parsing text. ``started_at`` is a ``TIMESTAMPTZ``; the API
still hands it out as the ISO-8601 UTC string (microseconds, ``+00:00``) it
always did. Cached tokens are only reported when vLLM runs with
``--enable-prompt-tokens-details``; a token total is NULL (not 0) when no
call in it reported that number.

Process flow position: ``inference.transport._post`` writes; ``api.usage``
(``GET /jobs/{id}/usage``, ``GET /usage``) and ``jobs.queue.handle_job`` (the
result's ``usage`` block, ``usage.totals``) read; ``main`` creates the table and deletes a
job's rows with the job.
