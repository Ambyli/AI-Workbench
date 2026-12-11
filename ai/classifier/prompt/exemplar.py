"""ReferenceExample (one guided example as the scoring call shows it: caption, image) and the guided
prefix / system sentence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Union

from common import exactness

from prompt import marking
from prompt.wording import (
    CANDIDATE_HEADING,
    REFERENCE_CAPTION_CENSORED,
    REFERENCE_CAPTION_WHERE,
    REFERENCE_CAPTION_WHY,
    REFERENCE_CAPTIONS,
    REFERENCE_GUARD,
    REFERENCE_SYSTEM_SENTENCE,
)
from scoring.settings import FAST_SCORE_OFFSET
from units import rounding


@dataclass(frozen=True)
class ReferenceExample:
    """One worked example for a scoring prompt — any answer type, any mode.

    Attributes:
        criterion:  The reference criterion's name (the example's question).
        verdict:    Its verdict RE-JUDGED under the guided criterion's pass block
                    (``analysis.references.rejudged``) — PASS, MARGINAL or FAIL; None for a
                    label when the guided criterion has no verdict (a choice / levels
                    without ``pass.labels``), and for a censored count below its
                    ``pass.min``.
        score:      Its expected 1-10 score, as stored (an integer, or a decimal a guided
                    ``combine: mean`` or a text rating stored); the rating caption prints
                    ``units.rounding.score_text``, so an integer prints as it always did. None for a
                    typed answer without one.
        reason:     The expected answer's reason ("" when none was given — a readout's
                    service sentence is never one: ``expected.reason`` is null for it).
        image_b64:  The composite: the reference's working image with the
                    criterion's regions drawn on it.
        whole_page: True when no region was drawn — the whole image is the
                    example.
        answer:     Its expected answer in its type's own fields (``expected.answer``:
                    ``{type: rating, score}`` | ``{type: hits, count, censored}`` |
                    ``{type: label, kind, label}`` | ``{type: value, format, value, found}``;
                    a label in the guided criterion's spelling — ``llm.answers.spelled_as``);
                    None is a rating (its ``score``).
    """

    criterion: str
    verdict: Optional[str]
    score: Optional[Union[int, float]]
    reason: str
    image_b64: str
    whole_page: bool = False
    answer: Optional[dict] = None

    def caption(self, *, fast: bool = False, markers: Optional[tuple] = None) -> str:
        """The sentence shown just before this example's image
        (``prompt.wording.REFERENCE_CAPTIONS``, by answer type): a rating its verdict and score —
        in a ``fast`` prompt the score − ``FAST_SCORE_OFFSET``, the readout's 0-9 digit scale
        (stored 8 → "PASS (7)"); a hits
        count with its verdict when it has one (a lower bound below the request's ``pass.min``
        has none); a label with its verdict when it has one; a value, or "not on
        the page". ``markers`` (a fast prompt's ``fast.strip_markers``) are removed from it.
        A rating caption is byte for byte what it always was."""
        where = REFERENCE_CAPTION_WHERE[bool(self.whole_page)]
        why = REFERENCE_CAPTION_WHY.format(reason=self.reason) if self.reason else ""
        answer = self.answer or {"type": "rating"}
        type_ = answer.get("type", "rating")
        if type_ == "hits":
            count = rounding.score_text(answer["count"])
            if answer.get("censored"):
                count = REFERENCE_CAPTION_CENSORED.format(count=count)
            text = REFERENCE_CAPTIONS["hits"]["judged" if self.verdict else "unjudged"].format(
                criterion=self.criterion, count=count, verdict=self.verdict, why=why, where=where)
        elif type_ == "label":
            template = REFERENCE_CAPTIONS["label"]["judged" if self.verdict else "unjudged"]
            text = template.format(criterion=self.criterion, label=answer["label"],
                                   verdict=self.verdict, why=why, where=where)
        elif type_ == "value":
            if answer.get("found"):
                text = REFERENCE_CAPTIONS["value"]["found"].format(
                    criterion=self.criterion, value=rounding.value_text(answer["value"]), why=why,
                    where=where)
            else:
                text = REFERENCE_CAPTIONS["value"]["not_found"].format(
                    criterion=self.criterion, why=why, where=where)
        else:
            score = exactness.exact(self.score) - FAST_SCORE_OFFSET if fast else self.score
            ratings = REFERENCE_CAPTIONS["rating"]
            text = (ratings.get(self.verdict) or ratings["PASS"]).format(
                criterion=self.criterion, score=rounding.score_text(score), why=why, where=where)
        return marking.strip_markers(text, markers) if markers else text


def _guided_parts(references: Optional[list["ReferenceExample"]], *, fast: bool = False,
                  markers: Optional[tuple] = None) -> list[dict]:
    """A guided scoring prompt's opening, before the candidate: each example's caption then its
    image, then ``REFERENCE_GUARD`` + the CANDIDATE heading in one text part — the same in every
    reasoned and fast builder (``fast`` / ``markers`` reach the captions). None or [] is no
    part at all, so an unguided prompt is byte for byte what it was."""
    parts: list[dict] = []
    for example in references or []:
        parts.append({"type": "text", "text": example.caption(fast=fast, markers=markers)})
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{example.image_b64}"},
            }
        )
    if references:
        parts.append({"type": "text", "text": f"{REFERENCE_GUARD}\n\n{CANDIDATE_HEADING}:"})
    return parts


def _guided_system(system_prompt: str, references: Optional[list["ReferenceExample"]]) -> str:
    """A scoring system prompt plus ``REFERENCE_SYSTEM_SENTENCE`` (after one space) when the call
    is guided — before a ``system_line`` model's reasoning line, which a reasoned builder appends
    after (``_system_prompt``)."""
    return f"{system_prompt} {REFERENCE_SYSTEM_SENTENCE}" if references else system_prompt
