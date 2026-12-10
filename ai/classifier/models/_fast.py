"""The fast: block — FastConfig, PrefillConfig, the calibration leaves (FastCalibration,
PlattCalibration, LabelCalibration, FastCalibrations) and the escalation thresholds (EscalateBelow,
FastThresholds, LabelThresholds).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from common.logprobs import TRIM_CHARS
from pydantic import Field, field_validator, model_validator

from models._base import _FAST_RESERVED, _PREFILL_KEYS, _Strict
from models.settings import (
    ESCALATE_BELOW_MAX,
    ESCALATE_BELOW_MIN,
    FAST_DEFAULT_ALPHABET,
    FAST_DEFAULT_ESCALATE_BELOW,
    FAST_DEFAULT_EXTRA_BODY,
    FAST_DEFAULT_MAX_UNSEEN_MASS,
    FAST_DEFAULT_MIN_COVERAGE,
    FAST_DEFAULT_RESOLVE_MAX_CALLS,
    FAST_DEFAULT_RESOLVE_MIN_MASS,
    FAST_DEFAULT_TOP_LOGPROBS,
    FAST_MIN_ALPHABET,
    FAST_MIN_TOP_LOGPROBS,
    FAST_PREFILL_DEFAULT_BODY,
    FAST_PREFILL_DEFAULT_END_TOKENS,
    FAST_VERIFY_CALIBRATION,
)
from vocabulary.taxonomy import LABEL_KINDS

# ── fast: the one-token readout (options.mode "fast") ────────────────────
#
# An entry with a `fast:` block can answer a criterion with reasoning OFF and
# ONE generated token, read from that token's probabilities
# (common.logprobs.option_distribution — or, for a label answer over more
# labels than the entry's label_cap, common.logprobs.code_distribution over
# 2-3 tokens of number code; a hits answer's count, common.logprobs.number_step
# — one digit, or the number written out with prefilled continuations where
# fast.prefill allows) instead of from what it wrote. No
# block = fast is a 400 on this entry (a model that cannot turn reasoning
# off — Muse Glimmer's lowest level is `low` — simply has none). How the body
# is built is `ModelSpec.fast_body` (`prefill_body` for a continuation); what
# the readout must look like before it is believed is `min_coverage` /
# `max_unseen_mass` (inference.reading.call_readout / llm.client.call_hits_readout).
# The defaults, the top_logprobs floor and the alphabet are models.settings
# (FAST_DEFAULT_*, FAST_MIN_TOP_LOGPROBS, FAST_MIN_ALPHABET,
# FAST_PREFILL_DEFAULT_*); an entry's own value wins.

# One fast.escalate_below value: the 0-100 readout confidence under which an
# adaptive criterion escalates (models.settings.ESCALATE_BELOW_MIN / _MAX).
EscalateBelow = Annotated[int, Field(ge=ESCALATE_BELOW_MIN, le=ESCALATE_BELOW_MAX)]


class FastCalibration(_Strict):
    """``fast.calibration.rating`` / ``.hits`` / ``.label.choice`` / ``.label.levels`` /
    ``.verify`` — a fitted temperature applied to the readout before it is read
    (``bin/confidence_calibration.py --mode fast`` fits and prints the rating's and — ``--answer
    choice`` — the choice's, each with the ``escalate_below`` its escalation curve suggests;
    ``bin/grounding_experiment.py --fit-verify`` the box loop's fast verify's; hits and levels
    are not fitted yet)."""

    temperature: float = Field(gt=0.0, description="p ∝ exp(logprob / temperature)")
    n: Optional[int] = Field(default=None, ge=0)
    fitted_on: Optional[str] = None
    ground_truth: Optional[str] = None


class PlattCalibration(FastCalibration):
    """``fast.calibration.label.yesno`` — Platt scaling over the two letters
    (``bin/confidence_calibration.py --mode fast --answer yesno`` fits it)."""

    bias: float = Field(default=0.0, description="p_yes = sigmoid(logit(p) / temperature + bias)")


class LabelCalibration(_Strict):
    """``fast.calibration.label`` — per kind: yesno by Platt, choice / levels by temperature."""

    yesno: Optional[PlattCalibration] = None
    choice: Optional[FastCalibration] = None
    levels: Optional[FastCalibration] = None


class FastCalibrations(_Strict):
    """``fast.calibration`` — keyed by answer type, then a label's kind: the key
    path is the request's own (``options.answer.type``, then ``kind``) — plus ``verify``, the
    box loop's fast verify readout (``models.settings.FAST_VERIFY_CALIBRATION``; no answer type, so
    no ``escalate_below``). A key left out = uncalibrated (the raw readout is read)."""

    rating: Optional[FastCalibration] = None
    hits: Optional[FastCalibration] = Field(
        default=None, description="The one-digit hits readout's temperature over its ten digits "
                                  "(never applied on the number path).")
    label: Optional[LabelCalibration] = None
    verify: Optional[FastCalibration] = Field(
        default=None, description="The box loop's fast verify readout (options.boxes.mode fast): "
                                  "its temperature over the ten digits, applied before the band "
                                  "rule reads P(score >= CLASSIFIER_LLM_BBOX_VERIFY_PASS) (never "
                                  "the partial readout).")


class LabelThresholds(_Strict):
    """``fast.escalate_below.label`` — per kind."""

    yesno: Optional[EscalateBelow] = None
    choice: Optional[EscalateBelow] = None
    levels: Optional[EscalateBelow] = None


class FastThresholds(_Strict):
    """``fast.escalate_below`` — the same keys as ``fast.calibration``, plus ``value`` (a value
    answer's written readout, which has no calibration leaf yet); every leaf left out is
    ``models.settings.FAST_DEFAULT_ESCALATE_BELOW`` (filled in at load). A fitted ``rating``
    threshold holds for the default bands only (a non-default rating pass block sends its own
    ``options.escalate_below``)."""

    rating: Optional[EscalateBelow] = None
    hits: Optional[EscalateBelow] = None
    label: Optional[LabelThresholds] = None
    value: Optional[EscalateBelow] = None


class PrefillConfig(_Strict):
    """``fast.prefill`` — this entry's server continues a prefilled final assistant message, so
    a hits readout may write the number out and resolve the digit branches it did not write by
    short continuation readouts (``llm.client.call_hits_readout``; ZT-603 phase 3b).
    Absent = no number path here (a hits criterion that needs it is a 400 at submit). Set per
    entry only after the box probe passed for it."""

    extra_body: dict[str, Any] = Field(
        default_factory=lambda: dict(FAST_PREFILL_DEFAULT_BODY),
        description="Merged into a continuation body after fast.extra_body: the keys that make "
                    "the server continue the final assistant message (vLLM and llama.cpp both "
                    "take continue_final_message / add_generation_prompt).",
    )
    min_mass: float = Field(
        default=FAST_DEFAULT_RESOLVE_MIN_MASS, gt=0.0, lt=1.0,
        description="An open digit branch under this path probability is not followed (it "
                    "stays unresolved, toward the probability cap). Under fast.max_unseen_mass.",
    )
    max_calls: int = Field(
        default=FAST_DEFAULT_RESOLVE_MAX_CALLS, ge=1,
        description="The most continuation readouts one unit may post (largest open mass "
                    "first; never retried).",
    )
    end_tokens: list[str] = Field(
        default_factory=lambda: list(FAST_PREFILL_DEFAULT_END_TOKENS),
        description="Token texts that END a written number besides an empty / whitespace-only "
                    "token (the server's end-of-answer entry as the logprobs show it).",
    )

    @field_validator("end_tokens")
    @classmethod
    def _end_tokens(cls, value: list[str]) -> list[str]:
        if not value or any(not isinstance(t, str) or not t for t in value):
            raise ValueError("fast.prefill.end_tokens is a non-empty list of non-empty strings")
        return value

    @model_validator(mode="after")
    def _body(self) -> "PrefillConfig":
        reserved = sorted((_FAST_RESERVED - _PREFILL_KEYS) & set(self.extra_body))
        if reserved:
            raise ValueError(
                f"fast.prefill.extra_body may not set {reserved} — it carries only what makes "
                "the server continue the final assistant message"
            )
        return self


class FastConfig(_Strict):
    """An entry's ``fast:`` block — how a one-token readout is asked for and
    when it is believed. Every knob but the reasoning switch has a default."""

    chat_template_kwargs: dict[str, Any] = Field(
        default_factory=dict,
        description="Merged LAST into a fast body's chat_template_kwargs (after the "
                    "entry's own, with its reasoning key dropped) — the switch that turns "
                    "reasoning off, e.g. {enable_thinking: false}.",
    )
    extra_body: dict[str, Any] = Field(
        default_factory=lambda: dict(FAST_DEFAULT_EXTRA_BODY),
        description="Merged into a fast body after the entry's extra_body. Default "
                    "{temperature: 0}: greedy, so a written answer is the most probable "
                    "path (the logprobs read are raw, before temperature).",
    )
    top_logprobs: int = Field(
        default=FAST_DEFAULT_TOP_LOGPROBS, ge=FAST_MIN_TOP_LOGPROBS,
        description="Alternatives asked for at the answer position. Never above the "
                    "server's --max-logprobs (vLLM's default is 20; a request over it is "
                    "a 400).",
    )
    min_coverage: float = Field(
        default=FAST_DEFAULT_MIN_COVERAGE, ge=0.0, le=1.0,
        description="The share of the answer position's probability that must fall on "
                    "the labels; below it the readout is incomplete.",
    )
    max_unseen_mass: float = Field(
        default=FAST_DEFAULT_MAX_UNSEEN_MASS, gt=0.0, le=1.0,
        description="The probability cap: what labels missing from the top_logprobs list "
                    "hold is estimated as n_unseen × the smallest listed probability "
                    "(capped by 1 − coverage; one spelling per label, so a heuristic, not "
                    "a guarantee); at or above this the readout is refused "
                    "(ReadoutCapped). Above 0: at 0 even a readout listing every label "
                    "(estimate 0.0) would be refused.",
    )
    strip_markers: list[str] = Field(
        default_factory=list,
        description="Strings removed from the caller text a fast prompt carries (the "
                    "criterion name and the text layer): chat-template markers that would "
                    "turn reasoning back on.",
    )
    alphabet: str = Field(
        default=FAST_DEFAULT_ALPHABET,
        description="The readout letters a label answer's labels are listed with, in order "
                    "(each must be one token on this model). label_cap = min(len(alphabet), "
                    "top_logprobs - 1); a label answer with more labels writes number codes. "
                    "At least models.settings.FAST_MIN_ALPHABET characters, each once, none a "
                    "digit, whitespace or a bracket / punctuation the matcher trims.",
    )
    calibration: FastCalibrations = Field(
        default_factory=FastCalibrations,
        description="Keyed by answer type, then a label's kind: {rating, hits, label: {yesno "
                    "(Platt: temperature, bias), choice, levels}}, each {temperature, n, "
                    "fitted_on, ground_truth}. A key left out = uncalibrated.",
    )
    escalate_below: FastThresholds = Field(
        default_factory=FastThresholds,
        description="The same keys plus value, 0-100: an options.mode 'adaptive' criterion on this "
                    "entry escalates to the escalation model's reasoned call when the readout's "
                    "confidence (the headline, after calibration) is under it, unless the "
                    "criterion sends options.escalate_below. A leaf left out is "
                    "models.settings.FAST_DEFAULT_ESCALATE_BELOW (filled in at load).",
    )
    prefill: Optional[PrefillConfig] = Field(
        default=None,
        description="null = no number path here: a hits readout that needs the number written "
                    "out (more than one digit) is a 400. {extra_body, min_mass, max_calls, "
                    "end_tokens} — set only after the box probe passed for this entry.",
    )

    @field_validator("strip_markers")
    @classmethod
    def _markers(cls, value: list[str]) -> list[str]:
        if any(not isinstance(m, str) or not m for m in value):
            raise ValueError("fast.strip_markers are non-empty strings")
        return value

    @field_validator("alphabet")
    @classmethod
    def _alphabet(cls, value: str) -> str:
        """One token per label: at least FAST_MIN_ALPHABET characters, each
        once (exact case — the matcher reads A and a apart), none a digit
        (digits are the fallback readout and the codes), whitespace or a
        character common.logprobs trims off a candidate."""
        if len(value) < FAST_MIN_ALPHABET:
            raise ValueError(
                f"fast.alphabet needs at least {FAST_MIN_ALPHABET} characters, got {len(value)}"
            )
        repeated = sorted({c for c in value if value.count(c) > 1})
        if repeated:
            raise ValueError(f"fast.alphabet repeats {repeated}; each readout letter names one label")
        bad = sorted({c for c in value if c.isspace() or c in TRIM_CHARS or c.isdigit()})
        if bad:
            raise ValueError(
                f"fast.alphabet may not hold {bad}: whitespace and {TRIM_CHARS.strip()!r} are "
                "trimmed off a readout token, and digits are the fallback readout and the "
                "number codes"
            )
        return value

    @model_validator(mode="after")
    def _body(self) -> "FastConfig":
        reserved = sorted(_FAST_RESERVED & set(self.extra_body))
        if reserved:
            raise ValueError(
                f"fast.extra_body may not set {reserved} — the readout builder owns model / "
                "messages / the token field (1, or a number code's digits + 1) / logprobs / "
                "top_logprobs, the client reads "
                "one non-streamed body, response_format and n are dropped, "
                "chat_template_kwargs is fast.chat_template_kwargs and the prefill keys are "
                "fast.prefill.extra_body's"
            )
        return self

    @model_validator(mode="after")
    def _prefill_under_the_cap(self) -> "FastConfig":
        """An open branch under ``prefill.min_mass`` is left unresolved and counts toward the
        cap: at or over ``max_unseen_mass`` one such branch alone would cap the readout."""
        if self.prefill is not None and self.prefill.min_mass >= self.max_unseen_mass:
            raise ValueError(
                f"fast.prefill.min_mass {self.prefill.min_mass} must be under "
                f"fast.max_unseen_mass {self.max_unseen_mass}: a branch left under it counts "
                "toward the probability cap"
            )
        return self

    @model_validator(mode="after")
    def _every_threshold(self) -> "FastConfig":
        """``escalate_below`` complete: every leaf, the default where the entry
        left one out — so ``GET /models`` shows what will run."""
        given = self.escalate_below
        label = given.label or LabelThresholds()
        self.escalate_below = FastThresholds(
            rating=FAST_DEFAULT_ESCALATE_BELOW if given.rating is None else given.rating,
            hits=FAST_DEFAULT_ESCALATE_BELOW if given.hits is None else given.hits,
            label=LabelThresholds(**{
                k: FAST_DEFAULT_ESCALATE_BELOW if getattr(label, k) is None else getattr(label, k)
                for k in LABEL_KINDS
            }),
            value=FAST_DEFAULT_ESCALATE_BELOW if given.value is None else given.value,
        )
        return self

    @property
    def label_cap(self) -> int:
        """The most labels a label answer's readout names with one letter each:
        min(len(alphabet), top_logprobs - 1) — every label must be able to
        show in the top-k with one alternative to spare. Above it the
        readout writes number codes (llm/answers.readout_scheme)."""
        return min(len(self.alphabet), int(self.top_logprobs) - 1)

    @staticmethod
    def _leaf(block: Any, answer_type: str, kind: Optional[str]) -> Any:
        """``block``'s leaf for ``answer_type`` (a label's by ``kind``) — None for a leaf the
        block has no field for (``fast.calibration`` has no ``value`` leaf yet: a value's fast
        confidence is uncalibrated)."""
        if answer_type == "label":
            if kind not in LABEL_KINDS:
                raise ValueError(f"a label answer's kind is one of {LABEL_KINDS}, not {kind!r}")
            return None if block.label is None else getattr(block.label, kind)
        if answer_type not in ("rating", "hits", "value") or kind is not None:
            raise ValueError(f"no fast key for answer type {answer_type!r} (kind {kind!r})")
        return getattr(block, answer_type, None)

    def calibration_for(self, answer_type: str, kind: Optional[str] = None) -> Optional[FastCalibration]:
        """The fitted calibration of ``answer_type`` (a label's by its ``kind``) — or, for
        ``models.settings.FAST_VERIFY_CALIBRATION`` (``"verify"``, no kind), the box loop's
        fast verify readout's — or None.

        Raises:
            ValueError: An unknown answer type, a label without a known kind, or a kind on
                ``verify``.
        """
        if answer_type == FAST_VERIFY_CALIBRATION:
            if kind is not None:
                raise ValueError(f"the {FAST_VERIFY_CALIBRATION} calibration has no kind, got {kind!r}")
            return self.calibration.verify
        return self._leaf(self.calibration, answer_type, kind)

    def escalate_below_for(self, answer_type: str, kind: Optional[str] = None) -> int:
        """The threshold an adaptive criterion of ``answer_type`` (a label's by its ``kind``)
        escalates under on this entry (its ``options.escalate_below`` wins)."""
        return int(self._leaf(self.escalate_below, answer_type, kind))

    def calibrated(self) -> dict[str, Any]:
        """Which calibrations are fitted, in ``fast.calibration``'s nesting (GET /models) — every
        answer type's, ``value`` included: always false (it has no leaf yet; its fast confidence
        is the raw probability of the whole written answer), shown like the other unfitted
        leaves so a caller reads every type's answer in one place."""
        return {
            "rating": self.calibration.rating is not None,
            "hits": self.calibration.hits is not None,
            "label": {k: self.calibration_for("label", k) is not None for k in LABEL_KINDS},
            "value": self.calibration_for("value") is not None,
            FAST_VERIFY_CALIBRATION: self.calibration_for(FAST_VERIFY_CALIBRATION) is not None,
        }

    def public(self) -> dict[str, Any]:
        """The GET /models ``fast`` block — never the body extras."""
        return {
            "top_logprobs": self.top_logprobs,
            "min_coverage": self.min_coverage,
            "max_unseen_mass": self.max_unseen_mass,
            "alphabet": self.alphabet,
            "label_cap": self.label_cap,
            "calibrated": self.calibrated(),
            "escalate_below": self.escalate_below.model_dump(),
            "prefill": None if self.prefill is None else {
                "min_mass": self.prefill.min_mass,
                "max_calls": self.prefill.max_calls,
                "end_tokens": list(self.prefill.end_tokens),
            },
        }
