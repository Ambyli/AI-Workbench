"""The temperature-calibration grid the bin scripts fit on (CALIBRATION_TEMPERATURE_*)."""

from __future__ import annotations

# The temperatures a log-loss calibration fit tries (bin/confidence_calibration.py's
# rating / choice temperature and its Platt grid's temperature axis,
# bin/grounding_experiment.py --fit-verify): log-spaced from MIN to MAX, 1.0 — the raw
# readout — one of them.
CALIBRATION_TEMPERATURE_MIN: float = 0.25
CALIBRATION_TEMPERATURE_MAX: float = 8.0
CALIBRATION_TEMPERATURE_STEPS: int = 81
CALIBRATION_TEMPERATURE_GRID: tuple[float, ...] = tuple(
    round(CALIBRATION_TEMPERATURE_MIN
          * (CALIBRATION_TEMPERATURE_MAX / CALIBRATION_TEMPERATURE_MIN)
          ** (i / (CALIBRATION_TEMPERATURE_STEPS - 1)), 4)
    for i in range(CALIBRATION_TEMPERATURE_STEPS)
)
