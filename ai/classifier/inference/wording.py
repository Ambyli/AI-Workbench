"""The readout transport's own refusal sentences (CODES_CAP_SUMMARY, CODES_CAP_KNOBS)."""

from __future__ import annotations

# A number-code readout's probability cap (inference.reading call_readout): the
# summary, then (after "; ") the knobs. The two together are the
# ReadoutCapped summary, read both as a fast unit's error (config.FAST_UNIT_ERROR_FIX
# appended) and as an adaptive escalation's `why` — worded for both.
CODES_CAP_SUMMARY: str = (
    "probability cap reached: the number answer ({n} labels, over this model's one-token "
    "label_cap {label_cap}) was not settled — {unresolved} went to number groups the model "
    "did not write and up to {unseen} to numbers not listed (fast.max_unseen_mass {cap})"
)
CODES_CAP_KNOBS: str = (
    "raising fast.top_logprobs does not help a number answer; a reasoned answer settles it "
    "(mode 'adaptive' escalates to one)"
)
