"""The OpenCV detectors' caller-facing prose: _COVERAGE_THRESHOLDS (what pass_above / marginal_from
mean, shared by the coverage detectors' declarations).
"""

from __future__ import annotations

# The coverage detectors share their threshold vocabulary.
_COVERAGE_THRESHOLDS = {
    "pass_above": "PASS when the ratio is above this",
    "marginal_from": "MARGINAL from this ratio up to pass_above; FAIL below it",
}
