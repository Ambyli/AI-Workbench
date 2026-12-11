"""The enforcement loop's record when it did not run: :func:`empty_localization`.

The one shape every evaluator returns (``Outcome``, ``EvaluationError``,
``skipped()``) is ``results.evaluation``.

Process flow position: imported by ``analysis.llm_eval`` and ``analysis.pipeline``.
"""

from __future__ import annotations


def empty_localization() -> dict:
    """The loop's record when it did not run — the same shape, no attempts."""
    return {"attempts": [], "accepted_attempt": None, "calls": 0}
