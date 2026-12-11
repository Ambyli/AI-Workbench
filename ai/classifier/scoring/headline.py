"""A scoring answer's headline: SCORE_KEY and the {score, verdict, confidence, reason} projection
every path reports (headline_of).
"""

from __future__ import annotations

# The scoring field, as the prompt asks for it (llm.prompts) and
# llm.validate.clamp_answer clamps it to scoring.settings' SCORE_LO..SCORE_HI.
SCORE_KEY = "score"


def headline_of(rated: dict) -> dict:
    """A rated readout as a scoring answer (score, verdict, confidence,
    reason) — what the box loop's gate reads, as it reads a reasoned one."""
    return {k: rated[k] for k in ("score", "verdict", "confidence", "reason")}
