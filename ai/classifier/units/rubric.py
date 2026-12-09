"""The text criterion's need and reason as a unit carries them: pass_min / hits_need (the need:
pass.min), hits_reason and its line (the reason sentence). Read by analysis.aggregate's text hits
level and by analysis.text_eval; the rubric's SCORE is units.judging.judge_hits_text.
"""

from __future__ import annotations

from typing import Optional

from common import exactness

from units import answering, rounding
from units.settings import FUZZY_CREDIT_FLOOR
from units.wording import (
    TEXT_REASON_ABSENT,
    TEXT_REASON_ABSENT_NO_MIN,
    TEXT_REASON_FOUND,
    TEXT_REASON_NEAR_MISS,
    TEXT_REASON_RATIO,
    TEXT_REASON_UNDER_MIN,
)
from vocabulary.taxonomy import HITS_DEFAULT_PASS_MIN


def pass_min(opts: dict) -> Optional[int]:
    """The record's ``pass_min``: a hits answer's ``pass.min``, else null (a rating answer)."""
    if not _hits_line(opts):
        return None
    return int(answering.pass_block("text", opts)["min"])


def hits_need(opts: dict) -> int:
    """The hits a unit needs to be ``found``: a hits answer's ``answer.pass.min``, else 1 (a
    rating answer, which has no hits threshold)."""
    if not _hits_line(opts):
        return HITS_DEFAULT_PASS_MIN
    return int(answering.pass_block("text", opts)["min"])


def hits_reason(count, best_ratio: float, opts: dict, searched_chars: int) -> str:
    """The hits sentence for ``count`` hits (a point; under a hits mean a fraction) and the best
    ratio, against the criterion's ``answer.pass.min`` (``need``; a rating answer's 1):

      * at or over it — ``units.wording.TEXT_REASON_FOUND`` (today's sentence);
      * a shortfall, ``0 < count < need`` — ``TEXT_REASON_UNDER_MIN`` ("Found 1x via
        contains match, under min 2."; the score is today's);
      * no hit, a fuzzy best ratio at or over ``FUZZY_CREDIT_FLOOR`` — ``TEXT_REASON_NEAR_MISS``
        (today's);
      * no hit — ``TEXT_REASON_ABSENT`` ("… (contains match, min 1)."); a rating answer, which
        has no hits line to name, ``TEXT_REASON_ABSENT_NO_MIN``.
    """
    need = hits_need(opts)
    value = exactness.exact(count)
    ratio = TEXT_REASON_RATIO.format(best=best_ratio) if opts["match"] == "fuzzy" else ""
    shown = rounding.count_text(value, [need])
    if value >= need:
        return TEXT_REASON_FOUND.format(count=shown, match=opts["match"], ratio=ratio)
    if value > 0:
        return TEXT_REASON_UNDER_MIN.format(count=shown, match=opts["match"], ratio=ratio,
                                            min=_min_text(need))
    if opts["match"] == "fuzzy" and best_ratio >= FUZZY_CREDIT_FLOOR:
        return TEXT_REASON_NEAR_MISS.format(best=best_ratio, threshold=opts["fuzzy_threshold"])
    if not _hits_line(opts):
        return TEXT_REASON_ABSENT_NO_MIN.format(pattern=opts["pattern"], searched=searched_chars,
                                                match=opts["match"])
    return TEXT_REASON_ABSENT.format(pattern=opts["pattern"], searched=searched_chars,
                                     match=opts["match"], min=_min_text(need))


def _hits_line(opts: dict) -> bool:
    """Whether the criterion's answer is hits (it has a hits line, ``pass.min``) — a rating
    answer has none."""
    return "marginal_min" not in answering.pass_block("text", opts)


def _min_text(need: int) -> str:
    return rounding.count_text(need)
