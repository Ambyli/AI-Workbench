"""Believing the model's answer only as far as it can be checked.

A vision model returns JSON that is usually right and occasionally not: a
score of 47, a confidence of "high", an object of some other shape. The
answer is checked here, so every consumer of an ``llm`` result can assume a
1-10 score, a 0-100 confidence, and a verdict that agrees with the score.

    find_answer()  — the model's answer object: the flat ``{"score": …}``
                     the prompt asks for (``llm.prompts.SCORING_SCAFFOLD``).
                     Any other shape is a ``ValueError``, which
                     ``call_model`` treats as a parse failure and retries.
    clamp_answer() — clamp score and confidence, recompute the verdict FROM
                     the clamped score, keep the reason as a string, say
                     whether the confidence was defaulted
                     (``stated_defaulted``), and carry the client's measured
                     confidence keys through (``llm.confidence``).
    stated_confidence() — the stated 0-100 confidence alone, and whether it
                     was made up (``clamp_answer`` and the answer validators
                     share it).
    label_validator() — a label answer's (``options.answer`` {type: label,
                     kind: yesno / choice / levels}) reasoned answer:
                     ``{"answer": <label text>, "confidence", "reason"}``
                     (``llm.prompts.ANSWER_SCAFFOLD``), the text matched to a
                     label by ``llm.answers.label_key`` (a JSON number or —
                     yesno — a boolean is read as its text first); no match is
                     a ``ValueError``, which ``call_model`` retries.
    hits_validator() — a hits answer's reasoned answer: ``{"count": <whole
                     number>, "confidence", "reason"}`` (``llm.prompts
                     .HITS_SCAFFOLD``); a count that is not a whole number
                     (negative, fractional, a bool, null, a list, words) is a
                     ``ValueError`` — a retry; a count is never made up.
    value_validator() — a value answer's reasoned answer: ``{"value": <string,
                     or null when it is not on the page>, "confidence",
                     "reason"}`` (``llm.prompts.VALUE_SCAFFOLD``); a value that
                     does not parse as its format (``llm.answers.parse_value``)
                     is a ``ValueError`` — a retry, never stored as text.
    description_validator() — a reference description call's answer: one
                     non-empty ``description`` string, whitespace collapsed,
                     cut to the length cap.
    selection_validator() — a ``references: "auto"`` selection answer: the
                     ``matches`` list, ids outside the pool dropped,
                     confidences clamped 0-100, de-duplicated, ranked.

The weighted overall score is not computed here — that is
``analysis.weighting.compute_weighted_score``, over every criterion.

Process flow position: passed to ``llm.client.call_model`` as its
``validator`` by ``analysis.llm_eval``.
"""

import math
from typing import Any, Mapping, Optional

from config import (
    STATED_CONFIDENCE_DEFAULT,
    STATED_SCORE_DEFAULT,
)
from llm import answers as llm_answers
from scoring import banding
from scoring import clamping as scoring_clamping
from scoring.headline import SCORE_KEY
from service.log import logger
from units import answering
from units import judging as units_judging
from vocabulary.taxonomy import YESNO_LABELS


def find_answer(raw: Any, name: str) -> dict:
    """The model's answer for criterion ``name``: the flat object carrying ``score``.

    Raises:
        ValueError: ``raw`` is not a JSON object with a ``score`` key.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"expected a JSON object, got {type(raw).__name__}")
    if SCORE_KEY in raw:
        return raw
    raise ValueError(f"no {SCORE_KEY!r} for {name!r} in the answer: {str(raw)[:200]}")


# The private keys llm.client attaches to a scoring answer (the measured
# confidence — llm.confidence.PRIVATE_KEYS); carried through clamping so a
# validator that rebuilds the answer does not drop them.
_PASS_THROUGH = ("_score_dist", "_samples", "_confidence_note")


def clamp_answer(entry: dict, rating_pass: Mapping[str, Any]) -> dict:
    """Clamp one answer to valid ranges and derive the verdict from the score, under the
    criterion's rating pass block (``rating_pass``; the model's written verdict is discarded).

    A missing or non-numeric score becomes ``config.STATED_SCORE_DEFAULT``
    (5) and a missing confidence ``config.STATED_CONFIDENCE_DEFAULT`` (50) —
    logged, because either means the model half-answered. ``stated_defaulted``
    says the confidence was made up here (missing or unreadable), so a
    consumer of ``detail.confidence`` can tell a model's 50 from ours.
    """
    try:
        score = scoring_clamping.clamp_score(int(round(float(entry.get(SCORE_KEY, STATED_SCORE_DEFAULT)))))
    except (TypeError, ValueError):
        logger.warning("clamp_answer: invalid score %r, defaulting to %d", entry.get(SCORE_KEY),
                       STATED_SCORE_DEFAULT)
        score = STATED_SCORE_DEFAULT
    confidence, stated_defaulted = stated_confidence(entry)
    reason = entry.get("reason")
    out = {
        SCORE_KEY: score,
        "verdict": banding.verdict_from_score(score, rating_pass),
        "confidence": confidence,
        "reason": str(reason) if reason is not None else "",
        "stated_defaulted": stated_defaulted,
    }
    for key in _PASS_THROUGH:
        if key in entry:
            out[key] = entry[key]
    return out


def stated_confidence(entry: Mapping[str, Any]) -> tuple[int, bool]:
    """An answer's stated ``confidence`` clamped to ``scoring.settings.CONFIDENCE_MIN``
    .. ``CONFIDENCE_MAX`` (0-100) by ``scoring.clamping.clamp_confidence``, and whether it was
    made up: a missing, boolean, unreadable or infinite value is
    ``config.STATED_CONFIDENCE_DEFAULT`` (50, logged), ``True`` — what ``clamp_answer`` always
    did, shared with the label and hits validators."""
    raw_confidence = entry.get("confidence")
    confidence, read = STATED_CONFIDENCE_DEFAULT, False
    if raw_confidence is not None and not isinstance(raw_confidence, bool):
        try:
            confidence, read = scoring_clamping.clamp_confidence(
                raw_confidence, unreadable=STATED_CONFIDENCE_DEFAULT)
        except OverflowError:
            pass
    if not read:
        logger.warning("clamp_answer: invalid confidence %r, defaulting to %d", raw_confidence,
                       STATED_CONFIDENCE_DEFAULT)
    return confidence, not read


def answer_validator(name: str, rating_pass: Mapping[str, Any]):
    """A ``call_model`` validator that extracts and clamps ``name``'s answer, its verdict
    under the criterion's rating pass block."""

    def _validate(raw: Any) -> dict:
        return clamp_answer(find_answer(raw, name), rating_pass)

    return _validate


def _answer_texts(value: Any, kind: str) -> tuple[str, ...]:
    """A label answer's ``answer`` value as the text(s) it may spell, tried
    in order: a string as it is; a JSON integer (not a bool) as its digits,
    then with ``.0``; a finite float as its digits when integral, then as
    written (3.0 -> "3", "3.0" — JSON cannot tell a label "3.0" from 3),
    else ``str`` (2.5 -> "2.5"); a boolean on yesno as yes / no — so a model
    writing a scalar for a numeric label (or for yes / no) is matched rather
    than retried into an unparsed answer.

    Raises:
        ValueError: Anything else (null, a list, an object, NaN, a boolean
            on choice / levels) — a retry.
    """
    if isinstance(value, str):
        return (value,)
    if isinstance(value, bool):
        if kind == "yesno":
            return (YESNO_LABELS[0] if value else YESNO_LABELS[1],)
        raise ValueError(f"'answer' is {str(value).lower()}, not one of the labels")
    if isinstance(value, int):
        return (str(value), f"{value}.0")
    if isinstance(value, float) and math.isfinite(value):
        return (str(int(value)), str(value)) if value.is_integer() else (str(value),)
    raise ValueError(f"'answer' must be one of the labels as text, got {str(value)[:60]}")


def _match(texts: tuple[str, ...], answer: Mapping[str, Any]) -> int:
    """The first of ``texts`` that names a label (``llm.answers.match_label``).

    Raises:
        ValueError: None does — the first spelling's error.
    """
    first: Optional[ValueError] = None
    for text in texts:
        try:
            return llm_answers.match_label(text, answer)
        except ValueError as exc:
            first = first or exc
    raise first


def label_validator(name: str, answer: Mapping[str, Any], judged: bool):
    """A ``call_model`` validator for a label answer's reasoned call
    (label ``answer/<name>`` or ``escalate_answer/<name>``): ``answer`` is
    the RESOLVED ``options.answer`` and ``judged`` whether it has a verdict
    (``units.answering.has_verdict`` — a choice / levels without ``pass.labels`` has
    none), never the criterion's ``score``.

    The model's ``answer`` (``_answer_texts``, each spelling in turn) is
    matched to a label by ``llm.answers.match_label`` (``label_key``
    equality — case, spaces, compatibility forms, quotes, brackets, '.' and
    ':' at the ends ignored; no fuzzy matching);
    the confidence is :func:`stated_confidence`'s. Judged: score
    ``SCORE_HI`` when the label is in ``pass.labels``, else ``SCORE_LO``, and
    the verdict from it (PASS / FAIL — ``units.judging.judge_label``); without a
    verdict: both None.

    Returns ``{score, verdict, confidence, reason, stated_defaulted, label,
    index}`` (``label`` the canonical text).

    Raises:
        ValueError: Not an object with an ``answer``, or no label matches
            (``call_model`` retries, then ``AnswerUnparsed``).
    """
    kind = answering.kind_of(answer)
    labels = answering.labels_of(answer)
    passes = llm_answers.pass_of(answer) if judged else None
    pass_keys = {llm_answers.label_key(x) for x in passes or ()}

    def _validate(raw: Any) -> dict:
        if not isinstance(raw, dict) or "answer" not in raw:
            raise ValueError(f"no 'answer' for {name!r} in the answer: {str(raw)[:200]}")
        index = _match(_answer_texts(raw["answer"], kind), answer)
        label = labels[index]
        confidence, stated_defaulted = stated_confidence(raw)
        reason = raw.get("reason")
        score = verdict = None
        if passes:
            score, verdict = units_judging.judge_label(
                1.0 if llm_answers.label_key(label) in pass_keys else 0.0,
            )
        return {
            "score": score,
            "verdict": verdict,
            "confidence": confidence,
            "reason": str(reason) if reason is not None else "",
            "stated_defaulted": stated_defaulted,
            "label": label,
            "index": index,
        }

    return _validate


def _count(value: Any) -> int:
    """A stated count: a JSON integer (not a bool), an integral finite float, or a string of
    ASCII digits — as the whole number it names.

    Raises:
        ValueError: Anything else — negative, fractional, a bool, null, a list, an object, words
            (a retry: a count is never made up).
    """
    if isinstance(value, bool):
        raise ValueError(f"'count' is {str(value).lower()}, not a whole number")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"'count' is {value}, not a whole number of things")
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer() and value >= 0:
        return int(value)
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise ValueError(f"'count' must be a whole number, got {str(value)[:60]}")


def hits_validator(name: str, answer: Mapping[str, Any]):
    """A ``call_model`` validator for a hits answer's reasoned call (label ``answer/<name>``
    or ``escalate_answer/<name>``): ``answer`` is the RESOLVED ``options.answer``.

    The model's ``count`` must be a whole number (:func:`_count` — ``3``, ``3.0`` and ``"3"``
    are 3); anything else is a retry, never made up. The confidence is
    :func:`stated_confidence`'s. The verdict (a hits answer always has one):
    ``units.judging.judge_hits_llm`` against ``pass.min`` (PASS ``SCORE_HI`` / FAIL ``SCORE_LO``). A
    stated count is exact: it states no cap.

    Returns ``{score, verdict, confidence, reason, stated_defaulted, count}``.

    Raises:
        ValueError: Not an object with a whole-number ``count`` (``call_model`` retries, then
            ``AnswerUnparsed``).
    """
    block = answering.pass_block("llm", {"answer": answer})

    def _validate(raw: Any) -> dict:
        if not isinstance(raw, dict) or "count" not in raw:
            raise ValueError(f"no 'count' for {name!r} in the answer: {str(raw)[:200]}")
        count = _count(raw["count"])
        confidence, stated_defaulted = stated_confidence(raw)
        reason = raw.get("reason")
        score, verdict = units_judging.judge_hits_llm(count, block)
        return {
            "score": score,
            "verdict": verdict,
            "confidence": confidence,
            "reason": str(reason) if reason is not None else "",
            "stated_defaulted": stated_defaulted,
            "count": count,
        }

    return _validate


def value_validator(name: str, answer: Mapping[str, Any]):
    """A ``call_model`` validator for a value answer's reasoned call (label ``answer/<name>`` or
    ``escalate_answer/<name>``): ``answer`` is the RESOLVED ``options.answer`` (its ``format``).

    The model's ``value`` is read by ``llm.answers.read_stated_value`` — null (or a blank string)
    is not found; a string, or a JSON number, is parsed as the format (``parse_value``: the text
    trimmed and kept as written; a number's JSON value in plain notation; a full ISO date).
    Anything else is a retry (``call_model``, then ``AnswerUnparsed``) — never stored as text.
    The confidence is :func:`stated_confidence`'s; the verdict ``units.judging.judge_value``
    (PASS when found, ``SCORE_HI``; else FAIL, ``SCORE_LO``). ``reason`` is the model's
    evidence, never the value's carrier.

    Returns ``{score, verdict, confidence, reason, stated_defaulted, value, found, written}``.

    Raises:
        ValueError: Not an object with a ``value``, or one that does not parse (a retry).
    """
    fmt = answer["format"]

    def _validate(raw: Any) -> dict:
        if not isinstance(raw, dict) or "value" not in raw:
            raise ValueError(f"no 'value' for {name!r} in the answer: {str(raw)[:200]}")
        written, value, found = llm_answers.read_stated_value(raw["value"], fmt)
        confidence, stated_defaulted = stated_confidence(raw)
        reason = raw.get("reason")
        score, verdict = units_judging.judge_value(found)
        return {
            "score": score,
            "verdict": verdict,
            "confidence": confidence,
            "reason": str(reason) if reason is not None else "",
            "stated_defaulted": stated_defaulted,
            "value": value,
            "found": found,
            "written": written,
        }

    return _validate


def description_validator(max_chars: int):
    """A ``call_model`` validator for ``build_describe_prompt``'s answer.

    ``ValueError`` (so ``call_model`` retries) when there is no non-empty
    ``description`` string; otherwise the text with its whitespace collapsed,
    cut at ``max_chars`` on a word boundary where one is near.
    """

    def _validate(raw: Any) -> str:
        if not isinstance(raw, dict):
            raise ValueError(f"expected a JSON object, got {type(raw).__name__}")
        text = raw.get("description")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"no 'description' in the answer: {str(raw)[:200]}")
        text = " ".join(text.split())
        if len(text) > max_chars:
            cut = text[:max_chars]
            space = cut.rfind(" ")
            text = (cut[:space] if space > max_chars * 0.6 else cut).rstrip(" ,;:")
        return text

    return _validate


def selection_validator(pool_ids: list[str]):
    """A ``call_model`` validator for ``build_reference_selection_prompt``.

    ``ValueError`` (so ``call_model`` retries) when there is no ``matches``
    list. Otherwise ``{"matches": [{"id", "confidence", "reason"}],
    "dropped": [ids not in the pool], "raw": the model's object}`` — entries
    whose id is not in ``pool_ids`` are dropped (and named), a confidence is
    clamped to 0-100 (unreadable → 0), the first entry for an id wins, and
    the list is ranked by confidence, highest first (ties keep the model's
    order).
    """
    pool = set(pool_ids)

    def _validate(raw: Any) -> dict:
        if not isinstance(raw, dict) or not isinstance(raw.get("matches"), list):
            raise ValueError(f"no 'matches' list in the answer: {str(raw)[:200]}")
        matches: list[dict] = []
        dropped: list[str] = []
        seen: set[str] = set()
        for entry in raw["matches"]:
            if not isinstance(entry, dict):
                continue
            ref_id = str(entry.get("id", "")).strip()
            if ref_id not in pool:
                dropped.append(ref_id)
                continue
            if ref_id in seen:
                continue
            seen.add(ref_id)
            confidence, _ = scoring_clamping.clamp_confidence(entry.get("confidence", 0), unreadable=0)
            reason = entry.get("reason")
            matches.append({
                "id": ref_id,
                "confidence": confidence,
                "reason": str(reason) if reason is not None else "",
            })
        matches.sort(key=lambda m: -m["confidence"])  # stable: ties keep model order
        return {"matches": matches, "dropped": dropped, "raw": raw}

    return _validate
