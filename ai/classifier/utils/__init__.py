"""Shared utility functions that depend only on ``config`` and ``logger``.

Kept minimal so any module in the classifier package — at any layer — can
import from here without risking circular imports (``config`` imports only
the standard library and ``common.net``; ``logger`` only the standard
library).

    exactness.py  exact — a number as the exact value it was written as
    verdicts.py   verdict_from_score — the PASS / MARGINAL / FAIL verdict of a
                  score under a rating pass block; score_band — the integer
                  scores each verdict spans under the default bands
    text.py       strip_markers — a fast prompt's chat-template markers removed

Every name is re-exported here, so a caller writes ``from utils import exact``
and never has to know which submodule it lives in. Re-exporting binds each
name twice (its submodule, this package), and a submodule calling another's
function holds its own binding, so a test that REPLACES a function patches it
where the code under test looks it up: ``verdict_from_score``'s ``exact`` is
``utils.verdicts.exact`` — patching ``utils.exact`` or
``utils.exactness.exact`` does not reach it.
"""

from utils.exactness import exact
from utils.text import strip_markers
from utils.verdicts import score_band, verdict_from_score

__all__ = ["exact", "score_band", "strip_markers", "verdict_from_score"]
