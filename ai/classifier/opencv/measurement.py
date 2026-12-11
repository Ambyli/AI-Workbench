"""The one shape every OpenCV detector returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from scoring import banding
from units import rounding


@dataclass(frozen=True)
class Measurement:
    """One ``detail.measurements`` key: its unit and what it counts."""

    unit: str            # "ratio" (0-1) | "px" | "count" | "variance" | "intensity"
    description: str


@dataclass(frozen=True)
class DetectorSpec:
    """What a detector's ``detail`` contains, declared beside the detector."""

    technique: str
    metric: str
    measurements: dict[str, Measurement]
    thresholds: dict[str, str] = field(default_factory=dict)   # key → meaning
    parameters: tuple[str, ...] = ()
    states: dict[str, str] = field(default_factory=dict)       # state → meaning
    regions: Optional[str] = None                              # what its regions are, or None

    def __post_init__(self) -> None:
        if self.metric not in self.measurements:
            raise ValueError(f"metric {self.metric!r} is not one of the declared measurements")

    def as_dict(self) -> dict[str, Any]:
        """The JSON ``GET /cv-detectors`` serves for this detector."""
        return {
            "technique": self.technique,
            "metric": self.metric,
            "measurements": {
                key: {"unit": m.unit, "description": m.description}
                for key, m in self.measurements.items()
            },
            "thresholds": dict(self.thresholds),
            "parameters": list(self.parameters),
            "states": dict(self.states),
            "regions": self.regions,
        }


def describes(spec: DetectorSpec) -> Callable[[Callable], Callable]:
    """Attach ``spec`` to a detector function as ``fn.spec``; returns it unchanged."""

    def attach(fn: Callable) -> Callable:
        fn.spec = spec  # type: ignore[attr-defined]
        return fn

    return attach


def spec_of(fn: Callable) -> Optional[DetectorSpec]:
    """The declared spec of a detector, or None for one that declares none."""
    return getattr(fn, "spec", None)


def _clean(value: Any) -> Any:
    """Plain JSON numbers: numpy scalars to Python, floats rounded as a detail stores them
    (``units.rounding.rounded``: DETAIL_FLOAT_DECIMALS places)."""
    if hasattr(value, "item") and not isinstance(value, (list, tuple, dict)):
        value = value.item()
    if isinstance(value, float):
        return rounding.rounded(value)
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


def cv_result(
    *,
    detector: str,
    score: int,
    verdict: str,
    confidence: int,
    reason: str,
    metric: str,
    measurements: dict[str, Any],
    thresholds: Optional[dict[str, Any]] = None,
    parameters: Optional[dict[str, Any]] = None,
    state: Optional[str] = None,
    regions: Optional[list[dict]] = None,
) -> dict:
    """Assemble a detector result. ``metric`` must be a key of ``measurements``.

    ``score`` is clamped into ``verdict``'s band (``scoring.banding.score_band``): the
    verdict is the detector's, never changed here.

    Raises:
        KeyError: ``metric`` is not one of the measurements — a detector that
            names a headline number it did not measure is a bug, caught the
            first time it runs.
        ValueError: ``verdict`` is not PASS / MARGINAL / FAIL.
    """
    lo, hi = banding.score_band(verdict)
    measured = _clean(dict(measurements))
    detail: dict[str, Any] = {
        "detector": detector,
        "metric": metric,
        "value": measured[metric],
        "measurements": measured,
        "thresholds": _clean(dict(thresholds or {})),
        "parameters": _clean(dict(parameters or {})),
    }
    if state is not None:
        detail["state"] = state
    result: dict[str, Any] = {
        "score": max(lo, min(hi, int(score))),
        "verdict": verdict,
        "confidence": int(confidence),
        "method": "cv",
        "reason": reason,
        "detail": detail,
    }
    if regions is not None:
        result["regions"] = regions
    return result
