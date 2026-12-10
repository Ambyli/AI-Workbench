"""A hits answer's readout — ``call_hits_readout`` and its two helpers: the part of the model
client that is not in the ``inference`` package.

The rest of the client is the ``inference`` package: the per-event-loop transport and THE test
seam (``inference.transport``: ``aclose``, ``_send``, ``_post``), the call labels and kinds
(``inference.naming``), the JSON calls (``inference.calling``: ``call_model``,
``call_model_json``), the one-token readout and the written answer (``inference.reading``:
``call_readout``, ``call_written``), confidence measured on the wire (``inference.measurement``),
the call metrics (``inference.metrics``) and the exceptions (``inference.exceptions``). This
module's former overview of all of them is the inference README's § From llm/client.py.

    call_hits_readout()       — a hits answer's readout: the first readout
                               (one digit, or the number written out —
                               ``common.logprobs.number_step``), then — on
                               the number path — one prefilled CONTINUATION
                               readout per open digit branch (call kind
                               ``resolve``, largest mass first, at most
                               ``fast.prefill.max_calls``, never retried),
                               then the cap check once, on the closed tree.
                               Every request goes through the readout's
                               request path (``inference.reading``: one
                               ``inference.transport._post`` each).

Process flow position: ``analysis.llm_eval`` calls it for a hits answer's readout, looked up on
this module at call time (``bin/confidence_calibration.py`` rebinds it to capture the readouts).
"""

from typing import Any, Optional

from common.chat import completion
from common.logprobs import (
    NumberReadout,
    NumberTree,
    number_step,
    resolve_path,
)

from config import (
    FAST_CODES_EXTRA_TOKENS,
    HITS_CAP_ENV,
    HITS_CAP_KNOBS,
    HITS_CAP_PART_SEP,
    HITS_CAP_PARTS,
    HITS_CAP_SUMMARY,
    HITS_DIGIT_TOP,
    HITS_READOUT_INCOMPLETE,
    HITS_READOUT_MAX_DIGITS,
    HITS_READOUT_RESOLVED_OUTSIDE,
    HITS_READOUT_RUN_PAST,
)
from inference import metrics as inference_metrics
from inference import naming as inference_naming
from inference import reading as inference_reading
from inference.exceptions import LLMCallError, ReadoutCapped, ReadoutIncomplete
from models import registry as models_registry
from models.runtime import ModelSpec
from service.log import logger
from units.settings import DETAIL_FLOAT_DECIMALS


# ---------------------------------------------------------------------------
# A hits answer's readout (options.mode "fast")
# ---------------------------------------------------------------------------


def _number_step(data: dict, spec: ModelSpec, scheme: Any, branch: Any = None) -> Any:
    """One stream of a hits readout read (``common.logprobs.number_step``), the logprob payload
    dropped once read; None for a stream that carries no number to read."""
    cfg = spec.confidence.logprobs
    prefill = spec.fast.prefill
    try:
        entries = resolve_path(data, cfg.entries_path)
        if scheme.kind == "digit":
            return number_step(entries, cap=HITS_DIGIT_TOP, max_digits=1, single_digit=True,
                               top_key=cfg.top_key)
        return number_step(entries, cap=scheme.cap, max_digits=HITS_READOUT_MAX_DIGITS, branch=branch,
                           end_tokens=tuple(prefill.end_tokens) if prefill is not None else (),
                           top_key=cfg.top_key)
    except Exception as exc:  # noqa: BLE001 — a garbled stream is a stream with nothing read
        logger.warning("call_hits_readout: could not read the entries: %s", exc)
        return None
    finally:
        completion.drop_logprobs(data)


def _hits_cap_summary(readout: NumberReadout, fast: Any, calls: int) -> str:
    """``config.HITS_CAP_SUMMARY``: the closed readout's ``unseen_bound`` told part by part
    (``config.HITS_CAP_PARTS``, in that order, a part with no mass at the stored precision left
    out) — sendable branches no continuation read, branches written after whitespace, counts
    past the readout's digits (the ceiling), a one-digit run-past, unlisted digits — so each
    names only what can move it."""
    sendable = sum(u.mass for u in readout.unresolved if u.text is not None and u.sendable)
    unsendable = sum(u.mass for u in readout.unresolved if u.text is not None and not u.sendable)
    ceiling = sum(u.mass for u in readout.unresolved if u.text is None)
    prefill = fast.prefill
    masses = {
        "unfollowed": sendable, "unsendable": unsendable, "ceiling": ceiling,
        "run_past": readout.run_past, "unlisted": readout.unlisted_bound,
    }
    fill = {
        "unfollowed": {"calls": calls, "max_calls": getattr(prefill, "max_calls", None),
                       "min_mass": getattr(prefill, "min_mass", None)},
        "ceiling": {"ceiling": 10 ** HITS_READOUT_MAX_DIGITS, "digits": HITS_READOUT_MAX_DIGITS,
                    "env": HITS_CAP_ENV},
        "unlisted": {"top_logprobs": fast.top_logprobs},
    }
    parts = [
        HITS_CAP_PARTS[key].format(mass=round(mass, DETAIL_FLOAT_DECIMALS), **fill.get(key, {}))
        for key, mass in masses.items() if round(mass, DETAIL_FLOAT_DECIMALS) > 0
    ]
    return HITS_CAP_SUMMARY.format(parts=HITS_CAP_PART_SEP.join(parts), cap=fast.max_unseen_mass)


async def call_hits_readout(
    prompt: dict, scheme: Any, *, label: str = "", model: Optional[ModelSpec] = None,
) -> NumberReadout:
    """A hits answer's readout (ZT-603 phase 3b; API.md § Answers, Hits): ``prompt`` is the first
    readout's body (``build_llm_prompt(style="fast", answer=<hits>, scheme=…)``), ``scheme`` its
    ``llm.answers.HitsScheme``, ``label`` ``fast/<name>``.

      1. The first readout, through ``inference.reading``'s request path (one ``_post``, never
         retried), read with ``common.logprobs.number_step``: one digit (``scheme.kind`` digit —
         the first digit IS the answer, "9" = 9 or more; a run past the digit is outside
         coverage and counted as ``run_past``) or the number (``cap`` = the scheme's ``C``; the
         ceiling ``10 ** HITS_READOUT_MAX_DIGITS``). Its COVERAGE is checked here — an answer
         that is not a number at all is incomplete (``ReadoutIncomplete``).
      2. The number path only: while ``tree.open(fast.prefill.min_mass)`` holds a RESOLVABLE
         branch and fewer than ``fast.prefill.max_calls`` continuations were posted, ONE
         continuation for the branch with the most mass — ``ModelSpec.prefill_body``: the same
         messages plus the branch's EXACT text as the final assistant message, label
         ``resolve/<name>#<k>`` (call kind ``resolve``), ``max_tokens`` the digits left + 2 ×
         ``FAST_CODES_EXTRA_TOKENS`` — read with ``branch=`` and folded in (``tree.extend``). A
         continuation that fails (HTTP, unreadable, nothing read) is never retried: its branch
         stays open (``tree.give_up``) and the cap decides. Sequential, so the order is
         deterministic.
      3. ``tree.close()``, then the coverage AGAIN — a continuation's mass outside coverage (the
         ``,`` of ``1,200`` after its branch) lowers the closed tree's, so the outcome never
         depends on which digit the first readout happened to write (``ReadoutIncomplete``,
         ``HITS_READOUT_RESOLVED_OUTSIDE``) — then the probability cap once: ``unseen_bound``
         (unresolved branches and the ceiling, unlisted digits, a one-digit run-past) at or over
         ``fast.max_unseen_mass`` is ``ReadoutCapped`` (``config.HITS_CAP_SUMMARY``, each part
         of the bound named with what moves it — :func:`_hits_cap_summary` — + ``HITS_CAP_KNOBS``).

    Returns the closed ``common.logprobs.NumberReadout``. Counted like
    ``inference.reading.call_readout``
    (``classifier_readout_incomplete_total{model, kind=fast, reason}``).

    Raises:
        ReadoutIncomplete / ReadoutCapped: As above.
        LLMCallError: The FIRST readout's request failed, or the model has no ``fast:`` block.
        ValueError: The number path on a model without ``fast.prefill`` (the scheme was chosen
            for another registry).
    """
    spec = models_registry._spec(model)
    if spec.fast is None:
        raise LLMCallError(f"model {spec.id!r} has no fast block in models.yaml")
    fast = spec.fast
    prefill = fast.prefill
    if scheme.kind == "number" and prefill is None:
        raise ValueError(f"model {spec.id!r} has no fast.prefill block: the number path cannot resolve")
    kind = inference_naming.call_kind(label)
    name = label.split("/", 1)[1] if "/" in label else label
    data = await inference_reading._readout_data(prompt, label=label, spec=spec)
    step = _number_step(data, spec, scheme)
    inference_metrics.llm_calls_total.labels(status="success", model=spec.id).inc()
    if step is None:
        inference_metrics.readout_incomplete.labels(
            model=spec.id, kind=kind, reason="coverage",
        ).inc()
        summary = (
            f"readout incomplete: the response carried no number to read at "
            f"{spec.confidence.logprobs.entries_path} (models.yaml confidence.logprobs.entries_path)"
        )
        raise ReadoutIncomplete(summary, summary=summary)
    tree = NumberTree.start(step)
    first = tree.close()
    if first.coverage < fast.min_coverage:
        inference_metrics.readout_incomplete.labels(
            model=spec.id, kind=kind, reason="coverage",
        ).inc()
        summary = HITS_READOUT_INCOMPLETE.format(
            coverage=inference_reading._beside(first.coverage, fast.min_coverage, below=True),
            min_coverage=fast.min_coverage, first=first.first_token,
            why=HITS_READOUT_RUN_PAST if scheme.kind == "digit" else "")
        raise ReadoutIncomplete(summary, summary=summary, readout=first)
    calls = 0
    if scheme.kind == "number":
        while calls < prefill.max_calls:
            open_ = tree.open(prefill.min_mass)
            if not open_:
                break
            branch = open_[0]
            calls += 1
            body = spec.prefill_body(
                prompt["messages"], branch.text,
                max_tokens=HITS_READOUT_MAX_DIGITS - len(branch.digits) + 2 * FAST_CODES_EXTRA_TOKENS)
            body_label = f"resolve/{name}#{calls}"
            try:
                cont = await inference_reading._readout_data(body, label=body_label, spec=spec)
            except LLMCallError as exc:
                logger.warning("call_hits_readout(%s): continuation failed, branch %r left open: %s",
                               body_label, branch.text, exc)
                tree = tree.give_up(branch)
                continue
            got = _number_step(cont, spec, scheme, branch=branch)
            inference_metrics.llm_calls_total.labels(status="success", model=spec.id).inc()
            if got is None:
                tree = tree.give_up(branch)
                continue
            tree = tree.extend(branch, got)
    readout = tree.close()
    if readout.coverage < fast.min_coverage:
        inference_metrics.readout_incomplete.labels(
            model=spec.id, kind=kind, reason="coverage",
        ).inc()
        summary = HITS_READOUT_INCOMPLETE.format(
            coverage=inference_reading._beside(readout.coverage, fast.min_coverage, below=True),
            min_coverage=fast.min_coverage, first=readout.first_token,
            why=HITS_READOUT_RESOLVED_OUTSIDE.format(calls=calls))
        raise ReadoutIncomplete(summary, summary=summary, readout=readout)
    if readout.unseen_bound >= fast.max_unseen_mass:
        inference_metrics.readout_incomplete.labels(model=spec.id, kind=kind, reason="cap").inc()
        summary = _hits_cap_summary(readout, fast, calls)
        raise ReadoutCapped(f"{summary}; {HITS_CAP_KNOBS}", summary=f"{summary}; {HITS_CAP_KNOBS}",
                            readout=readout)
    logger.debug(
        "call_hits_readout(%s): %s path, %d continuation(s), coverage=%.3f unseen_bound=%.4f",
        label, scheme.kind, calls, readout.coverage, readout.unseen_bound,
    )
    return readout
