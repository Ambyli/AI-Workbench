"""The confidence: block — ConfidenceConfig and its LogprobsConfig / SamplingConfig /
CalibrationConfig leaves, SIGNALS_BY_METHOD, CONFIDENCE_METHODS.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import Field, field_validator, model_validator

from models._base import _CONFIDENCE_RESERVED, _Strict
from models.settings import (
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
)

# ── confidence: how an entry's confidence signal is measured ─────────────
#
# Per-model CONFIGURATION, never per-model code: token probabilities are not
# universal (Claude and OpenAI reasoning models have none; some providers
# ignore the parameter, cap it, or 400 on it), so each entry declares how its
# signal is acquired and every knob has a default. An entry without the block
# is `method: stated` — nothing extra is requested, which is safe on any
# provider. What each method produces is `llm.confidence`'s job; the request
# body changes (score calls only) are `ModelSpec.body`'s. The defaults, and
# the bounds of sampling.n, are models.settings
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
