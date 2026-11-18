"""Answer types and pass blocks: what a criterion is judged on, read off its RESOLVED options
(ZT-603 phase 3b).

:func:`answer_type_of` (rating / hits / label, against ``config.ANSWER_TYPES_BY_CRITERION`` and
``DEFAULT_ANSWER_TYPE_BY_CRITERION``), :func:`kind_of`, :func:`pass_block` (the resolved pass
block, every key filled in), :func:`rating_pass` / :func:`rating_lines` (the block a rating
verdict is computed under, and its lines), :func:`labels_of` / :func:`pass_indexes` (a label
answer's labels and its pass labels' indexes), :func:`reporting` (what reporting and combining a
criterion's units needs) and :func:`hits_need` (the count from which on every value is one
answer, "C or more").

Read at submit (``api.schemas``, ``api.criterion_options``, ``api.reference_schemas``), by
``llm.answers`` / ``llm.validate``, the evaluators, the scheduler, the aggregator, the weighting
and ``references.resolve`` (``llm.boxes`` is handed a :func:`rating_pass` block, never imports
it) — and by ``units.judging`` (``_field``, :func:`rating_lines`) and ``units.detail``
(``_lines``, :func:`reporting`). Imports the standard library, ``config`` and ``utils`` only.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any, Mapping, Optional

from config import (
    ANSWER_TYPES_BY_CRITERION,
    DEFAULT_ANSWER_TYPE_BY_CRITERION,
    DEFAULT_RATING_PASS,
    FIXED_ANSWER_TYPE,
    HITS_DEFAULT_PASS_MIN,
    YESNO_DEFAULT_PASS,
    YESNO_LABELS,
)
from utils import exact


def _field(answer: Any, key: str) -> Any:
    if answer is None:
        return None
    if isinstance(answer, Mapping):
        return answer.get(key)
    return getattr(answer, key, None)


def answer_type_of(criterion_type: str, answer: Any) -> str:
    """The answer type a criterion judges on: ``answer`` (a model, a resolved dict, a type
    string, or None → the criterion type's default, ``DEFAULT_ANSWER_TYPE_BY_CRITERION``).

    Raises:
        ValueError: an unknown criterion type, or a type the criterion type does not take.
    """
    if criterion_type not in DEFAULT_ANSWER_TYPE_BY_CRITERION:
        raise ValueError(f"answer_type_of: unknown criterion type {criterion_type!r}")
    type_ = answer if isinstance(answer, str) else _field(answer, "type")
    if type_ is None:
        return DEFAULT_ANSWER_TYPE_BY_CRITERION[criterion_type]
    allowed = ANSWER_TYPES_BY_CRITERION.get(criterion_type, (FIXED_ANSWER_TYPE,))
    if type_ not in allowed:
        raise ValueError(f"answer_type_of: {criterion_type} takes {allowed}, not {type_!r}")
    return type_


def kind_of(answer: Any) -> Optional[str]:
    """A label answer's kind (yesno / choice / levels); None off a label."""
    return _field(answer, "kind") if _field(answer, "type") == "label" else None


def pass_block(criterion_type: str, resolved_options: Optional[Mapping], judged: bool) -> Optional[dict]:
    """The criterion's resolved pass block for its answer type, every key filled in — rating
    ``{"min", "marginal_min"}``, hits ``{"min"}``, label ``{"labels"}`` (yesno ``["yes"]``
    unless sent) — or None when unjudged (``score: false`` sends no pass). cv / detector:
    ``DEFAULT_RATING_PASS``."""
    if not judged:
        return None
    answer = (resolved_options or {}).get("answer") if criterion_type in ANSWER_TYPES_BY_CRITERION else None
    type_ = answer_type_of(criterion_type, answer)
    sent = _field(answer, "pass") or {}
    if type_ == "rating":
        return {"min": sent.get("min") if sent.get("min") is not None else DEFAULT_RATING_PASS["min"],
                "marginal_min": (sent.get("marginal_min") if sent.get("marginal_min") is not None
                                 else DEFAULT_RATING_PASS["marginal_min"])}
    if type_ == "hits":
        return {"min": sent.get("min") if sent.get("min") is not None else HITS_DEFAULT_PASS_MIN}
    labels = sent.get("labels")
    if labels is None and kind_of(answer) == "yesno":
        labels = list(YESNO_DEFAULT_PASS)
    return {"labels": list(labels) if labels is not None else None}


def rating_pass(criterion_type: str, resolved_options: Optional[Mapping], judged: bool) -> dict:
    """The rating pass block a rating verdict is computed under: the criterion's when it is a
    judged rating, else ``DEFAULT_RATING_PASS`` (a rating judged then withheld under ``score:
    false``, the box gate's default)."""
    block = pass_block(criterion_type, resolved_options, judged)
    if block is None or "marginal_min" not in block:
        return dict(DEFAULT_RATING_PASS)
    return block


def rating_lines(rating_pass_block: Mapping[str, Any]) -> list[Fraction]:
    """A rating pass block's lines, low to high, as exact values (one when they are equal)."""
    marginal_min, pass_min = exact(rating_pass_block["marginal_min"]), exact(rating_pass_block["min"])
    return [pass_min] if marginal_min == pass_min else [marginal_min, pass_min]


def labels_of(answer: Any) -> Optional[list[str]]:
    """A RESOLVED label answer's label texts in order (yesno: yes, no); None off a label."""
    kind = kind_of(answer)
    if kind is None:
        return None
    if kind == "yesno":
        return list(YESNO_LABELS)
    items = _field(answer, "labels" if kind == "choice" else "levels") or []
    return [item["label"] if isinstance(item, Mapping) else str(item) for item in items]


def pass_indexes(answer: Any, block: Optional[Mapping]) -> Optional[list[int]]:
    """The indexes of a judged label answer's pass labels (its resolved ``pass.labels`` —
    canonical texts, so equality matches); None when unjudged or off a label."""
    labels = labels_of(answer)
    if labels is None or block is None or block.get("labels") is None:
        return None
    wanted = set(block["labels"])
    return [i for i, label in enumerate(labels) if label in wanted]


def reporting(criterion_type: str, resolved_options: Optional[Mapping], judged: bool) -> dict:
    """What reporting and combining a criterion's units needs, from its RESOLVED options:
    ``{"block", "labels", "options", "pass_indexes"}`` — the pass block (:func:`pass_block`;
    None unjudged), a label answer's labels (None otherwise), the text options a text hits
    verdict reads (:func:`judge_hits_text`; None off text) and a judged label's pass indexes."""
    resolved_options = resolved_options or {}
    answer = resolved_options.get("answer") if criterion_type in ANSWER_TYPES_BY_CRITERION else None
    block = pass_block(criterion_type, resolved_options, judged)
    return {
        "block": block,
        "labels": labels_of(answer),
        "options": dict(resolved_options) if criterion_type == "text" else None,
        "pass_indexes": pass_indexes(answer, block),
    }


def _lines(unit_type: str, block: Optional[Mapping]) -> list[Fraction]:
    if block is None:
        return []
    if unit_type == "rating":
        return rating_lines(block)
    if unit_type == "hits":
        return [exact(block["min"])]
    return []


def hits_need(resolved_answer: Optional[Mapping], aggregate: Mapping[str, Any], judged: bool) -> Optional[int]:
    """The count from which on every value is ONE answer, "C or more": judged
    with no ``mean`` level, ``pass.min``; judged under a mean, None (a mean moves with any
    member's true count); unjudged, ``up_to`` (None when not sent: the number itself)."""
    if judged:
        if "mean" in (aggregate or {}).values():
            return None
        block = _field(resolved_answer, "pass") or {}
        return int(block.get("min") if block.get("min") is not None else HITS_DEFAULT_PASS_MIN)
    up_to = _field(resolved_answer, "up_to")
    return None if up_to is None else int(up_to)
