"""A finished job's usage totals added to its result."""

from __future__ import annotations

from typing import Any

from service.log import logger
from usage import ledger


async def _with_usage(job_id: str, result: Any) -> Any:
    """Put the job's model-usage totals into its result as ``usage``.

    The same numbers ``GET /jobs/{id}/usage`` reports as ``totals`` (calls,
    errors, seconds, the five token totals, the models), plus ``usage_url``
    for the per-call rows — read from the ``llm_calls`` rows this job's calls
    have just written, so the result and the endpoint can never disagree. A
    failed job has no result; its usage is still at the URL.

    Never raises: a usage read that fails leaves the result without the block
    rather than failing a job whose actual work succeeded.
    """
    if not isinstance(result, dict):
        return result
    try:
        result["usage"] = await ledger.usage_store.job_usage(job_id)
    except Exception as exc:  # noqa: BLE001 — accounting never fails a job
        logger.warning("queue: could not read model usage for job %s: %s", job_id, exc)
    return result
