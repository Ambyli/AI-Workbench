"""classifier_llm_usage_write_errors_total."""

from __future__ import annotations

from prometheus_client import Counter

# Model usage records (usage.ledger): a row that could not be written. The
# model call it describes is unaffected — accounting never fails a call — so
# this counter is the only sign that GET /jobs/{id}/usage is missing calls.
llm_usage_write_errors = Counter(
    "classifier_llm_usage_write_errors_total",
    "Vision-model calls whose llm_calls usage row could not be written "
    "(the call itself is unaffected)",
)
