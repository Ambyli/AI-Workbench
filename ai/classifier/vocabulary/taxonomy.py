"""The criterion taxonomy: CriterionType, ANSWER_TYPES / AnswerType, THE table of which criterion
type takes which answer type (+ the defaults and the fixed rating), LabelKind, ValueFormat, the yes
/ no labels and default pass blocks. Each Literal sits beside the tuple a test pins it to.
"""

from __future__ import annotations

from typing import Literal

CriterionType = Literal["llm", "text", "cv", "detector"]

# rating   a 1-10 score, judged by its pass block {min, marginal_min} (llm's default: the score
#          every criterion always answered; cv / detector are judged in it, fixed);
# hits     a count, judged by {min} (text's default: its matches; llm: "how many X");
# label    one label of a list, judged by {labels}; its `kind` is yesno (yes or no — A = yes,
#          B = no in a readout), choice (one of a list) or levels (one of a list, lowest first);
# value    the value read off the page (llm only), in its `format` — text, number or date; no
#          pass block: PASS when found, FAIL when not.
ANSWER_TYPES: tuple[str, ...] = ("rating", "hits", "label", "value")   # = AnswerType

# Written out for type checkers (a Literal cannot take a variable); a test pins
# typing.get_args(AnswerType) == ANSWER_TYPES and LabelKind == LABEL_KINDS.
AnswerType = Literal["rating", "hits", "label", "value"]

LABEL_KINDS: tuple[str, ...] = ("yesno", "choice", "levels")           # = LabelKind

LabelKind = Literal["yesno", "choice", "levels"]

# A value answer's formats (= ValueFormat; options.answer.format) and the one resolve() fills
# in when unset. text: the value EXACTLY as the model wrote it, trimmed at both ends; number: a
# JSON number in plain notation (config.VALUE_NUMBER_*); date: an ISO YYYY-MM-DD full date
# (config.VALUE_DATE_PATTERN). The service never rewrites a text value, never guesses a date's
# order (the model reads the page and writes ISO) and never reads a unit, a credit marker or a
# range into a number — such a value uses text.
VALUE_FORMATS: tuple[str, ...] = ("text", "number", "date")

# A value answer's formats — written out for type checkers like AnswerType above; a test pins
# typing.get_args(ValueFormat) == VALUE_FORMATS.
ValueFormat = Literal["text", "number", "date"]

VALUE_DEFAULT_FORMAT: str = "text"
# yesno's two labels, in readout order (A = yes, B = no), and its pass.labels
# when none is sent (a yesno always has a verdict).
YESNO_LABELS: tuple[str, ...] = ("yes", "no")
YESNO_DEFAULT_PASS: tuple[str, ...] = ("yes",)

# Which answer types each criterion type takes, its first entry the default (the type it judged on in
# the live build). A criterion type missing here takes none and is judged in FIXED_ANSWER_TYPE.
ANSWER_TYPES_BY_CRITERION: dict[str, tuple[str, ...]] = {
    "llm": ("rating", "hits", "label", "value"),
    "text": ("hits", "rating"),
}
FIXED_ANSWER_TYPE: str = "rating"                                      # cv, detector
DEFAULT_ANSWER_TYPE_BY_CRITERION: dict[str, str] = {
    "llm": "rating", "text": "hits", "cv": FIXED_ANSWER_TYPE, "detector": FIXED_ANSWER_TYPE,
}
# The criterion types that take options.answer (api/schemas.py refuses the key on the rest, by
# config.ANSWER_FIXED_RATING; api/criterion_options.py reports_answer / default_aggregate,
# CriterionInput.resolved_options and config.ANSWER_APPLIES_TO read it).
ANSWER_CRITERION_TYPES: tuple[str, ...] = tuple(ANSWER_TYPES_BY_CRITERION)
# The answer types reported as detail.answer (a model answered them): llm hits, label and value.
ANSWER_DETAIL_TYPES: dict[str, tuple[str, ...]] = {"llm": ("hits", "label", "value")}

HITS_DEFAULT_PASS_MIN: int = 1
