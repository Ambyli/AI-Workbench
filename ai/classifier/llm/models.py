"""The model registry: ``models.yaml`` → the models a job may select.

Every vision-model (or text-model) request the classifier makes is addressed
to ONE registry entry — its URL, key, timeout, concurrency limit, token
budgets, reasoning setting and request-body extras all come from it. The
registry is a checked-in YAML file (``ai/classifier/models.yaml``,
bind-mounted read-only over the same path in the container), validated here:

    load_registry()   read + validate a file → ``Registry``. Raises
                      ``RegistryError`` for anything that must stop the
                      container: invalid YAML, an unknown key, an unknown
                      ``default``, an ``api_key_env`` on a plain-``http://``
                      URL to a dotted host, a reasoning key set twice, a
                      "Reasoning strength" system line on Muse Glimmer, an
                      unavailable default, a ``CLASSIFIER_ESCALATION_MODEL``
                      that names no entry.
    get_registry()    the process-wide registry, loaded on first use from
                      ``DEFAULT_PATH``. Every caller looks it up at CALL time,
                      so ``use_registry()`` (tests) swaps it everywhere.
    startup_check()   what ``main``'s lifespan runs first: load (so a bad file
                      fails startup with its reason), log the entries (the
                      ``[default]`` and the ``[escalation]`` marked), WARN
                      once about any removed env var still set, and WARN
                      when the escalation model is unavailable.
    Registry          the entries by id, the default, the ``escalation``
                      model, ``resolve(id)``, ``check_selectable(id)`` (the
                      400 messages), ``fast_ids()`` (where ``mode: "fast"``
                      may run), ``prefill_ids()`` (where a hits readout may
                      write the number — ``fast.prefill``) and ``public()``
                      (the GET /models payload — never a key).
    ModelSpec         one loaded entry: everything a prompt builder and the
                      transport need (``body()``; ``fast_body()`` for a
                      readout; ``prefill_body()`` for a hits readout's
                      continuation), plus its own ``ConcurrencyLimit``.

**Keys never live in the YAML.** An entry names an environment variable
(``api_key_env``); its value is read once, at load, into the spec's request
headers and nowhere else — ``public()`` reports only whether the entry is
authenticated. A named variable that is unset or empty does not stop the
container: the entry loads with ``available: false`` and a reason, and a
request that selects it is refused at submit. Only an unavailable DEFAULT is
fatal, because every request without a ``model`` would fail.

**Confidence is configuration too.** Each entry's ``confidence:`` block
(``ConfidenceConfig``) says how a scoring call's confidence is MEASURED —
``logprobs`` (the score token's distribution), ``sampling`` (n answers) or
``stated`` (the model's own number; the default, safe on any provider) — and
whether the headline ``confidence`` is that stated number or a fitted
calibration. No code branches on a model's name: every provider difference
(the request keys, where the response keeps the entries, how its tokenizer
writes numbers, how many samples) is a knob with a default. Load refuses a
``headline: calibrated`` without points, a calibration ``signal`` the method
cannot produce, a reserved body key in ``logprobs.request`` /
``sampling.extra_body``, and ``sampling`` via ``n_param`` with ``n`` above
``max_concurrent`` (one such call holds n slots). The defaults and the bounds
of ``sampling.n`` are ``config.py`` § Measured confidence. See
``llm.confidence``.

**Fast is configuration too.** An entry's optional ``fast:`` block
(``FastConfig``) says it can answer with reasoning OFF and ONE generated
token whose probabilities are the answer (``options.mode: "fast"``):
the ``chat_template_kwargs`` that turn reasoning off, the body extras
(default ``{temperature: 0}``), ``top_logprobs`` (≥ 11, never above the
server's ``--max-logprobs``), ``min_coverage`` / ``max_unseen_mass`` (when a
readout is believed — ``llm.client.call_readout``), ``strip_markers`` (caller
text that would turn thinking back on), a ``calibration`` and an
``escalate_below`` keyed by answer type, then a label's kind — ``{rating,
hits, label: {yesno, choice, levels}}``, ``escalate_below`` also ``value`` (a value
answer's written readout has no calibration leaf yet) (ZT-603 phase 3b; 0-100: an
``options.mode: "adaptive"`` criterion escalates when its readout's
confidence is under it; every leaf left out is filled with the default at
load) — and ``prefill`` (null = none): whether a hits readout may write the
number out and resolve the digit branches it did not write by prefilled
continuations (``extra_body``, ``min_mass``, ``max_calls``, ``end_tokens``;
set per entry only after the box probe passed for it). Readers ask through
``FastConfig.calibration_for`` / ``escalate_below_for`` / ``calibrated``,
never by indexing. ``ModelSpec.fast_body`` builds the request,
``ModelSpec.prefill_body`` a continuation. No block = fast and adaptive are
a 400 on that entry; nothing branches on a model name. Load refuses a
reserved key in ``fast.extra_body`` (as in ``confidence.logprobs.request``,
plus ``logprobs`` / ``top_logprobs``, and the two prefill keys any
``extra_body`` refuses), ``top_logprobs`` under 11, a ``max_unseen_mass`` of
0 (it would cap every readout), an unknown calibration or escalate_below
key, a threshold outside 0-100, and a ``prefill`` whose ``min_mass`` is not
under ``max_unseen_mass``. The defaults, that floor (11) and the bounds are
``config.py`` § Fast mode.

**The escalation model.** ``CLASSIFIER_ESCALATION_MODEL`` names the ONE entry
an adaptive criterion escalates to (its reasoned scoring call); unset is the
default. It is read by :func:`parse_registry` from the env mapping it is
given (the same one the keys come from), decided on static facts only — an
id that is not an entry stops the container, and nothing resolves a host at
load. It may be an external entry (Claude): the operator designates it, and
``GET /models`` reports it as ``escalation: {id, host, authenticated,
available}``. Unavailable (its key unset), ``startup_check`` warns and
adaptive is a 400 at submit.

Process flow position: a leaf of the ``llm`` package — it imports no other
classifier module but ``logger`` and ``config`` (the ``confidence:`` and
``fast:`` blocks' defaults; ``config`` imports only the standard library and
``common.net``),
so ``config``-level code (``db``'s pool size) can ask it for the total
concurrency without an import cycle.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, Mapping, Optional
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from common.jobs.limits import ConcurrencyLimit
from common.logprobs import TRIM_CHARS

from config import (
    CONFIDENCE_DEFAULT_HEADLINE,
    CONFIDENCE_DEFAULT_METHOD,
    CONFIDENCE_FALLBACK,
    CONFIDENCE_LOGPROBS_DEFAULT_ENTRIES_PATH,
    CONFIDENCE_LOGPROBS_DEFAULT_MIN_COVERAGE,
    CONFIDENCE_LOGPROBS_DEFAULT_NUMBER_TOKENS,
    CONFIDENCE_LOGPROBS_DEFAULT_REQUEST,
    CONFIDENCE_LOGPROBS_DEFAULT_TOP_KEY,
    CONFIDENCE_SAMPLING_DEFAULT_N,
    CONFIDENCE_SAMPLING_DEFAULT_VIA,
    CONFIDENCE_SAMPLING_MAX_N,
    CONFIDENCE_SAMPLING_MIN_N,
    ESCALATE_BELOW_MAX,
    ESCALATE_BELOW_MIN,
    ESCALATION_MODEL_ENV,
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
    LABEL_KINDS,
)
from logger import logger

# The checked-in registry. The container bind-mounts the box's copy over this
# exact path (/app/ai/classifier/models.yaml), so code, tests and the
# container all read "the file next to the package".
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "models.yaml"

# The call kinds a budget is set per. "box" covers all three box-loop calls
# (ask, refine, verify) — they answer ~60 tokens of JSON each.
TOKEN_KINDS: tuple[str, ...] = ("score", "box", "select", "describe")
# A body kind that spends another kind's budget: a reasoned hits or label answer
# (call kind "answer", llm/answers.py) is a scoring call's size — reasoning
# plus a short JSON answer — so it uses max_tokens.score. It is NOT a score
# body: no confidence request (logprobs / n) rides on it. MaxTokens,
# models.yaml and GET /models max_tokens do not change.
BODY_BUDGET_KIND: dict[str, str] = {"answer": "score"}

# The body keys that make the server continue a prefilled final assistant
# message (config.FAST_PREFILL_DEFAULT_BODY): only fast.prefill.extra_body sets
# them — an extra_body that did would turn every request into a continuation.
_PREFILL_KEYS = frozenset(FAST_PREFILL_DEFAULT_BODY)

# Body keys the prompt builders own. extra_body may not set them: a silent
# override of the model name or the token budget is exactly the kind of drift
# a validated file is for.
_RESERVED_BODY_KEYS = frozenset({
    "model", "messages", "max_tokens", "max_completion_tokens", "response_format",
}) | _PREFILL_KEYS

# chat_template_kwargs keys that set a reasoning depth (Muse Glimmer's, the
# qwen family's). A system_line model may not also send one of these.
_REASONING_KWARGS = frozenset({"reasoning_strength", "reasoning_effort"})

# A model id is a metrics label value and a URL-ish token in error messages.
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class RegistryError(RuntimeError):
    """``models.yaml`` cannot be served — the container must not start."""


# ---------------------------------------------------------------------------
# The file's schema
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReasoningConfig(_Strict):
    """How an entry's reasoning depth reaches the model."""

    style: Literal["chat_template_kwargs", "system_line", "none"] = "none"
    key: Optional[str] = Field(
        default=None, description="The chat_template_kwargs variable (chat_template_kwargs only)."
    )
    value: Optional[str] = Field(
        default=None,
        description="chat_template_kwargs: the variable's value. system_line: the whole line.",
    )

    @model_validator(mode="after")
    def _shape(self) -> "ReasoningConfig":
        if self.style == "chat_template_kwargs":
            if not self.key or not self.value:
                raise ValueError("style chat_template_kwargs needs both `key` and `value`")
        elif self.style == "system_line":
            if self.key is not None:
                raise ValueError("style system_line takes only `value` (the whole line), no `key`")
            if not self.value or not self.value.strip():
                raise ValueError("style system_line needs `value`: the line to append")
        elif self.key is not None or self.value is not None:
            raise ValueError("style none takes no `key` / `value`")
        return self


class MaxTokens(_Strict):
    """The completion budget per call kind."""

    score: int = Field(ge=16)
    box: int = Field(ge=16)
    select: int = Field(ge=16)
    describe: int = Field(ge=16)


# ── confidence: how an entry's confidence signal is measured ─────────────
#
# Per-model CONFIGURATION, never per-model code: token probabilities are not
# universal (Claude and OpenAI reasoning models have none; some providers
# ignore the parameter, cap it, or 400 on it), so each entry declares how its
# signal is acquired and every knob has a default. An entry without the block
# is `method: stated` — nothing extra is requested, which is safe on any
# provider. What each method produces is `llm.confidence`'s job; the request
# body changes (score calls only) are `ModelSpec.body`'s. The defaults, and
# the bounds of sampling.n, are config.py § Measured confidence
# (CONFIDENCE_*); an entry's own value wins. The Literals stay written out.

CONFIDENCE_METHODS: tuple[str, ...] = ("logprobs", "sampling", "stated")

# The calibration signals each method produces — a calibration's `signal`
# must be one its entry's method can feed (llm.confidence computes them):
#   stated               the model's own 0-100 number / 100
#   verdict_probability  the probability mass on the reported verdict's band
#   certainty            1 - entropy / log2(10) of the score distribution
#   agreement            the share of samples with the majority verdict
SIGNALS_BY_METHOD: dict[str, tuple[str, ...]] = {
    "stated": ("stated",),
    "logprobs": ("stated", "verdict_probability", "certainty"),
    "sampling": ("stated", "verdict_probability", "certainty", "agreement"),
}

# Body keys a confidence block may not set on top of the reserved ones: the
# merged chat_template_kwargs (reasoning lives there), streaming (the client
# reads one JSON body), and `n` (only sampling sets it, from `sampling.n`).
_CONFIDENCE_RESERVED = _RESERVED_BODY_KEYS | {"chat_template_kwargs", "stream", "n"}


def _refuse_reserved(where: str, body: dict[str, Any]) -> None:
    reserved = sorted(_CONFIDENCE_RESERVED & set(body))
    if reserved:
        raise ValueError(
            f"{where} may not set {reserved} — the prompt builders own model / messages / "
            "the token field / response_format / chat_template_kwargs, the client reads "
            "one non-streamed body, and `n` comes from confidence.sampling.n"
        )


class LogprobsConfig(_Strict):
    """``confidence.logprobs`` — reading the score's token distribution."""

    request: dict[str, Any] = Field(
        default_factory=lambda: dict(CONFIDENCE_LOGPROBS_DEFAULT_REQUEST),
        description="Merged into the SCORE request body only — whatever this provider's API wants.",
    )
    entries_path: str = Field(
        default=CONFIDENCE_LOGPROBS_DEFAULT_ENTRIES_PATH, min_length=1,
        description="Dotted path to the [{token, logprob, <top_key>}] list in the response.",
    )
    top_key: str = Field(default=CONFIDENCE_LOGPROBS_DEFAULT_TOP_KEY, min_length=1)
    number_tokens: Literal["auto", "single", "digits"] = CONFIDENCE_LOGPROBS_DEFAULT_NUMBER_TOKENS
    min_coverage: float = Field(default=CONFIDENCE_LOGPROBS_DEFAULT_MIN_COVERAGE, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _body(self) -> "LogprobsConfig":
        _refuse_reserved("confidence.logprobs.request", self.request)
        return self


class SamplingConfig(_Strict):
    """``confidence.sampling`` — the empirical distribution of n answers."""

    n: int = Field(
        default=CONFIDENCE_SAMPLING_DEFAULT_N,
        ge=CONFIDENCE_SAMPLING_MIN_N,
        le=CONFIDENCE_SAMPLING_MAX_N,
    )
    via: Literal["n_param", "repeat"] = CONFIDENCE_SAMPLING_DEFAULT_VIA
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _body(self) -> "SamplingConfig":
        _refuse_reserved("confidence.sampling.extra_body", self.extra_body)
        return self


class CalibrationConfig(_Strict):
    """``confidence.calibration`` — a fitted curve from one signal to a 0-100
    "right this often" number (``bin/confidence_calibration.py`` prints it)."""

    signal: Literal["stated", "verdict_probability", "certainty", "agreement"]
    points: list[tuple[float, float]] = Field(min_length=1)
    n: Optional[int] = Field(default=None, ge=0)
    fitted_on: Optional[str] = None
    ground_truth: Optional[str] = None

    @field_validator("points")
    @classmethod
    def _monotone(cls, points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        for x, y in points:
            if not (0.0 <= x <= 1.0) or not (0.0 <= y <= 100.0):
                raise ValueError(
                    f"calibration points are [x, y] with x in [0, 1] and y in [0, 100]; "
                    f"got [{x}, {y}]"
                )
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if x1 < x0 or y1 < y0:
                raise ValueError(
                    "calibration points must be non-decreasing in both x and y "
                    f"(isotonic); [{x0}, {y0}] is followed by [{x1}, {y1}]"
                )
        return points


class ConfidenceConfig(_Strict):
    """An entry's ``confidence:`` block. Every knob has a default; no block at
    all is ``method: stated``."""

    method: Literal["logprobs", "sampling", "stated"] = CONFIDENCE_DEFAULT_METHOD
    logprobs: LogprobsConfig = Field(default_factory=LogprobsConfig)
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    fallback: Literal["stated"] = CONFIDENCE_FALLBACK
    headline: Literal["stated", "calibrated"] = CONFIDENCE_DEFAULT_HEADLINE
    calibration: Optional[CalibrationConfig] = None

    @model_validator(mode="after")
    def _consistent(self) -> "ConfidenceConfig":
        if self.headline == "calibrated" and self.calibration is None:
            raise ValueError(
                "confidence.headline: calibrated needs confidence.calibration (signal + "
                "points) — fit one with bin/confidence_calibration.py; until then keep "
                "headline: stated"
            )
        if self.calibration is not None:
            produced = SIGNALS_BY_METHOD[self.method]
            if self.calibration.signal not in produced:
                raise ValueError(
                    f"confidence.calibration.signal {self.calibration.signal!r} is not one "
                    f"method {self.method!r} produces ({list(produced)})"
                )
        return self

    def score_body(self) -> dict[str, Any]:
        """What a SCORE request adds for this method (the other kinds add nothing)."""
        if self.method == "logprobs":
            return dict(self.logprobs.request)
        if self.method == "sampling":
            out = dict(self.sampling.extra_body)
            if self.sampling.via == "n_param":
                out["n"] = int(self.sampling.n)
            return out
        return {}

    @property
    def slots(self) -> int:
        """Slots of the model's limit ONE score request holds: n for
        ``sampling`` via ``n_param`` (n sequences on the server), else 1."""
        if self.method == "sampling" and self.sampling.via == "n_param":
            return int(self.sampling.n)
        return 1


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
# `max_unseen_mass` (llm.client.call_readout / call_hits_readout).
# The defaults, the top_logprobs floor and the alphabet are config.py § Fast
# mode (FAST_DEFAULT_*, FAST_MIN_TOP_LOGPROBS, FAST_MIN_ALPHABET,
# FAST_PREFILL_DEFAULT_*); an entry's own value wins.

# One fast.escalate_below value: the 0-100 readout confidence under which an
# adaptive criterion escalates (config.ESCALATE_BELOW_MIN / _MAX).
EscalateBelow = Annotated[int, Field(ge=ESCALATE_BELOW_MIN, le=ESCALATE_BELOW_MAX)]

# Body keys fast.extra_body may not set: the confidence block's reserved keys
# (model / messages / the token field / response_format / chat_template_kwargs
# — its own field below — stream / n, the two prefill keys) plus the two a
# readout owns.
_FAST_RESERVED = _CONFIDENCE_RESERVED | {"logprobs", "top_logprobs"}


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
    box loop's fast verify readout (``config.FAST_VERIFY_CALIBRATION``; no answer type, so no
    ``escalate_below``). A key left out = uncalibrated (the raw readout is read)."""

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
    ``config.FAST_DEFAULT_ESCALATE_BELOW`` (filled in at load). A fitted ``rating`` threshold
    holds for the default bands only (a non-default rating pass block sends its own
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
                    "At least config.FAST_MIN_ALPHABET characters, each once, none a digit, "
                    "whitespace or a bracket / punctuation the matcher trims.",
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
                    "config.FAST_DEFAULT_ESCALATE_BELOW (filled in at load).",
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
        ``config.FAST_VERIFY_CALIBRATION`` (``"verify"``, no kind), the box loop's fast verify
        readout's — or None.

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


class ModelEntry(_Strict):
    """One ``models:`` entry, as written in the file."""

    description: str = Field(min_length=1)
    url: str
    served_name: str = Field(min_length=1)
    api_key_env: Optional[str] = None
    api_key_header: str = Field(default="Authorization", min_length=1)
    vision: bool
    max_images_per_prompt: Optional[int] = Field(default=None, ge=0)
    reasoning: Optional[ReasoningConfig] = None
    extra_body: dict[str, Any] = Field(default_factory=dict)
    json_mode: bool = True
    token_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    max_tokens: MaxTokens
    timeout_s: float = Field(gt=0)
    max_concurrent: int = Field(ge=1)
    text_char_budget: int = Field(ge=0)
    confidence: ConfidenceConfig = Field(default_factory=ConfidenceConfig)
    fast: Optional[FastConfig] = None

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"url must be a full http:// or https:// URL, got {value!r}")
        return value.strip()

    @field_validator("api_key_env")
    @classmethod
    def _env_name(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not _ENV_NAME_RE.match(value):
            raise ValueError(f"api_key_env must be an environment variable NAME, got {value!r}")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "ModelEntry":
        if self.vision:
            if self.max_images_per_prompt is None:
                self.max_images_per_prompt = 1
            if self.max_images_per_prompt < 1:
                raise ValueError("a vision model takes at least one image per prompt")
        else:
            if self.max_images_per_prompt not in (None, 0):
                raise ValueError("a text-only model (vision: false) takes 0 images per prompt")
            self.max_images_per_prompt = 0
        reserved = sorted(_RESERVED_BODY_KEYS & set(self.extra_body))
        if reserved:
            raise ValueError(
                f"extra_body may not set {reserved} — model is served_name, the token "
                "field is token_param / max_tokens, response_format is json_mode"
            )
        kwargs = self.extra_body.get("chat_template_kwargs")
        if kwargs is not None and not isinstance(kwargs, dict):
            raise ValueError("extra_body.chat_template_kwargs must be a mapping")
        kwargs = kwargs or {}
        reasoning = self.reasoning or ReasoningConfig()
        if reasoning.style == "chat_template_kwargs" and reasoning.key in kwargs:
            raise ValueError(
                f"the reasoning key {reasoning.key!r} is set twice — in `reasoning` and in "
                "extra_body.chat_template_kwargs; keep it in `reasoning` only"
            )
        if reasoning.style == "system_line":
            clash = sorted(_REASONING_KWARGS & set(kwargs))
            if clash:
                raise ValueError(
                    f"reasoning style system_line together with chat_template_kwargs {clash}: "
                    "a model gets its reasoning depth one way, not both"
                )
        if self.confidence.slots > self.max_concurrent:
            raise ValueError(
                f"confidence.sampling.n {self.confidence.slots} via n_param holds "
                f"{self.confidence.slots} slots of max_concurrent {self.max_concurrent} per "
                "score call (n sequences on the server) — raise max_concurrent, lower n, "
                "or use via: repeat"
            )
        return self


class RegistryFile(_Strict):
    """The whole file."""

    default: str = Field(min_length=1)
    models: dict[str, ModelEntry] = Field(min_length=1)

    @field_validator("models")
    @classmethod
    def _ids(cls, models: dict[str, ModelEntry]) -> dict[str, ModelEntry]:
        bad = [m for m in models if not _ID_RE.match(m)]
        if bad:
            raise ValueError(
                f"model ids must be 1-64 of letters, digits, '.', '_', '-' (starting with a "
                f"letter or digit); got {bad}"
            )
        return models

    @model_validator(mode="after")
    def _known_default(self) -> "RegistryFile":
        if self.default not in self.models:
            raise ValueError(
                f"default {self.default!r} is not one of the models ({sorted(self.models)})"
            )
        return self


# ---------------------------------------------------------------------------
# The runtime objects
# ---------------------------------------------------------------------------


@dataclass(eq=False)
class ModelSpec:
    """One loaded registry entry.

    ``_headers`` carries the resolved API key and is the ONLY place it lives;
    it is excluded from ``repr`` and never part of ``public()``.
    """

    id: str
    description: str
    url: str
    served_name: str
    vision: bool
    max_images_per_prompt: int
    reasoning: dict[str, Any]
    extra_body: dict[str, Any]
    json_mode: bool
    token_param: str
    max_tokens: dict[str, int]
    timeout_s: float
    max_concurrent: int
    text_char_budget: int
    api_key_env: Optional[str] = None
    api_key_header: str = "Authorization"
    available: bool = True
    unavailable_reason: Optional[str] = None
    # The parsed `confidence:` block (defaults = method stated). Read by
    # body() for score calls, by llm.client (what to extract) and by
    # llm.confidence (the signals, the headline).
    confidence: ConfidenceConfig = field(default_factory=ConfidenceConfig)
    # The parsed `fast:` block, or None (fast / adaptive are then a 400 on
    # this entry). Read by fast_body(), llm.client.call_readout (top_logprobs,
    # min_coverage, max_unseen_mass), llm.prompts (strip_markers) and
    # analysis.llm_eval (calibration, escalate_below).
    fast: Optional[FastConfig] = None
    _headers: dict[str, str] = field(default_factory=dict, repr=False)
    limit: ConcurrencyLimit = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.limit = ConcurrencyLimit(self.max_concurrent, name=f"llm:{self.id}")

    # ── What a request needs ──────────────────────────────────────────────
    def headers(self) -> dict[str, str]:
        """The request headers (the auth header when the entry has a key)."""
        return dict(self._headers)

    @property
    def authenticated(self) -> bool:
        return self.api_key_env is not None

    @property
    def reasoning_line(self) -> Optional[str]:
        """The system-prompt line a ``system_line`` model gets, else None."""
        if self.reasoning.get("style") == "system_line":
            return self.reasoning.get("value")
        return None

    def body(self, messages: list[dict], kind: str, *, reasoning: bool = True) -> dict[str, Any]:
        """A chat-completion request body for one call of ``kind``.

        Key order is model, messages, the token field, response_format, then
        the extras — the order the builders always produced, so a request is
        recognisable in a log. ``chat_template_kwargs`` is the extras' own
        merged with the reasoning variable (a clash was refused at load).

        A ``score`` call also carries what the entry's ``confidence.method``
        asks for (``ConfidenceConfig.score_body``: the logprobs request, or
        ``n`` plus the sampling extras), after ``extra_body`` so a sampling
        override wins for the score call alone. Box, select and describe
        bodies never change. An ``answer`` call (a reasoned hits or label answer)
        spends the ``score`` budget (``BODY_BUDGET_KIND``) and carries no
        confidence request — it is never measured.

        ``reasoning=False`` is the box loop's FAST ask and grid refine
        (``options.boxes.mode: "fast"``, ``llm.prompts.build_bbox_prompt(style=
        "fast")``): the same ``box`` body — key order, ``max_tokens.box``,
        ``response_format`` (the entry's ``json_mode``; the box probe showed it
        works with reasoning off) and the entry's ``extra_body`` — with
        reasoning turned off as :meth:`fast_body` turns it off:
        ``chat_template_kwargs`` is the entry's own WITHOUT its reasoning key,
        then ``fast.chat_template_kwargs`` merged LAST. No logprobs, no ``n``
        change, the entry's own sampling. The default (``True``) is the body
        every reasoned call always had, byte for byte.

        Raises:
            ValueError: ``reasoning=False`` on an entry with no ``fast:`` block,
                or for a ``kind`` other than ``box``.
        """
        if not reasoning:
            if self.fast is None:
                raise ValueError(f"model {self.id!r} has no fast block in models.yaml")
            if kind != "box":
                raise ValueError(
                    f"a body with reasoning off is the box loop's fast ask (kind 'box'), not {kind!r}"
                )
        out: dict[str, Any] = {
            "model": self.served_name,
            "messages": messages,
            self.token_param: int(self.max_tokens[BODY_BUDGET_KIND.get(kind, kind)]),
        }
        if self.json_mode:
            out["response_format"] = {"type": "json_object"}
        extra = {k: v for k, v in self.extra_body.items() if k != "chat_template_kwargs"}
        out.update(extra)
        if kind == "score":
            out.update(self.confidence.score_body())
        kwargs = dict(self.extra_body.get("chat_template_kwargs") or {})
        if reasoning:
            if self.reasoning.get("style") == "chat_template_kwargs":
                kwargs[self.reasoning["key"]] = self.reasoning["value"]
        else:
            if self.reasoning.get("style") == "chat_template_kwargs":
                kwargs.pop(self.reasoning["key"], None)
            kwargs.update(self.fast.chat_template_kwargs)
        if kwargs:
            out["chat_template_kwargs"] = kwargs
        return out

    def fast_body(self, messages: list[dict], *, max_tokens: int = 1) -> dict[str, Any]:
        """A READOUT request body (``options.mode: "fast"``): one token, or
        — a label answer's number code, a hits count — ``max_tokens`` (the code's
        width + ``config.FAST_CODES_EXTRA_TOKENS``, ``llm.answers.ReadoutScheme``;
        a hits readout's ``llm.answers.HitsScheme.max_tokens``).

        Beside :meth:`body`, from the entry's ``fast:`` block:

          * the token field is set to ``max_tokens`` directly (default 1;
            ``MaxTokens`` refuses budgets under 16 — this is not a budget, it
            is the answer);
          * no ``response_format`` (the answer is one bare token, not JSON),
            no sampling ``n`` (an ``n`` in ``extra_body`` is dropped) and none
            of the ``confidence`` request keys;
          * the entry's ``extra_body`` (minus ``chat_template_kwargs`` and
            ``n``), then ``logprobs: true, top_logprobs: fast.top_logprobs``,
            then ``fast.extra_body`` (default ``{temperature: 0}``);
          * ``chat_template_kwargs`` = the entry's own, WITHOUT its reasoning
            key (``reasoning.key`` — a reasoning depth would turn thinking back
            on), then ``fast.chat_template_kwargs`` merged LAST (the switch
            that turns reasoning off, e.g. ``enable_thinking: false``).

        Key order is model, messages, the token field, the extras, logprobs,
        top_logprobs, the fast extras, chat_template_kwargs.

        Raises:
            ValueError: The entry has no ``fast:`` block, or ``max_tokens``
                is under 1.
        """
        if self.fast is None:
            raise ValueError(f"model {self.id!r} has no fast block in models.yaml")
        if isinstance(max_tokens, bool) or int(max_tokens) < 1:
            raise ValueError(f"a readout writes at least one token, got max_tokens {max_tokens!r}")
        out: dict[str, Any] = {
            "model": self.served_name,
            "messages": messages,
            self.token_param: int(max_tokens),
        }
        out.update({
            k: v for k, v in self.extra_body.items() if k not in ("chat_template_kwargs", "n")
        })
        out["logprobs"] = True
        out["top_logprobs"] = int(self.fast.top_logprobs)
        out.update(self.fast.extra_body)
        kwargs = dict(self.extra_body.get("chat_template_kwargs") or {})
        if self.reasoning.get("style") == "chat_template_kwargs":
            kwargs.pop(self.reasoning["key"], None)
        kwargs.update(self.fast.chat_template_kwargs)
        if kwargs:
            out["chat_template_kwargs"] = kwargs
        return out

    def prefill_body(self, messages: list[dict], text: str, *, max_tokens: int) -> dict[str, Any]:
        """A hits readout's CONTINUATION body (``llm.client.call_hits_readout``): the same
        messages as its first readout plus a final assistant message ``text`` — the EXACT
        generated text of the open branch it resolves, lead included (``"[4"``, ``"12"``) — as
        :meth:`fast_body` builds it, with ``fast.prefill.extra_body`` (which makes the server
        continue that message) merged after the fast extras, before
        ``chat_template_kwargs``.

        Raises:
            ValueError: The entry has no ``fast.prefill`` block, or ``text`` is empty or starts
                with whitespace (the chat template trims message content, so such a prefix
                would condition the continuation on another context).
        """
        if self.fast is None or self.fast.prefill is None:
            raise ValueError(f"model {self.id!r} has no fast.prefill block in models.yaml")
        if not text or text[0].isspace():
            raise ValueError(f"a continuation's prefill must not be empty or start with whitespace: {text!r}")
        body = self.fast_body([*messages, {"role": "assistant", "content": text}], max_tokens=max_tokens)
        kwargs = body.pop("chat_template_kwargs", None)
        body.update(self.fast.prefill.extra_body)
        if kwargs is not None:
            body["chat_template_kwargs"] = kwargs
        return body

    # ── What it supports ──────────────────────────────────────────────────
    @property
    def supports_boxes(self) -> bool:
        return self.vision

    @property
    def supports_references(self) -> bool:
        return self.vision and self.max_images_per_prompt >= 2

    @property
    def supports_contrastive(self) -> bool:
        return self.vision and self.max_images_per_prompt >= 3

    @property
    def supports_fast(self) -> bool:
        """Whether ``options.mode: "fast"`` may run here (a ``fast:`` block)."""
        return self.fast is not None

    def public(self) -> dict[str, Any]:
        """The GET /models entry. Never a key value — only whether there is one.

        ``fast`` is null without a ``fast:`` block, else ``{top_logprobs,
        min_coverage, max_unseen_mass, alphabet, label_cap, calibrated: {rating, hits,
        label: {yesno, choice, levels}, value, verify} (booleans; value always false),
        escalate_below: {rating, hits, label: {…}, value} (0-100),
        prefill: null | {min_mass, max_calls, end_tokens}}`` — never the body extras."""
        parts = urlsplit(self.url)
        return {
            "id": self.id,
            "description": self.description,
            "served_name": self.served_name,
            "endpoint": {"scheme": parts.scheme, "host": parts.hostname, "port": parts.port},
            "authenticated": self.authenticated,
            "available": self.available,
            "unavailable_reason": self.unavailable_reason,
            "vision": self.vision,
            "max_images_per_prompt": self.max_images_per_prompt,
            "supports": {
                "boxes": self.supports_boxes,
                "references": self.supports_references,
                "contrastive_references": self.supports_contrastive,
                "text_only_scoring": not self.vision,
                "fast": self.supports_fast,
            },
            "reasoning": dict(self.reasoning),
            "text_char_budget": self.text_char_budget,
            "max_tokens": dict(self.max_tokens),
            "timeout_s": self.timeout_s,
            "max_concurrent": self.max_concurrent,
            "in_flight": self.limit.in_flight,
            # How detail.confidence is measured and whether the headline is
            # calibrated — not the points, not the request body.
            "confidence": {
                "method": self.confidence.method,
                "headline": self.confidence.headline,
                "calibrated": self.confidence.calibration is not None,
            },
            # The one-token readout (options.mode "fast" / "adaptive"): null =
            # not here.
            "fast": self.fast.public() if self.fast is not None else None,
        }

    def where(self) -> dict[str, Any]:
        """``{id, host, authenticated, available}`` — where a request to this
        entry goes (GET /models ``escalation``)."""
        return {
            "id": self.id,
            "host": urlsplit(self.url).hostname,
            "authenticated": self.authenticated,
            "available": self.available,
        }


class Registry:
    """The loaded entries, by id, the default and the escalation model.

    ``escalation`` (``escalation_id``) is the ONE entry an ``options.mode:
    "adaptive"`` criterion escalates to — ``CLASSIFIER_ESCALATION_MODEL``
    (``config.ESCALATION_MODEL_ENV``), read by :func:`parse_registry`; None
    here means the default. It is the same ``ModelSpec`` as its entry, so it
    shares that entry's ``ConcurrencyLimit`` (and ``db.pool_max`` does not
    change). It may be unavailable (its key unset): adaptive is then a 400 at
    submit (``api.schemas.check_model_rules``)."""

    def __init__(
        self,
        models: dict[str, ModelSpec],
        default: str,
        *,
        path: Optional[Path] = None,
        escalation: Optional[str] = None,
    ):
        self.models = dict(models)
        self.default_id = default
        self.path = path
        self.escalation_id = escalation or default

    @property
    def default(self) -> ModelSpec:
        return self.models[self.default_id]

    @property
    def escalation(self) -> ModelSpec:
        """The entry an adaptive criterion escalates to (the default when
        ``CLASSIFIER_ESCALATION_MODEL`` is unset)."""
        return self.models[self.escalation_id]

    def ids(self) -> list[str]:
        return list(self.models)

    def get(self, model_id: str) -> ModelSpec:
        """The entry; KeyError for an unknown id."""
        return self.models[model_id]

    def resolve(self, model_id: Optional[str]) -> ModelSpec:
        """``model_id``'s entry, or the default for None.

        An id that is no longer in the registry (the file changed between a
        job's submit and its run) falls back to nothing: KeyError, which the
        caller's unit turns into ``status: "error"``.
        """
        if model_id is None:
            return self.default
        try:
            return self.models[model_id]
        except KeyError:
            raise KeyError(
                f"model {model_id!r} is not in the registry any more "
                f"(models: {self.ids()})"
            ) from None

    def check_selectable(self, model_id: str) -> ModelSpec:
        """The entry a request may select. Raises ValueError (a 400) for an
        unknown or unavailable id, naming the valid ones."""
        spec = self.models.get(model_id)
        if spec is None:
            raise ValueError(
                f"unknown model {model_id!r}; valid models: {self.ids()} (GET /models)"
            )
        if not spec.available:
            raise ValueError(f"model {model_id!r} is unavailable: {spec.unavailable_reason}")
        return spec

    def fast_ids(self) -> list[str]:
        """The ids ``options.mode: "fast"`` (and the readout of ``"adaptive"``)
        may run on: entries with a ``fast:`` block that are available, in file
        order."""
        return [mid for mid, spec in self.models.items() if spec.supports_fast and spec.available]

    def box_fast_ids(self) -> list[str]:
        """The ids ``options.boxes.mode: "fast"`` (the box loop with reasoning off) may run
        on: entries with a ``fast:`` block AND vision (the loop asks about images), that
        are available, in file order — the ones ``config.BOX_MODE_NO_FAST_BLOCK`` names and
        GET /criterion-types ``box_loop.mode.fast_models`` lists."""
        return [mid for mid, spec in self.models.items()
                if spec.supports_fast and spec.supports_boxes and spec.available]

    def prefill_ids(self) -> list[str]:
        """The ids a hits readout may write the number out on (``fast.prefill``), available,
        in file order — the ones ``config.HITS_NEEDS_PREFILL`` names."""
        return [mid for mid, spec in self.models.items()
                if spec.fast is not None and spec.fast.prefill is not None and spec.available]

    def total_concurrency(self) -> int:
        """Σ max_concurrent — every request slot the registry can hold at once.
        The escalation model is one of the entries, counted once."""
        return sum(spec.max_concurrent for spec in self.models.values())

    def public(self) -> dict[str, Any]:
        """The GET /models payload: ``{default, escalation: {id, host,
        authenticated, available}, models: [...]}`` — ``escalation`` says
        where an adaptive criterion may send its pages."""
        return {
            "default": self.default_id,
            "escalation": self.escalation.where(),
            "models": [spec.public() for spec in self.models.values()],
        }


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _dotted_host(host: str) -> bool:
    """A host that is an IP literal or a dotted (public / LAN) name — anything
    but a single-label service name on the Docker network or localhost."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." in host


def _format(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        msg = str(err.get("msg", "invalid"))
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


def _build(model_id: str, entry: ModelEntry, env: Mapping[str, str]) -> ModelSpec:
    reasoning = (entry.reasoning or ReasoningConfig()).model_dump(exclude_none=True)
    looks_muse = "muse" in model_id.lower() or "muse" in entry.served_name.lower()
    if reasoning.get("style") == "system_line" and looks_muse:
        raise RegistryError(
            f"models.yaml: {model_id}: reasoning style system_line on Muse Glimmer — its "
            "chat template reads `reasoning_strength`, and a reasoning line in the system "
            "prompt overrides that variable. Use {style: chat_template_kwargs, key: "
            "reasoning_strength, value: <low|medium|high|xhigh>}"
        )
    headers: dict[str, str] = {}
    available, reason = True, None
    if entry.api_key_env is not None:
        host = urlsplit(entry.url).hostname or ""
        if urlsplit(entry.url).scheme == "http" and _dotted_host(host):
            raise RegistryError(
                f"models.yaml: {model_id}: api_key_env {entry.api_key_env} on plain "
                f"http:// to {host!r} would send the key in clear text — use https, or a "
                "service name on ai_shared"
            )
        key = (env.get(entry.api_key_env) or "").strip()
        if not key:
            available = False
            reason = (
                f"its API key variable {entry.api_key_env} is not set in the container "
                f"environment (list it in docker-compose.classifier.yml as "
                f"`- {entry.api_key_env}=${{{entry.api_key_env}:-}}` and set it in .env)"
            )
        elif entry.api_key_header.lower() == "authorization":
            headers[entry.api_key_header] = f"Bearer {key}"
        else:
            headers[entry.api_key_header] = key
    return ModelSpec(
        id=model_id,
        description=" ".join(entry.description.split()),
        url=entry.url,
        served_name=entry.served_name,
        vision=entry.vision,
        max_images_per_prompt=int(entry.max_images_per_prompt or 0),
        reasoning=reasoning,
        extra_body=dict(entry.extra_body),
        json_mode=entry.json_mode,
        token_param=entry.token_param,
        max_tokens=entry.max_tokens.model_dump(),
        timeout_s=float(entry.timeout_s),
        max_concurrent=int(entry.max_concurrent),
        text_char_budget=int(entry.text_char_budget),
        api_key_env=entry.api_key_env,
        api_key_header=entry.api_key_header,
        available=available,
        unavailable_reason=reason,
        confidence=entry.confidence,
        fast=entry.fast,
        _headers=headers,
    )


def parse_registry(
    data: Any, *, env: Optional[Mapping[str, str]] = None, path: Optional[Path] = None
) -> Registry:
    """A parsed YAML document → ``Registry``. Raises ``RegistryError``.

    ``env`` (default ``os.environ``) gives each entry's API key and
    ``CLASSIFIER_ESCALATION_MODEL`` (``config.ESCALATION_MODEL_ENV``): the
    entry adaptive criteria escalate to — unset or empty is the default; an
    id that is not an entry is a ``RegistryError``. Every check here is on
    STATIC facts — the file and the env mapping: nothing resolves a host or
    opens a connection (the image build and the offline test registries
    call this, and a DNS lookup would fail them whenever the target is
    down). An unavailable escalation entry loads; ``startup_check`` warns."""
    env = os.environ if env is None else env
    where = str(path) if path else "models.yaml"
    try:
        parsed = RegistryFile.model_validate(data)
    except ValidationError as exc:
        raise RegistryError(f"{where} is not a valid model registry: {_format(exc)}") from None
    specs = {mid: _build(mid, entry, env) for mid, entry in parsed.models.items()}
    escalation = (env.get(ESCALATION_MODEL_ENV) or "").strip() or None
    if escalation is not None and escalation not in specs:
        raise RegistryError(
            f"{ESCALATION_MODEL_ENV}={escalation!r} names no entry in {where} (models: "
            f"{list(specs)}) — set it to one of them, or leave it empty for the default "
            f"{parsed.default!r}"
        )
    registry = Registry(specs, parsed.default, path=path, escalation=escalation)
    if not registry.default.available:
        raise RegistryError(
            f"{where}: the default model {parsed.default!r} is unavailable — "
            f"{registry.default.unavailable_reason}; every request without a `model` "
            "would fail"
        )
    return registry


def load_registry(
    path: Optional[Path | str] = None, *, env: Optional[Mapping[str, str]] = None
) -> Registry:
    """Read and validate ``path`` (default: ``DEFAULT_PATH``). Raises ``RegistryError``."""
    path = Path(path) if path is not None else DEFAULT_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegistryError(f"cannot read the model registry {path}: {exc}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RegistryError(f"{path} is not valid YAML: {exc}") from None
    return parse_registry(data, env=env, path=path)


_registry: Optional[Registry] = None


def get_registry() -> Registry:
    """The process-wide registry, loaded from ``DEFAULT_PATH`` on first use."""
    global _registry
    if _registry is None:
        _registry = load_registry()
    return _registry


def use_registry(registry: Optional[Registry]) -> Optional[Registry]:
    """Swap the process-wide registry (tests); returns the previous one.
    ``None`` makes the next ``get_registry()`` reload the file."""
    global _registry
    previous, _registry = _registry, registry
    return previous


def startup_check() -> Registry:
    """Load the registry (raising ``RegistryError`` for a bad file or an
    unknown ``CLASSIFIER_ESCALATION_MODEL``), log what loaded — the default
    marked ``[default]``, the escalation model ``[escalation]`` — and warn when
    the escalation model is unavailable (adaptive criteria are then refused at
    submit)."""
    registry = get_registry()
    for spec in registry.models.values():
        logger.info(
            "models: %s%s%s → %s (%s) vision=%s images=%d concurrent=%d timeout=%gs "
            "confidence=%s/%s fast=%s%s",
            spec.id, " [default]" if spec.id == registry.default_id else "",
            " [escalation]" if spec.id == registry.escalation_id else "",
            urlsplit(spec.url).hostname, spec.served_name, spec.vision,
            spec.max_images_per_prompt, spec.max_concurrent, spec.timeout_s,
            spec.confidence.method, spec.confidence.headline,
            f"top{spec.fast.top_logprobs}" if spec.fast is not None else "no",
            "" if spec.available else f" UNAVAILABLE: {spec.unavailable_reason}",
        )
    escalation = registry.escalation
    if not escalation.available:
        logger.warning(
            "models: the escalation model %s [escalation] (%s) is unavailable — %s; "
            "options.mode 'adaptive' is refused at submit until it is available or %s "
            "names another entry",
            escalation.id, ESCALATION_MODEL_ENV, escalation.unavailable_reason,
            ESCALATION_MODEL_ENV,
        )
    return registry
