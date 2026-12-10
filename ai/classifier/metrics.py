"""Prometheus metrics for the classifier's job pipeline.

Kept in their own module so both the HTTP layer (api/, which counts
submissions) and the worker glue (jobs/queue.py, which records outcomes and
durations) import the same objects without either importing the other.

The reference gauges (``classifier_references{status}``, ``_reference_bytes``,
``_reference_dirs``) are refreshed by ai/classifier/references/store.py on every
create, finish, fail and delete; the creation outcomes and the generated
descriptions are counted by jobs/runners.py.

``llm_bbox_attempts`` (llm/boxes.py) lives here for the same reason: it is produced in one
module and read in none. The packages the restructure has already moved define their
metrics in their own ``metrics.py`` — ``inference.metrics`` (the model calls),
``usage.metrics`` (a usage row that could not be written) and ``artifacts.metrics`` (the
artifact gauges, refreshed by ``artifacts.sweeping`` on every sweep and whenever a directory
is written, cached into, or deleted).

Scraped by Prometheus (see prometheus.yml) and visualised in Grafana alongside
LiteLLM metrics from the same Prometheus instance.
"""

from prometheus_client import Counter, Gauge, Histogram

jobs_total = Counter(
    "classifier_jobs_total",
    "Total jobs by type and final status",
    # type: assess | reference; status: pending (submitted) | completed |
    # failed | cancelled (POST /jobs/{id}/cancel, or a running job deleted)
    ["type", "status"],
)
job_duration = Histogram(
    "classifier_job_duration_seconds",
    "End-to-end job processing time from claim to store write",
    ["type"],
)
job_queue_depth = Gauge(
    "classifier_job_queue_depth",
    "Number of jobs currently waiting in phase=pending",
)
# The queue limit (CLASSIFIER_QUEUE_LIMIT, jobs/queue.py). `jobs_open` is what
# the limit counts — every unfinished row, waiting or running — refreshed with
# the depth gauge above (each submit, cancel and start) and on every refusal;
# chart it against `job_queue_limit` (set at start; 0 = no limit). A refused
# submit never reaches jobs_total{status="pending"}: it has no job id.
jobs_open = Gauge(
    "classifier_jobs_open",
    "Jobs waiting or running (phases staging + pending + processing) — what "
    "CLASSIFIER_QUEUE_LIMIT counts",
)
job_queue_limit = Gauge(
    "classifier_job_queue_limit",
    "CLASSIFIER_QUEUE_LIMIT: jobs that may be waiting or running at once (0 = no limit)",
)
jobs_rejected = Counter(
    "classifier_jobs_rejected_total",
    "Submits refused before a job was created, by job type and reason",
    # type: assess | reference; reason: queue_full (a 429 — the queue was at
    # CLASSIFIER_QUEUE_LIMIT)
    ["type", "reason"],
)
jobs_in_flight = Gauge(
    "classifier_jobs_in_flight",
    "Number of jobs currently being processed by a worker (<= CLASSIFIER_MAX_CONCURRENT)",
)
# References (references/store.py refreshes the gauges on every create,
# finish, fail and delete; jobs/runners.py counts the outcomes).
references_by_status = Gauge(
    "classifier_references",
    "Stored reference examples by status",
    ["status"],  # pending | ready | failed
)
reference_bytes = Gauge(
    "classifier_reference_bytes",
    "Total bytes held in CLASSIFIER_REFERENCE_DIR (never swept; bounded by "
    "CLASSIFIER_REFERENCE_MAX_COUNT)",
)
reference_dirs = Gauge(
    "classifier_reference_dirs",
    "Number of reference directories currently on disk",
)
references_created_total = Counter(
    "classifier_references_created_total",
    "Reference creation jobs by outcome",
    ["outcome"],  # ready | failed
)
reference_describe_total = Counter(
    "classifier_reference_describe_total",
    "Generated reference descriptions by outcome",
    # ok      — the model described the page
    # failed  — the call failed; the reference was readied without one
    ["outcome"],
)
reference_calls_total = Counter(
    "classifier_reference_calls_total",
    "Vision-model calls made on behalf of references (analysis/references.py, "
    "analysis/llm_eval.py)",
    # selection  — one `references: "auto"` selection call per item (any outcome)
    # scoring    — one reference-guided scoring call (any outcome)
    # box_ask    — one box-loop ask that carried examples (CLASSIFIER_REFERENCE_BOX_ASK)
    # box_refine — one refine call that carried example crops (_BOX_REFINE)
    # box_verify — one verify call that carried example crops (_BOX_VERIFY)
    #              a box call is `failed` when it returned no usable answer
    ["kind", "outcome"],  # outcome: ok | failed
)
# Adaptive criteria (options.mode "adaptive", analysis/llm_eval.py): one per
# unit whose fast readout escalated to the escalation model's reasoned call
# (CLASSIFIER_ESCALATION_MODEL). The escalation rate is this over the fast
# readouts of adaptive units (classifier_llm_call_seconds_count{kind="fast"}
# counts every readout).
escalations_total = Counter(
    "classifier_escalations_total",
    "Adaptive criteria escalated from the fast readout to the escalation model's "
    "reasoned call, by escalation model (registry id), why and outcome",
    # model   — the escalation model's registry id
    # why     — confidence (the readout's confidence under the threshold) |
    #           incomplete (its coverage under fast.min_coverage, or no
    #           logprobs — a hits digit readout that runs past one digit
    #           included) | cap (the probability cap — unseen labels, or a
    #           hits count's unresolved digit branches)
    # outcome — ok (the reasoned answer is the result) | failed (the call
    #           failed: a complete readout's answer stands; after an
    #           incomplete / capped readout the unit errors)
    ["model", "why", "outcome"],
)
llm_bbox_attempts = Counter(
    "classifier_llm_bbox_attempts_total",
    "LLM enforcement-loop attempts by outcome and box mode",
    # outcome:
    #   accepted         — the box validated AND the crop confirmed it
    #   rejected_invalid — the numbers were not a usable box
    #   rejected_verify  — the box was usable but the crop did not show it (or
    #                      could not be read — a fast verify readout refused)
    #   exhausted        — counted once per criterion that ran out of attempts
    # mode: reasoned | fast — the box mode the attempt ran under
    #   (config.BOX_MODES; a criterion's options.boxes.mode, unset = reasoned).
    #   A Prometheus label, separate from the request field.
    ["outcome", "mode"],
)
