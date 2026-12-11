"""call_model (a JSON answer, parse retries, measured) and call_model_json (None on failure), and
the retry loop both run (_with_retries: the failure mode is a flag).
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable, Optional

import httpx
from common.chat import completion

from inference import metrics as inference_metrics
from inference import naming as inference_naming
from inference import transport
from inference.exceptions import AnswerUnparsed, LLMCallError
from inference.measurement import _SCORING_KINDS, _measure, _post_repeat
from inference.settings import MAX_LLM_RETRIES
from models import registry as models_registry
from models.runtime import ModelSpec
from service.log import logger


async def call_model(
    prompt: dict, *, label: str = "", validator=None, model: Optional[ModelSpec] = None,
) -> dict:
    """The scoring call: the parsed JSON answer, or ``LLMCallError``.

    Parse failures (including an empty ``content``) retry up to
    MAX_LLM_RETRIES with the same prompt. HTTP errors and a response that is
    not a chat completion are not retried — retrying a dead server is
    pointless.

    Args:
        prompt: The dict produced by ``llm.prompts.build_llm_prompt``.
        label:     What this call is for: the log lines, and — through
                   :func:`call_kind` — the kind its metrics are labelled by.
                   Start it with ``score/``, ``escalate/`` (an adaptive
                   criterion's escalation) or ``reference/...`` (see
                   ``inference.naming._KIND_PREFIXES``).
        validator: Optional ``parsed -> answer`` function. A ``ValueError``
                   from it counts as a parse failure and retries, so "valid
                   JSON but no score in it" gets the same budget as "not
                   JSON at all". Its return value is what this returns.
        model:     The registry entry the prompt was built for (None = the
                   default) — where it is sent, and under whose limit.

    Returns:
        The model's JSON object, or ``validator``'s result for it. For a
        ``score/`` or ``escalate/`` call to an entry whose
        ``confidence.method`` measures something, a dict result also carries
        the private keys
        ``llm.confidence`` reads (``_score_dist``, ``_samples``,
        ``_confidence_note``) — see :func:`inference.measurement._measure`.

    Raises:
        LLMCallError: The call failed; the message says why.
    """
    spec = models_registry.spec_or_default(model)
    conf = spec.confidence
    # Only a SCORING call is measured (kind score, or escalate — the same
    # score body, ModelSpec.body's rule for the confidence request keys); box
    # / select / describe calls are sent and read exactly as before.
    measure = (
        conf.method
        if conf.method != "stated" and inference_naming.call_kind(label) in _SCORING_KINDS
        else None
    )
    repeat = measure == "sampling" and conf.sampling.via == "repeat"
    slots = conf.slots if measure == "sampling" else 1
    logger.debug(
        "call_model(%s): posting to %s model=%s (max_retries=%d, confidence=%s)",
        label, spec.id, spec.served_name, MAX_LLM_RETRIES, measure or "stated",
    )

    async def attempt(n: int):
        if repeat:
            responses = await _post_repeat(
                prompt, label=label, attempt=n, model=spec, n=conf.sampling.n,
            )
        else:
            responses = [
                await transport._post(prompt, label=label, attempt=n, model=spec, slots=slots)
            ]
        return _measure(responses, validator, measure, spec)

    return await _with_retries("call_model", label, spec, attempt, strict=True)


async def call_model_json(
    prompt: dict, *, label: str = "", model: Optional[ModelSpec] = None,
) -> dict | None:
    """POST a prompt and return the parsed JSON object, or None.

    The difference from :func:`call_model` is the failure mode, and it is the
    whole reason this exists separately: a broken LOCALISATION call must
    produce nothing at all, because the score it is annotating is already
    correct and must not move. So: ``None``, which the enforcement loop
    records as a failed attempt and carries on from.

    HTTP errors are not retried (a dead server stays dead) and are not raised
    either — the loop has to survive them. Parse failures get the same
    MAX_LLM_RETRIES budget the scoring call has.

    Args:
        prompt: A dict from build_bbox_prompt / build_verify_prompt.
        label:  What this call was for: the log lines, and the metric kind
                (``bbox/`` -> ask, ``refine/``, ``verify/``; the fast loop's
                ``bbox_fast/`` -> fast_ask, ``refine_fast/`` -> fast_refine).
        model:  The registry entry the prompt was built for (None = default).

    Returns:
        The parsed JSON object, or None when every attempt failed.
    """
    spec = models_registry.spec_or_default(model)

    async def attempt(n: int):
        return completion.parse_content(
            await transport._post(prompt, label=label, attempt=n, model=spec)
        )

    return await _with_retries("call_model_json", label, spec, attempt, strict=False)


async def _with_retries(
    name: str, label: str, spec: ModelSpec, attempt: Callable[[int], Awaitable[Any]], *,
    strict: bool,
) -> Any:
    """The retry loop :func:`call_model` and :func:`call_model_json` share: ``attempt(n)`` posts
    the n-th try (1-based) and reads its answer. A parse failure (``JSONDecodeError`` /
    ``ValueError`` — a validator's included) is retried up to ``MAX_LLM_RETRIES``; an HTTP error or
    a response that is not a chat completion (``KeyError`` / ``IndexError``) is not. Each try counts
    ``llm_calls_total`` (success / retry / failed) and logs as ``name(label)``: ``name`` (a code
    constant) is written into the format string and ``label`` is an argument, as when each
    function wrote its own lines — a handler that redacts a record's arguments
    (bin/confidence_calibration.py's) still prints which function failed.

    ``strict`` is the failure mode: True (the scoring call) logs an HTTP / shape failure as an
    error and raises ``LLMCallError``, and after the last parse failure raises ``AnswerUnparsed``;
    False (a localisation call, which must never fail the score it annotates) logs a warning and
    returns None, and None after the last parse failure.
    """
    last_exc: Exception | None = None
    for n in range(1, MAX_LLM_RETRIES + 1):
        try:
            result = await attempt(n)
            inference_metrics.llm_calls_total.labels(status="success", model=spec.id).inc()
            return result
        except httpx.HTTPError as exc:
            inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
            if not strict:
                logger.warning(f"{name}(%s): HTTP error: %s", label, exc)
                return None
            logger.error(f"{name}(%s): HTTP error: %s", label, exc)
            raise LLMCallError(f"model {spec.id!r} call failed: {exc}") from exc
        except (KeyError, IndexError) as exc:
            inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
            if not strict:
                logger.warning(f"{name}(%s): unexpected response shape: %s", label, exc)
                return None
            logger.error(f"{name}(%s): unexpected response shape: %s", label, exc)
            raise LLMCallError(f"unexpected response from model {spec.id!r}: {exc!r}") from exc
        except (json.JSONDecodeError, ValueError) as exc:
            inference_metrics.llm_calls_total.labels(status="retry", model=spec.id).inc()
            logger.warning(
                f"{name}(%s): parse failure on attempt %d/%d: %s", label, n, MAX_LLM_RETRIES, exc,
            )
            last_exc = exc

    inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
    logger.error(f"{name}(%s): all %d attempts failed", label, MAX_LLM_RETRIES)
    if not strict:
        return None
    raise AnswerUnparsed(
        f"model {spec.id!r}'s answer could not be parsed after {MAX_LLM_RETRIES} "
        f"attempts: {last_exc}"
    )
