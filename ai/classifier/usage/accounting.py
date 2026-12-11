"""A row from a response: build_row (its token counts read with
common.chat.completion.usage_counts).
"""

from __future__ import annotations

from typing import Any, Optional

import httpx
from common.chat import completion
from common.correlation.context import request_id_var

from usage import attribution
from usage.settings import LLM_CALL_ERROR_MAX_CHARS


def build_row(
    *,
    label: str,
    kind: str,
    attempt: int,
    prompt: Any,
    data: Any,
    error: Optional[BaseException],
    seconds: float,
    started_at: str,
    counts: dict[str, Optional[int]],
    model_id: Optional[str] = None,
    api_url: Optional[str] = None,
) -> dict[str, Any]:
    """The ``llm_calls`` row for one request, attributed from the context vars.

    Args:
        label / kind / attempt: As ``_post`` has them.
        prompt:     The request body (``model``, ``max_tokens`` are read).
        data:       The response body, or None when the request failed.
        error:      The exception the request raised, or None.
        seconds:    Time inside the slot — the model, not the wait for one.
        started_at: When the request went out (``common.jobs.progress.now_iso``).
        counts:     ``common.chat.completion.usage_counts(data)``.
        model_id:   The registry id the request was addressed to.
        api_url:    The URL it was actually posted to.

    ``request_id`` is the correlation id of the HTTP request that queued the
    job (``handle_job`` restores it into ``common.correlation.context.request_id_var``);
    NULL outside one. ``usage`` is the response's ``usage`` object as a dict
    (stored as JSONB), or None.
    """
    unit = attribution.unit_var.get() or {}
    body = prompt if isinstance(prompt, dict) else {}
    response = data if isinstance(data, dict) else {}
    usage = response.get("usage")

    finish_reason = None
    choices = response.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        reason = choices[0].get("finish_reason")
        finish_reason = reason if isinstance(reason, str) else None

    http_status = None
    error_text = None
    if error is not None:
        if isinstance(error, httpx.HTTPStatusError):
            http_status = error.response.status_code
        # A short error string: the class and the message, never a traceback.
        error_text = f"{type(error).__name__}: {error}"[:LLM_CALL_ERROR_MAX_CHARS]

    request_id = request_id_var.get()
    max_tokens = body.get("max_tokens", body.get("max_completion_tokens"))
    model_reported = response.get("model")
    return {
        "job_id": attribution.job_id_var.get(),
        "job_type": attribution.job_type_var.get(),
        "request_id": request_id if request_id and request_id != "-" else None,
        "started_at": started_at,
        "label": label,
        "kind": kind,
        "criterion": unit.get("criterion"),
        "item": unit.get("item"),
        "document": unit.get("document"),
        "attempt": attempt,
        "model_requested": body.get("model") if isinstance(body.get("model"), str) else None,
        "model_reported": model_reported if isinstance(model_reported, str) else None,
        "api_url": api_url,
        "max_tokens": completion.count(max_tokens),
        "outcome": "error" if error is not None else "ok",
        "http_status": http_status,
        "error": error_text,
        "finish_reason": finish_reason,
        "seconds": round(float(seconds), 6),
        "prompt_tokens": counts.get("prompt"),
        "cached_tokens": counts.get("cached"),
        "completion_tokens": counts.get("completion"),
        "reasoning_tokens": counts.get("reasoning"),
        "total_tokens": completion.count(usage.get("total_tokens")) if isinstance(usage, dict) else None,
        "usage": usage if isinstance(usage, dict) else None,
        "model_id": model_id,
    }
