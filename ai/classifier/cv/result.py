"""The one shape every OpenCV detector returns.

A detector's measurement used to arrive as a sentence — "Laplacian variance:
412.3 (threshold: 100.0)" — which a caller could only read, not use. Every
detector now builds its result here, so the numbers are data and the sentence
is the ``reason``:

    {
      "score": 1-10, "verdict": "PASS" | "MARGINAL" | "FAIL", "confidence": 0-100,
      "method": "cv",
      "reason": "the same sentence as before, for a person",
      "detail": {
        "detector":     the detector function's name,
        "metric":       the ONE headline number's name,
        "value":        that number,
        "measurements": every number the detector counted, keyed by name,
        "thresholds":   the lines that decide the score / verdict,
        "parameters":   the config values it measured with,
        "state":        a categorical outcome, when there is one
                        ("underexposed" / "normal" / "overexposed", ...)
      },
      "regions": [...]      # feature detectors only
    }

``score`` is always inside its ``verdict``'s band (ZT-603 phase 3b): a detector's
curve decides the verdict and the score's place on the scale, and ``cv_result`` clamps the
score into the default band of the verdict the detector returned (``utils.score_band`` —
PASS 7-10, MARGINAL 4-6, FAIL 1-3). So a cv score never contradicts its own verdict (an
exposure PASS at 3, a vegetation MARGINAL at 9 were possible before), and no verdict moves.

``metric`` / ``value`` are the same two keys on every detector, so a consumer
comparing pages or jobs never has to know which detector ran. Names carry
their unit: ``*_ratio`` is 0-1, ``*_px`` is pixels, ``*_count`` a count.
Pixel figures are in the WORKING image the detector was handed (≤1000 px on
the long side); ``analysis.cv_eval`` adds that frame as ``detail.image``.

What each detector returns is also DECLARED, next to it, with the
``@describes`` decorator: its technique, headline metric, every measurement
key (unit and meaning), threshold and parameter keys, and its possible
states. ``GET /cv-detectors`` serves those declarations, and
``unit-tests/classifier/test_cv_measurements.py`` runs every detector and
fails if its real output uses a key or state its declaration does not list —
so the endpoint cannot drift from the code.

Process flow position: imported by ``cv.quality`` and ``cv.features``; the
specs are read by ``api.introspection``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from config import DETAIL_FLOAT_DECIMALS
from utils import score_band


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
    """Plain JSON numbers: numpy scalars to Python, floats rounded to
    DETAIL_FLOAT_DECIMALS places."""
    if hasattr(value, "item") and not isinstance(value, (list, tuple, dict)):
        value = value.item()
    if isinstance(value, float):
        return round(value, DETAIL_FLOAT_DECIMALS)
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

    ``score`` is clamped into ``verdict``'s band (``utils.score_band``): the
    verdict is the detector's, never changed here.

    Raises:
        KeyError: ``metric`` is not one of the measurements — a detector that
            names a headline number it did not measure is a bug, caught the
            first time it runs.
        ValueError: ``verdict`` is not PASS / MARGINAL / FAIL.
    """
    lo, hi = score_band(verdict)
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
