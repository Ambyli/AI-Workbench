"""The text criterion's need, reason and match record as a unit carries them: text_need /
pass_min (the need: pass.min), hits_reason and its line (the reason sentence), match_record /
match_tail (the match record a text result reports). Read by analysis.aggregate's text hits level,
by analysis.text_eval, by api.schemas' pattern check and by units.judging (the rubric's need); the
rubric's SCORE is units.judging.judge_hits_text.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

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


def text_need(opts: dict) -> int:
    """The hits a unit needs to be ``found``: a hits answer's ``answer.pass.min``, else 1 (a
    rating answer, which has no hits threshold) — the matcher's ``min_count``, the rubric's line
    (``units.judging.judge_hits_text``) and the submit check's (``api.schemas``)."""
    if not _hits_line(opts):
        return HITS_DEFAULT_PASS_MIN
    return int(answering.pass_block("text", opts)["min"])


def pass_min(opts: dict) -> Optional[int]:
    """The record's ``pass_min``: a hits answer's ``pass.min`` (:func:`text_need`), else null (a
    rating answer)."""
    return text_need(opts) if _hits_line(opts) else None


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
    need = text_need(opts)
    value = exactness.exact(count)
    ratio = TEXT_REASON_RATIO.format(best=best_ratio) if opts["match"] == "fuzzy" else ""
    shown = rounding.score_text(value, [need])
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


def match_tail(opts: Mapping[str, Any], text_source: str) -> dict[str, Any]:
    """The match record's last four keys — what the criterion's options and the text searched add
    to a search's own: ``case_sensitive``, ``pass_min``, ``fuzzy_threshold`` (a fuzzy search's,
    else null) and ``text_source``."""
    return {
        "case_sensitive": opts["case_sensitive"],
        "pass_min": pass_min(opts),
        "fuzzy_threshold": opts["fuzzy_threshold"] if opts["match"] == "fuzzy" else None,
        "text_source": text_source,
    }


def match_record(opts: Mapping[str, Any], text_source: str, *, found: bool, count: Any,
                 best_ratio: float, snippets: list, searched_chars: int) -> dict[str, Any]:
    """The text match record (``TEXT_RESULT``'s keys, in order) from a search's own numbers and
    the criterion's options — ``mode`` its match, ``pattern``, then :func:`match_tail`: the record
    of no text to search (``analysis.text_eval``) and of a text hits mean / sum level
    (``analysis.aggregate``)."""
    return {
        "found": found,
        "count": count,
        "best_ratio": best_ratio,
        "mode": opts["match"],
        "pattern": opts["pattern"],
        "snippets": snippets,
        "searched_chars": searched_chars,
        **match_tail(opts, text_source),
    }


def _hits_line(opts: dict) -> bool:
    """Whether the criterion's answer is hits (it has a hits line, ``pass.min``) — a rating
    answer has none."""
    return "marginal_min" not in answering.pass_block("text", opts)


def _min_text(need: int) -> str:
    return rounding.score_text(need)
