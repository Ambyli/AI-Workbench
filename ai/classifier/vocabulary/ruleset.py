"""The aggregate-rule tables: AggregateRule / AGGREGATE_RULES, the two levels, which rules each
answer type takes (ANSWER_RULES), each type's default rules (LABEL_ / HITS_ / VALUE_ /
TEXT_RATING_AGGREGATE) and rules_phrase (the rules phrased for a sentence). Which default a
criterion gets is api.criterion_options.default_aggregate.
"""

from __future__ import annotations

from typing import Literal

from common import phrasing

AggregateRule = Literal["any", "worst", "all", "mean", "sum"]

AGGREGATE_RULES: tuple[str, ...] = ("any", "worst", "all", "mean", "sum")

AGGREGATE_LEVELS: tuple[str, ...] = ("pages", "documents")

# What a label answer's aggregate defaults to (api/criterion_options.py
# default_aggregate and the AnswerSpecs GET /answer-types serves both read
# this — llm/ never imports api/): judged (the answer has a verdict — a yesno, or a choice /
# levels with pass.labels) = worst / worst (every page must pass), unjudged (a choice / levels
# without pass.labels, which has no verdict) = mean / mean (the label mixture).
LABEL_AGGREGATE: dict[str, dict[str, str]] = {
    "judged": {"pages": "worst", "documents": "worst"},
    "unjudged": {"pages": "mean", "documents": "mean"},
}

# The rules each type combines with, at pages and documents (a value has no mean and no sum).
ANSWER_RULES: dict[str, tuple[str, ...]] = {
    "rating": ("any", "worst", "all", "mean"),
    "hits": ("any", "worst", "all", "mean", "sum"),
    "label": ("any", "worst", "all", "mean"),
    "value": ("any", "worst", "all"),
}

HITS_AGGREGATE: dict[str, str] = {"pages": "sum", "documents": "sum"}  # text and llm

TEXT_RATING_AGGREGATE: dict[str, str] = {"pages": "any", "documents": "any"}   # text rating

# A value's default aggregate (api/criterion_options.py default_aggregate and the value AnswerSpec
# both read it): any / any — the FIRST member (page, then document, in order) that found it
# answers, kept whole ("the sheet that gives it answers"); none found, the first member's FAIL.
VALUE_AGGREGATE: dict[str, str] = {"pages": "any", "documents": "any"}


# A type's rules as its accepted schema states them (config.ANSWER_ACCEPTS, served by
# GET /answer-types and appended to every refusal of that type).
def rules_phrase(rules: tuple[str, ...]) -> str:
    """'any, worst / all, mean or sum' — a type's ANSWER_RULES as the wording states them,
    joined by ``common.phrasing.or_list``."""
    items = ["any", "worst / all"] + [r for r in rules if r not in ("any", "worst", "all")]
    return phrasing.or_list(items)
