"""CONFIDENCE_POOLED_STATED_NOTE and REFERENCE_CALIBRATION_UNGUIDED (the 'unguided' calibration mark
the guided scoring call and the box loop's verify write).
"""

from __future__ import annotations

# A guided `combine: mean` of reasoned rating calls (rule C) pools on ONE scale: the calls'
# calibrated numbers when every call's headline is calibrated, else every call's STATED number —
# never calibrated and stated numbers mixed (llm.confidence.mean_stated). Under `headline:
# calibrated` on a signal one call lacks (no logprobs in its response) the pool is therefore on
# the stated numbers: its detail.confidence.calibrated is null, its headline the pooled stated
# number, and this is the note confidence.assessment.assess adds ({signal} the calibration's
# signal). Unreachable with today's models.yaml (muse-glimmer is calibrated on `stated`, which
# every call has).
CONFIDENCE_POOLED_STATED_NOTE: str = (
    "headline calibrated on {signal!r}, which not every reference-guided call has; the calls' "
    "stated numbers are pooled and the pooled stated number is the headline"
)

# detail.reference.calibration (analysis/llm_eval.py; A): the confidence of a guided answer was
# calibrated by a curve fitted on UNGUIDED answers — a readout's fast.calibration leaf (applied to
# every guided readout before they combine), or a reasoned answer's confidence.calibration
# headline. Null when nothing calibrated it. Measured later. The same mark is a fast box-loop
# attempt's `verify_calibration` (llm/boxes.py _verify_fast): its verify readout was shown
# reference crops AND fast.calibration.verify (fitted on unguided readouts) rated it.
REFERENCE_CALIBRATION_UNGUIDED: str = "unguided"
