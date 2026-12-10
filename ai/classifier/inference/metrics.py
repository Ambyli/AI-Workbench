"""classifier_llm_* metrics (calls, latency, call seconds, token counters, readout_incomplete) and
_record_usage.
"""

from __future__ import annotations

from prometheus_client import Counter, Histogram

llm_calls_total = Counter(
    "classifier_llm_calls_total",
    "Total LLM API calls by status and model (registry id)",
    ["status", "model"],  # status: success | retry | failed
)
llm_latency = Histogram(
    "classifier_llm_latency_seconds",
    "LLM API call latency in seconds",
)

# Per-request breakdown by call kind. Kept beside the unlabelled histogram
# above rather than relabelling it, so an existing query on
# classifier_llm_latency_seconds keeps meaning what it meant. The label values
# are the fixed set in inference.naming.CALL_KINDS — never a criterion name.
_CALL_SECONDS_BUCKETS = (0.5, 1, 2, 5, 10, 20, 30, 45, 60, 90, 120, 180, 240, 300, 600)
llm_call_seconds = Histogram(
    "classifier_llm_call_seconds",
    "Model HTTP request duration in seconds, by call kind, outcome and model "
    "(ok = a 2xx response, error = transport failure, timeout or non-2xx). "
    "One observation per request, so a parse retry is a second observation.",
    ["kind", "outcome", "model"],
    buckets=_CALL_SECONDS_BUCKETS,
)
llm_prompt_tokens = Counter(
    "classifier_llm_prompt_tokens_total",
    "Prompt tokens reported in model responses (usage.prompt_tokens), by call kind and model",
    ["kind", "model"],
)
llm_cached_prompt_tokens = Counter(
    "classifier_llm_cached_prompt_tokens_total",
    "Prompt tokens served from the server's prefix cache "
    "(usage.prompt_tokens_details.cached_tokens; needs --enable-prompt-tokens-details), "
    "by call kind and model",
    ["kind", "model"],
)
llm_completion_tokens = Counter(
    "classifier_llm_completion_tokens_total",
    "Completion tokens reported in model responses (usage.completion_tokens, "
    "reasoning included), by call kind and model",
    ["kind", "model"],
)
llm_reasoning_tokens = Counter(
    "classifier_llm_reasoning_tokens_total",
    "Reasoning tokens reported in model responses "
    "(usage.completion_tokens_details.reasoning_tokens; a subset of completion tokens), "
    "by call kind and model",
    ["kind", "model"],
)
# A one-token readout (inference.reading.call_readout) that answered but could not be believed:
# reason `coverage` — under fast.min_coverage of the answer position's
# probability fell on the labels (or the response carried no logprobs);
# `cap` — labels missing from the top_logprobs list could hold
# fast.max_unseen_mass or more (ReadoutCapped). A rating, hits or label
# readout (kind fast) fails its unit in mode fast and escalates it in mode
# adaptive; a box-loop verify readout (kind fast_verify, options.boxes.mode
# "fast") rejects its attempt — never the unit (llm/boxes.py).
readout_incomplete = Counter(
    "classifier_readout_incomplete_total",
    "One-token readouts refused after the model answered, by model, call kind and "
    "reason (coverage | cap): a rating, hits or label readout fails its unit (mode fast) "
    "or escalates it (mode adaptive); a box-loop verify readout (kind fast_verify) "
    "rejects its attempt",
    ["model", "kind", "reason"],
)


def _record_usage(kind: str, model: str, counts: dict[str, int | None]) -> None:
    """Add one response's token counts to the per-kind, per-model counters."""
    for key, counter in (
        ("prompt", llm_prompt_tokens),
        ("cached", llm_cached_prompt_tokens),
        ("completion", llm_completion_tokens),
        ("reasoning", llm_reasoning_tokens),
    ):
        if counts[key] is not None:
            counter.labels(kind=kind, model=model).inc(counts[key])
