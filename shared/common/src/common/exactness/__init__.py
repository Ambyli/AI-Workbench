"""common.exactness — numbers as the exact values they were written as.

:func:`exact` turns a caller-sent float (a pass line, a threshold, a weight), a score or a count
into a ``fractions.Fraction`` before it is compared, so a line sent as 7.4 is 37/5, not
7.4000000000000003…: one rule for any service that compares scores or thresholds exactly.

Stdlib only, pure. Used by ``classifier`` (every unit's numbers, the verdict lines, the weighted
score).

Public API:
    exact(x) -> Fraction   an int / Fraction as is, a float through its shortest decimal;
                           a bool or anything else is a ValueError
"""

from fractions import Fraction
from typing import Any

__all__ = ["exact"]


def exact(x: Any) -> Fraction:
    """A number as the exact value it was written as: an int / Fraction as is, a float through
    its shortest decimal (``Fraction(str(x))``) — so a line sent as 7.4 is 37/5, not
    7.4000000000000003… (ZT-603 phase 3b)."""
    if isinstance(x, bool):
        raise ValueError(f"not a number: {x!r}")
    if isinstance(x, (int, Fraction)):
        return Fraction(x)
    if isinstance(x, float):
        return Fraction(str(x))
    raise ValueError(f"not a number: {x!r}")
