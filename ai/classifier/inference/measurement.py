"""Confidence measured inside a scoring call: _SCORING_KINDS, the logprob distribution, repeat
sampling, _measure, and the private answer keys (PRIVATE_KEYS): it writes DIST_KEY / SAMPLES_KEY /
NOTE_KEY (PASS_THROUGH: the three llm.validate carries through) and defines EXACT_SCORE_KEY /
POOLED_CALIBRATED_KEY, which llm.confidence writes.
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional

from common.chat import completion
from common.logprobs import from_samples, int_field_distribution, resolve_path

from inference import transport
from models.runtime import ModelSpec
from scoring.headline import SCORE_KEY
from scoring.settings import SCORE_HI, SCORE_LO
from service.log import logger

# The private keys _measure (below) puts on a scoring answer for llm.confidence. They
# never reach a result: analysis.llm_eval builds the Outcome from named keys.
DIST_KEY = "_score_dist"
SAMPLES_KEY = "_samples"
NOTE_KEY = "_confidence_note"
# A guided `combine: mean` answer (llm.confidence.mean_stated, rule C): the EXACT mean of its
# winning band's scores its stored `score` was rounded from (ZT-603 phase 3b) — the unit's
# point. Its measured distribution is DIST_KEY, the mixture of the calls'
# (confidence.assessment.combined_answer).
EXACT_SCORE_KEY = "_score_exact"
# The same answer's calibrated headline, POOLED (llm.confidence.mean_stated: the winning band's
# support in the calls' calibrated numbers, or None when not every call had one) —
# confidence.assessment.assess reports it as `calibrated` instead of applying the curve again to
# the
# pooled stated number.
POOLED_CALIBRATED_KEY = "_calibrated_pooled"
PRIVATE_KEYS: tuple[str, ...] = (DIST_KEY, SAMPLES_KEY, NOTE_KEY, EXACT_SCORE_KEY,
                                 POOLED_CALIBRATED_KEY)

# The kinds that are SCORING calls (a ModelSpec.body(..., "score") body), so
# inference.calling.call_model measures their confidence per the entry's confidence.method: the
# plain / guided scoring call and an adaptive criterion's escalation. A hits,
# label or value answer's calls (answer, escalate_answer, resolve) are not: no
# logprobs or n ride on their body, they hold one slot and nothing is
# measured.
_SCORING_KINDS: frozenset[str] = frozenset({"score", "escalate"})


async def _post_repeat(
    prompt: dict, *, label: str, attempt: int, model: ModelSpec, n: int,
) -> list[dict]:
    """``sampling`` via ``repeat``: n concurrent requests of the same prompt,
    each its own ``_post`` (its own slot, timer, usage row). The bodies that
    answered, in request order; when none did, the first failure is raised
    (an HTTP error stays an HTTP error, so ``call_model`` does not retry it)."""
    results = await asyncio.gather(
        *(transport._post(prompt, label=label, attempt=attempt, model=model) for _ in range(n)),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, Exception):
            raise result  # a cancellation: the job is being torn down
    answered = [r for r in results if not isinstance(r, BaseException)]
    if not answered:
        raise next(r for r in results if isinstance(r, BaseException))
    return answered


def _logprob_distribution(data: dict, spec: ModelSpec):
    """``(Distribution | None, note | None)`` for the score in one response.

    Never raises: a response without logprobs, or with entries that cannot be
    read, is a note and the fallback — the scoring call itself never fails
    because of its confidence measurement.
    """
    cfg = spec.confidence.logprobs
    try:
        entries = resolve_path(data, cfg.entries_path)
        if not isinstance(entries, list) or not entries:
            return None, (
                f"logprobs: the response has no entries at {cfg.entries_path} — the "
                "server ignored the request, or keeps them elsewhere (models.yaml "
                "confidence.logprobs.entries_path)"
            )
        content = None
        message = data["choices"][0].get("message") if isinstance(data.get("choices"), list) else None
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            content = message["content"]
        dist = int_field_distribution(
            entries, SCORE_KEY, SCORE_LO, SCORE_HI,
            content=content, top_key=cfg.top_key, number_tokens=cfg.number_tokens,
        )
    except Exception as exc:  # noqa: BLE001 — a measurement never fails the call
        logger.warning("logprobs: could not read model %s's entries: %s", spec.id, exc)
        return None, f"logprobs: the entries could not be read ({type(exc).__name__})"
    if dist is None:
        return None, "logprobs: no score value was found in the answer's token stream"
    return dist, None


def _measure(responses: list[dict], validator, measure: Optional[str], spec: ModelSpec):
    """The answer of a scoring call, with its measured confidence attached.

    ``measure`` None (stated, or not a score call): choice 0 parsed and
    validated — exactly the call's old behaviour. ``logprobs``: the same
    answer, plus the score distribution read from the response's token
    probabilities. ``sampling``: every choice of every response is parsed
    and validated, unparseable ones are dropped (when ALL are, the first
    failure is raised — a parse failure is then the normal retry); the
    REPORTED answer is the first that parsed, so sampling never changes the
    score, and the samples' scores make the distribution.
    """
    if measure != "sampling":
        data = responses[0]
        result = completion.parse_content(data)
        if validator is not None:
            result = validator(result)
        if measure == "logprobs":
            dist, note = _logprob_distribution(data, spec)
            completion.drop_logprobs(data)
            if isinstance(result, dict):
                result = {**result, DIST_KEY: dist, NOTE_KEY: note}
        return result

    answers: list = []
    first_exc: Exception | None = None
    for data in responses:
        choices = data.get("choices") if isinstance(data, dict) else None
        count = len(choices) if isinstance(choices, list) and choices else 1
        for index in range(count):
            try:
                parsed = completion.parse_content(data, index)
                answers.append(validator(parsed) if validator is not None else parsed)
            except (json.JSONDecodeError, ValueError, KeyError, IndexError) as exc:
                first_exc = first_exc or exc
    if not answers:
        raise first_exc or ValueError("no choice in the sampling response")
    reported = answers[0]
    if not isinstance(reported, dict):
        return reported
    scored = [a for a in answers if isinstance(a, dict) and "score" in a]
    samples = {
        "asked": spec.confidence.sampling.n,
        "verdicts": [a.get("verdict") for a in scored],
        "stated": [a.get("confidence") for a in scored],
    }
    dist = from_samples([a["score"] for a in scored], SCORE_LO, SCORE_HI) if scored else None
    note = None if dist is not None else "sampling: no sample carried a score"
    return {**reported, DIST_KEY: dist, SAMPLES_KEY: samples, NOTE_KEY: note}


# The private keys _measure attaches to a scoring answer (the measured
# confidence — the first three of PRIVATE_KEYS above); carried through llm.validate's
# clamping so a validator that rebuilds the answer does not drop them. Not the other two:
# llm.confidence writes those after validation, and one the model wrote itself must not pass.
PASS_THROUGH: tuple[str, ...] = (DIST_KEY, SAMPLES_KEY, NOTE_KEY)
