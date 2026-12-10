"""The one-token readout transport (call_readout, posted once, never retried; a hits answer's
readout is llm.client.call_hits_readout, which its callers call directly) and the greedy written
answer (call_written, Written), with their request and refusal helpers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import httpx
from common.chat import completion
from common.logprobs import (
    CodeReadout,
    OptionReadout,
    code_distribution,
    option_distribution,
    resolve_path,
    written_tokens,
)

from inference import metrics as inference_metrics
from inference import naming as inference_naming
from inference import transport
from inference.exceptions import LLMCallError, ReadoutCapped, ReadoutIncomplete
from inference.wording import CODES_CAP_KNOBS, CODES_CAP_SUMMARY
from models import registry as models_registry
from models.runtime import ModelSpec
from service.log import logger
from units.settings import DETAIL_FLOAT_DECIMALS


def _beside(value: float, threshold: float, *, below: bool) -> str:
    """``value`` printed with the fewest decimals (2 to 6) that keep it on
    the side of ``threshold`` the check found it on — strictly under it
    (``below``), else over it or equal to it — so a refusal message never
    reads "coverage 0.50 < 0.5" or "0.02 (fast.max_unseen_mass 0.02)" for a
    value a hair across the line."""
    for digits in range(2, 7):
        text = f"{value:.{digits}f}"
        shown = float(text)
        if (shown < threshold) if below else (shown > threshold or value == threshold):
            return text
    return repr(value)


async def _readout_data(prompt: dict, *, label: str, spec: ModelSpec) -> dict:
    """A readout's request (``call_readout``'s, ``call_hits_readout``'s first readout and each
    continuation, and ``call_written``'s greedy answer): ONE ``_post``, never retried; the
    response checked to be a chat completion.

    Raises:
        LLMCallError: An HTTP failure (a 4xx about logprobs named — "the server refused
            top_logprobs K"), a body that is not JSON, or no choices; counted
            ``llm_calls_total{status="failed"}``.
    """
    fast = spec.fast
    try:
        data = await transport._post(prompt, label=label, attempt=1, model=spec)
    except httpx.HTTPError as exc:
        inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
        logger.error("call_readout(%s): HTTP error: %s", label, exc)
        if completion.refused_top_logprobs(exc):
            raise LLMCallError(
                f"the server refused top_logprobs {fast.top_logprobs} — its --max-logprobs is "
                "lower: raise it (ai/vllm) or lower models.yaml fast.top_logprobs "
                f"(model {spec.id!r})"
            ) from exc
        raise LLMCallError(f"model {spec.id!r} call failed: {exc}") from exc
    except (ValueError, KeyError) as exc:
        # A 2xx whose body is not JSON (a proxy's HTML page, a truncated
        # body: `_send`'s response.json() raises JSONDecodeError, a
        # ValueError). Named here rather than left a bare parse error, and
        # still not retried. ReadoutIncomplete is not a ValueError, and
        # `_post` never raises it.
        inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
        logger.error("call_readout(%s): unreadable response: %s", label, exc)
        what = "not JSON" if isinstance(exc, json.JSONDecodeError) else "unreadable"
        raise LLMCallError(f"unexpected response from model {spec.id!r}: {what} ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("choices"), list) or not data["choices"]:
        inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
        raise LLMCallError(f"unexpected response from model {spec.id!r}: no choices")
    return data


async def call_readout(
    prompt: dict, *, labels: tuple[str, ...] = (), label: str = "", model: Optional[ModelSpec] = None,
    codes: Optional[tuple[int, int]] = None,
) -> OptionReadout | CodeReadout:
    """A ONE-TOKEN readout: post ``prompt`` (built by ``ModelSpec.fast_body``)
    ONCE and read the answer position's distribution over ``labels``.

    With ``codes=(lo, hi)`` (a label answer over more labels than the
    entry's label_cap — ``llm.answers.ReadoutScheme``) the answer is a
    number code written over a few tokens, read with
    ``common.logprobs.code_distribution`` (``labels`` must be the codes
    ``lo..hi`` as strings); the same coverage check applies, and the cap's
    message is ``inference.wording.CODES_CAP_SUMMARY`` (unresolved groups + unlisted
    numbers) with ``CODES_CAP_KNOBS`` — more alternatives do not settle a
    number torn between groups.

    Posted exactly once: it never enters :func:`inference.calling.call_model`'s parse-retry
    loop — the same prompt gets the same logits, so a retry could only cost
    a slot. It goes through ``_post`` like every call, so it holds a slot of
    the model's ``max_concurrent``, is timed and token-counted, and is
    written as one ``llm_calls`` row; start ``label`` with ``fast/`` (call
    kind ``fast``; a debiased label answer's reversed readout ``fast_reversed/``,
    kind ``fast`` too). The logprob payload is dropped once read.

    The response is read at the entry's ``confidence.logprobs.entries_path``
    / ``top_key`` (where this provider keeps the entries) with
    ``common.logprobs.option_distribution``, then believed only when:

      * ``coverage`` (the probability on the labels) is at least
        ``fast.min_coverage`` — else :class:`ReadoutIncomplete`;
      * ``unseen_bound`` (an estimate of what labels missing from the top-k
        hold — one spelling each under the smallest listed probability, a
        heuristic rather than a guarantee: ``common.logprobs.options``) is
        under ``fast.max_unseen_mass`` — else :class:`ReadoutCapped`.

    Either refusal is counted in ``classifier_readout_incomplete_total{model,
    kind, reason}``; its message prints the measured value with enough
    decimals to show it on the threshold's far side (:func:`_beside`).

    Raises:
        ReadoutIncomplete / ReadoutCapped: As above.
        LLMCallError: An HTTP failure — a 4xx about logprobs is named ("the
            server refused top_logprobs K — its --max-logprobs is lower") —
            or a response that is not a chat completion (a body that is not
            JSON, no choices); or ``model`` has no ``fast:`` block. Each is
            counted ``llm_calls_total{status="failed"}``, and none is
            retried.
    """
    spec = models_registry._spec(model)
    if spec.fast is None:
        raise LLMCallError(f"model {spec.id!r} has no fast block in models.yaml")
    if codes is not None and tuple(labels) != tuple(str(c) for c in range(codes[0], codes[1] + 1)):
        raise ValueError(f"a codes readout's labels are the codes {codes[0]}-{codes[1]} as strings")
    fast = spec.fast
    kind = inference_naming.call_kind(label)
    cfg = spec.confidence.logprobs
    data = await _readout_data(prompt, label=label, spec=spec)
    try:
        entries = resolve_path(data, cfg.entries_path)
        if codes is not None:
            readout = code_distribution(entries, codes[0], codes[1], top_key=cfg.top_key)
        else:
            readout = option_distribution(entries, labels, top_key=cfg.top_key)
    except Exception as exc:  # noqa: BLE001 — a garbled stream is an incomplete readout
        logger.warning("call_readout(%s): could not read the entries: %s", label, exc)
        readout = None
    finally:
        completion.drop_logprobs(data)
    inference_metrics.llm_calls_total.labels(status="success", model=spec.id).inc()

    if readout is None:
        inference_metrics.readout_incomplete.labels(
            model=spec.id, kind=kind, reason="coverage",
        ).inc()
        summary = (
            f"readout incomplete: the response carried no token probabilities at "
            f"{cfg.entries_path} (models.yaml confidence.logprobs.entries_path)"
        )
        raise ReadoutIncomplete(summary, summary=summary)
    if readout.coverage < fast.min_coverage:
        inference_metrics.readout_incomplete.labels(
            model=spec.id, kind=kind, reason="coverage",
        ).inc()
        coverage = (
            f"readout incomplete: coverage {_beside(readout.coverage, fast.min_coverage, below=True)}"
            f" < {fast.min_coverage} (models.yaml fast.min_coverage"
        )
        summary = f"{coverage}; the model wrote {readout.first_token!r})"
        raise ReadoutIncomplete(summary, summary=summary, readout=readout,
                                service_summary=f"{coverage})")
    if readout.unseen_bound >= fast.max_unseen_mass and codes is not None:
        inference_metrics.readout_incomplete.labels(model=spec.id, kind=kind, reason="cap").inc()
        summary = CODES_CAP_SUMMARY.format(
            n=len(labels), label_cap=fast.label_cap,
            unresolved=round(readout.unresolved_mass, DETAIL_FLOAT_DECIMALS),
            unseen=round(readout.unlisted_bound, DETAIL_FLOAT_DECIMALS),
            cap=fast.max_unseen_mass,
        )
        raise ReadoutCapped(f"{summary}; {CODES_CAP_KNOBS}", summary=f"{summary}; {CODES_CAP_KNOBS}",
                            readout=readout)
    if readout.unseen_bound >= fast.max_unseen_mass:
        inference_metrics.readout_incomplete.labels(model=spec.id, kind=kind, reason="cap").inc()
        bound = _beside(readout.unseen_bound, fast.max_unseen_mass, below=False)
        summary = (
            f"probability cap reached: {readout.n_unseen} of {len(readout.labels)} labels were "
            f"not among the top {fast.top_logprobs} alternatives and could hold up to "
            f"{bound} (fast.max_unseen_mass {fast.max_unseen_mass})"
        )
        knobs = (
            "raise models.yaml fast.top_logprobs together with the server's --max-logprobs"
        )
        raise ReadoutCapped(
            f"{summary} — {knobs}, or use mode 'reasoned'",
            summary=f"{summary}; {knobs}", readout=readout,
        )
    logger.debug(
        "call_readout(%s): %s coverage=%.3f unseen_bound=%.4f", label, readout.best(),
        readout.coverage, readout.unseen_bound,
    )
    return readout


@dataclass(frozen=True)
class Written:
    """A short greedy answer as the model wrote it (:func:`call_written`) — the step's own
    data, nothing read into it.

    Attributes:
        text:          ``choices[0].message.content`` — None when the server sent none (an
                       answer filed under ``reasoning_content`` included).
        finish_reason: ``choices[0].finish_reason`` (``stop``; ``length`` when the answer hit
                       the body's ``max_tokens``), None when absent.
        tokens:        Each generated token and its probability, in the order written, the
                       end token included where the server lists it
                       (``common.logprobs.written_tokens``); None when the response carried
                       no readable logprobs. No product, no aggregate.
    """

    text: Optional[str]
    finish_reason: Optional[str]
    tokens: Optional[tuple[tuple[str, float], ...]]


async def call_written(
    prompt: dict, *, label: str = "", model: Optional[ModelSpec] = None,
) -> Written:
    """A short GREEDY answer written out — the box loop's fast marks (``options.boxes.mode:
    "fast"``, label ``refine_marks_fast/<name>#<n>``, call kind ``fast_refine``) and a value
    answer's fast readout (label ``fast/<name>``, call kind ``fast``): ``prompt``
    is a ``ModelSpec.fast_body`` (greedy, logprobs, reasoning off, ``max_tokens`` a ceiling).

    Posted ONCE through the readout's request path (``_readout_data``) — greedy, so a retry
    would write the same — holding a slot, timed, token-counted and written as one
    ``llm_calls`` row like every call. The entries are read at the entry's
    ``confidence.logprobs.entries_path`` with ``common.logprobs.written_tokens`` and the
    payload is dropped once read. Nothing is parsed here: the caller reads the text
    (``llm.boxes.read_fast_marks``, ``llm.answers.read_written_value``).

    Raises:
        LLMCallError: ``model`` has no ``fast:`` block; an HTTP failure (a 4xx about
            logprobs named, as for a readout); a body that is not JSON or has no choices.
            Counted ``llm_calls_total{status="failed"}``; never retried.
    """
    spec = models_registry._spec(model)
    if spec.fast is None:
        raise LLMCallError(f"model {spec.id!r} has no fast block in models.yaml")
    data = await _readout_data(prompt, label=label, spec=spec)
    choice = data["choices"][0]
    if not isinstance(choice, dict):
        inference_metrics.llm_calls_total.labels(status="failed", model=spec.id).inc()
        raise LLMCallError(f"unexpected response from model {spec.id!r}: its choice is not an object")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    reason = choice.get("finish_reason")
    try:
        tokens = written_tokens(resolve_path(data, spec.confidence.logprobs.entries_path))
    except Exception as exc:  # noqa: BLE001 — a garbled stream is a stream with nothing read
        logger.warning("call_written(%s): could not read the entries: %s", label, exc)
        tokens = None
    finally:
        completion.drop_logprobs(data)
    inference_metrics.llm_calls_total.labels(status="success", model=spec.id).inc()
    written = Written(
        text=content if isinstance(content, str) else None,
        finish_reason=reason if isinstance(reason, str) else None,
        tokens=None if tokens is None else tuple(tokens),
    )
    logger.debug(
        "call_written(%s): finish=%s tokens=%s", label, written.finish_reason,
        None if written.tokens is None else len(written.tokens),
    )
    return written
