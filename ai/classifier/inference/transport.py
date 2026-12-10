"""The per-event-loop httpx pool (_clients, _client, aclose), the call target var, _send (THE test
seam) and _post (slot, metrics, log line, usage row). _send and _post stay in one module.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from contextvars import ContextVar
from typing import Optional

import httpx
from common.chat import completion
from common.jobs import progress

from inference import metrics as inference_metrics
from inference import naming as inference_naming
from models import registry as models_registry
from models.runtime import ModelSpec
from service.log import logger
from service.settings import HTTP_CONNECT_TIMEOUT
from usage import attribution, ledger

# One pooled client per event loop, so a model call reuses a kept-alive
# connection instead of opening a new one. Per loop because an AsyncClient's
# connections belong to the loop that opened them; in the container there is
# exactly one, while the tests run several. Weak keys: a finished loop drops
# its client with it. The timeout is per REQUEST (the model's own
# ``timeout_s``), so the client carries none of its own.
_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = (
    weakref.WeakKeyDictionary()
)

# The model the request ``_send`` is about to make is addressed to — set by
# ``_post`` around exactly one ``_send`` call (see the inference README's § From
# llm/client.py).
_target: ContextVar[Optional[ModelSpec]] = ContextVar("classifier_llm_target", default=None)


def _client() -> httpx.AsyncClient:
    """This event loop's shared client, created on first use."""
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient()
        _clients[loop] = client
    return client


async def aclose() -> None:
    """Close this event loop's shared client. Called on app shutdown."""
    client = _clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()


async def _send(prompt: dict) -> dict:
    """The bare HTTP request: POST one chat completion, return the JSON body.

    Never called directly — only through ``_post``, which holds the model's
    limit and sets ``_target`` to the model the request is for: its URL, its
    headers (the API key, if any) and its per-request timeout come from
    there (the registry default if nothing set it). Tests replace THIS
    function to script the model with the limit in play.

    Raises:
        httpx.HTTPError: Transport failures and non-2xx statuses.
    """
    spec = models_registry.spec_or_default(_target.get())
    t0 = time.monotonic()
    response = await _client().post(
        spec.url,
        json=prompt,
        headers=spec.headers(),
        timeout=httpx.Timeout(spec.timeout_s, connect=HTTP_CONNECT_TIMEOUT),
    )
    response.raise_for_status()
    data = response.json()
    inference_metrics.llm_latency.observe(time.monotonic() - t0)
    return data


async def _post(
    prompt: dict, *, label: str = "", attempt: int = 1, model: Optional[ModelSpec] = None,
    slots: int = 1,
) -> dict:
    """One model request holding a slot of ITS model's limit for exactly its
    duration (``slots`` of them for a request the server runs as several
    sequences — a sampling score call with ``n``; ``ConcurrencyLimit.hold``
    takes them all at once, so two such calls never deadlock on half each).

    Parsing and retry decisions happen outside the slot, so a slow parse
    never holds a place another job's call could use. The slot is the
    model's own (``spec.limit``, models.yaml ``max_concurrent``): a slow CPU
    model backs its own callers up, never the GPU model's.

    Every request — each retry included — is timed into
    ``classifier_llm_call_seconds{kind, outcome, model}``, its ``usage`` is
    added to the per-kind, per-model token counters, and one INFO line
    records the job, the model, the kind, the label, the seconds and the four
    token counts. The timer runs inside the slot, so it measures the model,
    not the wait for a slot.

    Every request — ok or error — is also written as one ``llm_calls`` row
    (``usage.ledger.record_call``), attributed to its job and unit from the
    context vars ``usage.attribution`` holds, with the registry id (``model_id``)
    and the URL actually posted to (``api_url``). The write happens after the
    slot is released, so the database insert never holds a model slot, and it
    never raises: a failed accounting write cannot fail the call. A failed
    request is recorded (``http_status`` for a non-2xx, the exception as
    ``error``) and then re-raised unchanged.

    Args:
        prompt:  The chat-completion request body (built for ``model``).
        label:   The caller's label; its kind (``inference.naming.call_kind``) labels the
                 metrics, the label itself only reaches the log line.
        attempt: 1-based attempt number, for the log line.
        model:   The registry entry to send it to; None = the default.
    """
    spec = models_registry.spec_or_default(model)
    kind = inference_naming.call_kind(label)
    failure: Exception | None = None
    data = None
    async with spec.limit.hold(slots):
        started_at = progress.now_iso()
        t0 = time.monotonic()
        token = _target.set(spec)
        try:
            data = await _send(prompt)
        except Exception as exc:
            # Kept, not raised here: the usage row is written below, AFTER
            # the slot is released, and then the failure is re-raised. A
            # cancellation (BaseException) is not caught and records nothing.
            failure = exc
        finally:
            _target.reset(token)
        elapsed = time.monotonic() - t0
    job_id = attribution.job_id_var.get() or "-"
    if failure is not None:
        inference_metrics.llm_call_seconds.labels(
            kind=kind, outcome="error", model=spec.id,
        ).observe(elapsed)
        logger.info(
            "llm call job=%s model=%s kind=%s label=%s attempt=%d %.2fs outcome=error",
            job_id, spec.id, kind, label, attempt, elapsed,
        )
        await ledger.record_call(
            label=label, kind=kind, attempt=attempt, prompt=prompt, data=None,
            error=failure, seconds=elapsed, started_at=started_at,
            counts=completion.usage_counts(None), model_id=spec.id, api_url=spec.url,
        )
        raise failure
    inference_metrics.llm_call_seconds.labels(
        kind=kind, outcome="ok", model=spec.id,
    ).observe(elapsed)
    counts = completion.usage_counts(data)
    inference_metrics._record_usage(kind, spec.id, counts)
    logger.info(
        "llm call job=%s model=%s kind=%s label=%s attempt=%d %.2fs prompt=%s cached=%s "
        "completion=%s reasoning=%s",
        job_id, spec.id, kind, label, attempt, elapsed,
        counts["prompt"], counts["cached"], counts["completion"], counts["reasoning"],
    )
    await ledger.record_call(
        label=label, kind=kind, attempt=attempt, prompt=prompt, data=data,
        error=None, seconds=elapsed, started_at=started_at, counts=counts,
        model_id=spec.id, api_url=spec.url,
    )
    return data
