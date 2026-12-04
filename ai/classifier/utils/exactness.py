"""Numbers as the exact values they were written as (ZT-603 phase 3b).

:func:`exact` — how a caller-sent float (a pass line, a fuzzy threshold, a
weight), a score or a count becomes a ``fractions.Fraction`` before it is
compared, so a line sent as 7.4 is 37/5.

Read by ``units`` (every unit's numbers), ``utils.verdicts``,
``analysis.text_eval`` / ``weighting`` / ``references``, ``api.schemas``,
``llm.answers`` and ``llm.boxes``. Imports the standard library only.
"""

from fractions import Fraction
from typing import Any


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
