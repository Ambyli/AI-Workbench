"""The pipeline side of references: guiding the model with stored examples.

``references/`` stores examples and must never import ``llm``; everything that
USES them in a job lives here, in the analysis layer, and works from the plan
the submit resolved (``references.resolve``) — the worker never looks a
reference up by id.

    JobReferences    built once per job from the payload's ``references``
                     plan (``analysis.pipeline.analyze_document``) and hung
                     on every item's ``DocumentContext.references``:
        guide(c, item) which examples guide criterion ``c`` on an item (a
                       ``CriterionGuide``), or None for a criterion that does
                       not use references (``CriterionInput.uses_references``:
                       guided only with ``options.reference``). Explicit ids:
                       the plan's examples.
                       ``auto``: that item's SELECTION, filtered per criterion
                       by the plan's ``matched_by`` / ``matched`` — the
                       reference criterion with that name, or (``key``) with
                       that key.
        needs_selection(c) / select(ctx)
                       ``references: "auto"``: ONE selection call per item —
                       the candidate page (the one image) and the pool's text
                       catalogue — memoised per item like
                       ``DocumentContext.ask_image_b64``, and awaited by the
                       scheduler after a unit's dependency gate and BEFORE it
                       takes a unit slot, only by units that use references.
                       No call when the pool is empty or the item has no page
                       image. A failed call is not fatal: those units score
                       unguided (``applied: false``) and the error is in the
                       result's ``references.selection``.
        image_b64()    an example's composite as base64, read from the
                       reference store once per job and cached. A reference
                       DELETED after submit raises ``EvaluationError`` — that
                       criterion's units fail (status "error"), nothing else.
        crop_b64()     an example's region crop as base64 — its ORIGINAL
                       page cut around its first region
                       (``llm.boxes.example_crop``), cached; None when the
                       page is gone or unreadable.
        text_of()      what the text inside an example's region says —
                       ``options.reference.boxes.text``: a reference keeps no
                       text layer, so its ORIGINAL page is OCR'd around the
                       first region (``region_text``) once per job, under
                       the process-wide OCR limit, and cached beside the
                       crop; None when there is no engine, no page, no text,
                       or the pass failed (never raises).
        box_examples() what the BOX LOOP shows one unit (a ``BoxGuide``):
                       ``box_selection``'s examples, loaded — composites for
                       the ask, crops for refine and verify; with
                       ``with_text`` (the
                       criterion's ``options.reference.boxes.text``) each one's
                       region text too, for its caption. Never raises: an
                       example that cannot be loaded is dropped from every
                       step, noted. Built by ``analysis.llm_eval`` only when
                       the criterion's ``options.reference.boxes`` (unset:
                       the CLASSIFIER_REFERENCE_BOX_* service defaults)
                       turns a step on.
        record_calls() what each guided call carried, for
                       ``references.json`` — each with its ``kind``
                       (``scoring``, ``box_ask``, ``box_refine``,
                       ``box_verify``).
        summary()      the result's top-level ``references`` block.
        artifact()     the ``references.json`` body.
    plan_calls()     which examples share a scoring call: with room for three
                     images (the model's max_images_per_prompt ≥ 3) a call
                     pairs two examples — the i-th PASS-side one with the
                     i-th FAIL one (a rating, a hits count, a value: found vs
                     not found; an unjudged one — a censored count below the
                     request's pass.min — rides alone), or, for a label, two
                     DIFFERENT labels (one
                     label's examples go in separate calls) — one contrastive
                     call, three images; with room for two, each example is
                     its own call. At most CLASSIFIER_REFERENCE_MAX_PER_CRITERION
                     calls.
    combine()        several guided RATING answers → one: ``any`` the best
                     (with its reason), ``all`` the lowest, ``mean`` the
                     unrounded mean (a hits, label or value answer combines
                     by ``units.combine`` / ``llm.answers.combine`` —
                     ``analysis.llm_eval``).
    rejudged()       an example's verdict and polarity re-judged under the
                     guided criterion's pass block, per answer type
                     (``api.criterion_options.example_verdict``).
    box_selection()  which examples the box loop is shown: regions only — a
                     rating's PASS then MARGINAL then FAIL (a FAIL only when
                     its reference criterion's hint is presence), a label
                     yesno's "yes" ones, a value's found ones — one PASS-side
                     slot plus, at three images, one FAIL slot; a typed one
                     captioned by what it shows, never a verdict
                     (``box_answer``).
    region_text()    the text inside a region of a page: the region cut
                     with some context (the OCR detector misses a thin strip
                     of one line), recognised, and only the lines centred
                     inside the region itself kept — as a caption quotes it
                     (``llm.prompts.example_text``).
    describe_page()  ONE single-image call: a short, neutral description of a
                     reference's page, for the catalogue ``references:
                     "auto"`` reads. Made by the creation job
                     (``jobs.runners.run_reference``) only when the caller
                     sent no description and CLASSIFIER_REFERENCE_DESCRIBE is
                     on.

**A reference's regions are examples, never a target.** They are shown to
the model (composites, crops, captions) so it knows WHAT a criterion means;
a candidate's located box is never compared with an example's — two
documents' layouts differ.

**Every stored verdict an example shows is re-judged**: an
example's ``expected.verdict`` — its caption's verdict word — and its
``polarity`` (which ``plan_calls`` / ``box_selection`` read) are judged again
from its stored answer under the pass block of the request criterion it
guides (``rejudged`` — a rating's score under its bands, a count against its
``pass.min``, a label against its ``pass.labels``, a value by found), so a
criterion with its own pass block sees its examples on it.

Every model call goes through ``llm.client``, so its model's
``max_concurrent`` limit bounds it like any scoring call. The selection call
runs on the JOB's model (``DocumentContext.default_model``), the describe
call on the creation job's.

Process flow position: ``JobReferences`` is built by ``analysis.pipeline``,
read by ``analysis.llm_eval`` / ``cv_eval`` (guide, images, box examples)
and ``analysis.scheduler`` (the ``auto`` selection); ``describe_page`` is
called by ``jobs.runners.run_reference``.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from typing import Any, Optional

from common.vision import Region

from analysis.context import OCR_PASSES
from analysis.ocr import get_ocr_engine
from analysis.outcome import EvaluationError
import units
from api.schemas import CriterionInput
from api.criterion_options import rejudged_expected
from config import (
    REFERENCE_AUTO_MIN_CONFIDENCE,
    REFERENCE_AUTO_NO_EXAMPLE_NOTE,
    REFERENCE_AUTO_NO_SELECTION_NOTE,
    REFERENCE_AUTO_SELECTION_FAILED_NOTE,
    REFERENCE_BOX_DROPPED_NOTE,
    REFERENCE_BOX_FAIL_AT_TWO_NOTE,
    REFERENCE_BOX_FAIL_NOT_PRESENCE_NOTE,
    REFERENCE_BOX_LOAD_FAILED_NOTE,
    REFERENCE_BOX_NO_REGION_NOTE,
    REFERENCE_BOX_NO_ROOM_NOTE,
    REFERENCE_BOX_PAGE_MISSING,
    REFERENCE_BOX_TEXT,
    REFERENCE_BOX_TEXT_MIN_SPAN,
    REFERENCE_BOX_TEXT_PAD,
    REFERENCE_BOX_WRONG_SIDE_NOTE,
    REFERENCE_DESCRIPTION_MAX_CHARS,
    REFERENCE_MATCHED_BY_KEY,
    REFERENCE_MATCHED_BY_NAME,
    REFERENCE_MAX_PER_CRITERION,
    REFERENCE_NO_EXAMPLE_NOTE,
    REFERENCE_NOT_IN_PLAN_NOTE,
    REFERENCE_UNFIT_ITEM,
    REFERENCE_UNFIT_NOTE,
    YESNO_LABELS,
)
# A module, not names: tests script the model at `llm.client._send`, under
# the limit, and every call must reach the one object they replaced.
from llm import answers as llm_answers
from llm import boxes as llm_boxes
from llm import client as llm_client
from llm.models import ModelSpec, get_registry
from llm.prompts import (
    BoxExample,
    build_describe_prompt,
    build_reference_selection_prompt,
    example_text,
)
from llm.validate import description_validator, selection_validator
from logger import logger
from metrics import reference_calls_total
from llm.confidence import EXACT_SCORE_KEY
from references.model import PAGE_FILE
from references.render import catalogue_text
from references.resolve import polarity_of
from references.store import reference_files
from utils import exact


# ---------------------------------------------------------------------------
# Planning and combining the guided calls (pure)
# ---------------------------------------------------------------------------


def plan_calls(
    examples: list[dict[str, Any]],
    max_images: int,
    max_calls: int = REFERENCE_MAX_PER_CRITERION,
    *,
    by_label: bool = False,
) -> list[list[int]]:
    """Example indices per scoring call.

    ``max_images`` is what one request may carry INCLUDING the candidate.
    With three or more, call i pairs the i-th PASS-side example (PASS, then
    MARGINAL, in list order — a re-judged ``polarity``) with the i-th FAIL
    example, and each UNJUDGED one (a censored hits count below the request's
    ``pass.min`` — on neither side) is a call of its own after them;
    ``by_label`` (a label answer) pairs two DIFFERENT labels instead
    (:func:`_label_pairs`: one label's examples go in separate calls). With
    two, every example is a call of its own, in list order. Capped at
    ``max_calls``.
    """
    if not examples or max_images < 2:
        return []
    if max_images >= 3 and by_label:
        calls = _label_pairs(examples)
    elif max_images >= 3:
        positive = [i for i, e in enumerate(examples) if e["polarity"] in ("pass", "marginal")]
        negative = [i for i, e in enumerate(examples) if e["polarity"] == "fail"]
        calls = []
        for k in range(max(len(positive), len(negative))):
            call = []
            if k < len(positive):
                call.append(positive[k])
            if k < len(negative):
                call.append(negative[k])
            calls.append(call)
        calls += [[i] for i, e in enumerate(examples) if e["polarity"] == "unjudged"]
    else:
        calls = [[i] for i in range(len(examples))]
    return calls[: max(1, max_calls)]


def _label_pairs(examples: list[dict[str, Any]]) -> list[list[int]]:
    """Label examples paired by two DIFFERENT labels (``expected.answer.label``, compared by
    ``llm.answers.label_key``), in list order: each call takes the first example not yet placed
    and the first after it whose label differs; one with no partner left rides alone — so one
    label's examples always go in separate calls."""
    keys = [llm_answers.label_key(e["expected"]["answer"]["label"]) for e in examples]
    placed: set[int] = set()
    calls: list[list[int]] = []
    for i in range(len(examples)):
        if i in placed:
            continue
        placed.add(i)
        partner = next((j for j in range(i + 1, len(examples))
                        if j not in placed and keys[j] != keys[i]), None)
        if partner is None:
            calls.append([i])
        else:
            placed.add(partner)
            calls.append([i, partner])
    return calls


def combine(answers: list[tuple[int, dict]], rule: str, rating_pass: dict) -> tuple[dict, int]:
    """``[(call, answer), ...]`` (the survivors) → ``(answer, chosen call)``.

    ``any`` keeps the highest score's answer whole (the first, on a tie);
    ``all`` the lowest's; ``mean`` is the EXACT mean of the calls' scores, unrounded —
    stored on its verdict's side of each line (``units.as_number``), the exact value under
    ``llm.confidence.EXACT_SCORE_KEY`` for the unit — its verdict under the criterion's rating
    pass block, the confidence averaged, the reason the call's closest to the mean.
    """
    if rule == "all":
        call, answer = min(answers, key=lambda pair: pair[1]["score"])
        return dict(answer), call
    if rule == "mean":
        scores = [exact(a["score"]) for _, a in answers]
        mean = sum(scores, exact(0)) / len(scores)
        call, nearest = min(answers, key=lambda pair: abs(exact(pair[1]["score"]) - mean))
        confidence = int(round(sum(a["confidence"] for _, a in answers) / len(answers)))
        return {
            "score": units.as_number(mean, units.rating_lines(rating_pass)),
            "verdict": units.judge_rating(mean, rating_pass),
            "confidence": confidence,
            "reason": nearest["reason"],
            EXACT_SCORE_KEY: mean,
        }, call
    best = max(a["score"] for _, a in answers)
    call, answer = next(pair for pair in answers if pair[1]["score"] == best)
    return dict(answer), call


def rejudged(example: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    """``example`` with its ``expected.verdict`` and ``polarity`` judged again from its STORED
    answer (``expected.answer``) under the pass block of the request criterion it guides — its
    RESOLVED ``answer`` (``api.criterion_options.rejudged_expected`` / ``example_verdict``: a
    rating's score under its bands, a count against ``pass.min``, a label against
    ``pass.labels`` — none without them —, a value by found; a typed answer's score follows
    that verdict) — so its caption, its contrastive pairing (``plan_calls``) and the box loop's
    selection (``box_selection``) all read the criterion's own pass block. A stored rating
    score that is not a number keeps the stored verdict. Idempotent: an explicit plan's
    examples were re-judged so at submit already (``references.resolve._examples_for``); an
    ``auto`` pick is re-judged here."""
    expected = rejudged_expected(answer, example.get("expected") or {})
    return {**example, "expected": expected, "polarity": polarity_of(expected["verdict"])}


def box_polarity(example: dict[str, Any], answer: Optional[dict[str, Any]]) -> Optional[str]:
    """Which side of the BOX LOOP an example is on — what ``box_selection`` reads: a rating's
    re-judged ``polarity`` (pass / marginal / fail); a label yesno's "pass" when its answer is
    "yes" (the loop locates a yes, whatever ``pass.labels`` says — decision 7), else None (never
    shown); a value's "pass" when it was found, else None (the found side only); None for any
    other answer (hits, choice and levels refuse ``boxes``)."""
    type_ = (answer or {}).get("type", "rating")
    stored = (example.get("expected") or {}).get("answer") or {}
    if type_ == "rating":
        return example["polarity"]
    if type_ == "label" and llm_answers.kind_of(answer) == "yesno":
        yes = llm_answers.label_key(YESNO_LABELS[0])
        return "pass" if llm_answers.label_key(stored.get("label") or "") == yes else None
    if type_ == "value":
        return "pass" if stored.get("found") else None
    return None


def box_answer(example: dict[str, Any], answer: Optional[dict[str, Any]]) -> Optional[str]:
    """What a TYPED box-loop example's caption says it shows (``llm.prompts.BoxExample.answer``,
    ``config.BOX_ANSWER_CAPTIONS`` — no verdict word, so it never contradicts the scoring
    caption's re-judged verdict): a label yesno's label in the REQUEST criterion's spelling
    (``llm.answers.spelled_as``), a found value as printed (``units.value_text``); None for a
    rating (its caption is by its verdict). Only a yes / a found value reaches the loop
    (:func:`box_selection`)."""
    type_ = (answer or {}).get("type", "rating")
    stored = (example.get("expected") or {}).get("answer") or {}
    if type_ == "label":
        return llm_answers.spelled_as(stored["label"], answer)
    if type_ == "value":
        return units.value_text(stored["value"])
    return None


def box_selection(
    examples: list[dict[str, Any]], max_images: int, answer: Optional[dict[str, Any]] = None,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Which of a criterion's examples the BOX LOOP is shown, in order, and
    — when none — why (``config.REFERENCE_BOX_*_NOTE``); each chosen one with its
    loop side (``box_polarity``, for its caption and record) under ``"polarity"``.

    ``answer`` is the guided criterion's resolved answer (None: a rating). A
    rating's examples by their re-judged polarity; a label yesno's "yes"
    examples and a value's found ones, each as a PASS-side example (decision
    7: the loop locates a yes / a found value, never shows the other side).

    Only examples WITH regions (``region_source`` not ``whole_page`` and a
    non-empty ``regions``): a whole page has no outline to teach where. A
    FAIL example only when its REFERENCE criterion's ``hint`` is
    ``presence`` — there FAIL means "not there", so whatever is outlined is
    NOT the feature; under ``quality`` / ``auto`` FAIL can mean "there, but
    bad" (an illegible signature) and showing it as "do not box this" would
    steer the model off the right object. A reference criterion with no
    hint (``hint`` None — every typed one) is not presence.

    The order is PASS, then MARGINAL, then FAIL, each in list order —
    deliberately unlike ``plan_calls``, which keeps PASS and MARGINAL
    together in list order: a MARGINAL outline is a borderline instance, the
    weaker teacher of WHAT to box, so a PASS outline takes the one PASS-side
    slot when there is one.

    The budget is ``max_images − 1`` (the candidate takes one), and the loop
    stays one call per step: one PASS-side slot, plus at three or more
    images one FAIL slot. With no PASS-side example an eligible FAIL rides
    alone at three or more (the only save so far may be "it boxed the
    heading"); at two only a PASS-side example is ever shown; at one, none
    (the submit refuses references below two images, so ``/assess`` cannot
    reach it).
    """
    sided = [{**e, "polarity": box_polarity(e, answer)} for e in examples]
    regioned = [e for e in sided if e.get("region_source") != "whole_page" and e.get("regions")]
    if not regioned:
        return [], REFERENCE_BOX_NO_REGION_NOTE
    # A label yesno's "no" and a value not found are never shown (box_polarity None): when only
    # they have regions, the note says so — not that no example has one.
    framed = [e for e in regioned if e["polarity"] is not None]
    if not framed:
        return [], REFERENCE_BOX_WRONG_SIDE_NOTE
    if max_images < 2:
        return [], REFERENCE_BOX_NO_ROOM_NOTE.format(max_images=max_images)
    positive = (
        [e for e in framed if e["polarity"] == "pass"]
        + [e for e in framed if e["polarity"] == "marginal"]
    )
    negative = [e for e in framed if e["polarity"] == "fail" and e["hint"] == "presence"]
    chosen = positive[:1] + (negative[:1] if max_images >= 3 else [])
    if chosen:
        return chosen, None
    if negative:
        return [], REFERENCE_BOX_FAIL_AT_TWO_NOTE.format(max_images=max_images)
    return [], REFERENCE_BOX_FAIL_NOT_PRESENCE_NOTE


def region_text(
    page_bgr: Any,
    bounds: list[float],
    engine: Any,
    *,
    pad: float = REFERENCE_BOX_TEXT_PAD,
    min_span: float = REFERENCE_BOX_TEXT_MIN_SPAN,
) -> Optional[str]:
    """What the text inside ``bounds`` (``[x1, y1, x2, y2]`` in ``page_bgr``'s
    pixels) says, as a caption quotes it (``llm.prompts.example_text``), or
    None when there is none.

    The region is cut WITH CONTEXT — ``pad`` of its size on each side, then
    grown to at least ``min_span`` of the page on each axis
    (``llm.boxes.crop_rect``, the arithmetic the verify crop uses) — because
    the OCR detector finds nothing in a thin strip of one line that it reads
    easily inside a slightly taller crop. ``engine`` (any
    ``common.documents.OCREngine``) recognises it, its line boxes in the
    crop's pixels. Only the lines whose CENTRE lies inside the region itself
    are kept, in the engine's reading order, so the context never adds a
    neighbouring line; when none does (the region is a piece of one long
    line), the line overlapping the region most is the answer — if that
    overlap is at least half the region or half the line, so a text-less
    region (a logo) next to text stays None. Lines
    without a box are all kept. Blocking (one ONNX pass): run it in a worker
    thread, under the OCR limit. May raise what the engine raises —
    ``JobReferences.text_of`` catches it.
    """
    if page_bgr is None or getattr(page_bgr, "size", 0) == 0 or engine is None:
        return None
    left, top, right, bottom = llm_boxes.crop_rect(
        page_bgr.shape, list(bounds), pad, min_span=min_span,
    )
    result = engine.recognize(page_bgr[top:bottom, left:right])
    lines = [line for line in (getattr(result, "lines", None) or [])
             if str(line.get("text") or "").strip()]
    if not lines:
        return None
    rx1, ry1, rx2, ry2 = (bounds[0] - left, bounds[1] - top, bounds[2] - left, bounds[3] - top)
    region_area = max(0.0, rx2 - rx1) * max(0.0, ry2 - ry1)
    kept: list[str] = []
    best, best_overlap = None, 0.0
    for line in lines:
        box = llm_boxes.line_bounds(line)
        if box is None:
            kept.append(str(line["text"]))
            continue
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if rx1 <= cx <= rx2 and ry1 <= cy <= ry2:
            kept.append(str(line["text"]))
            continue
        overlap = (max(0.0, min(box[2], rx2) - max(box[0], rx1))
                   * max(0.0, min(box[3], ry2) - max(box[1], ry1)))
        # A fallback candidate only when it really is the region's line:
        # half the region (a piece of a long line) or half the line (a line
        # just off-centre) — never a neighbour's corner.
        line_area = (box[2] - box[0]) * (box[3] - box[1])
        if overlap >= 0.5 * min(region_area, line_area) and overlap > best_overlap:
            best, best_overlap = str(line["text"]), overlap
    if not kept and best is not None:
        kept = [best]
    return example_text(" ".join(kept))


# ---------------------------------------------------------------------------
# One criterion's guidance, and the job's
# ---------------------------------------------------------------------------


@dataclass
class CriterionGuide:
    """The examples guiding one criterion in one job (empty = not applied).

    ``answer`` is the criterion's RESOLVED answer (``CriterionInput.resolved_answer``; None: a
    rating) — what the examples were re-judged under, how they pair (``plan_calls``), how the
    guided calls combine and what the box loop is shown; ``skipped`` the matched examples that
    do not fit it (``{reference_id, criterion, why}`` — the plan's), named in the note."""

    name: str
    mode: str
    options: dict[str, Any]
    examples: list[dict[str, Any]]
    note: Optional[str] = None
    answer: Optional[dict[str, Any]] = None
    skipped: list[dict[str, Any]] = field(default_factory=list)

    @property
    def applied(self) -> bool:
        return bool(self.examples)

    @property
    def by_label(self) -> bool:
        """Whether a three-image call pairs two different labels (a label answer)."""
        return (self.answer or {}).get("type") == "label"

    def unapplied_detail(self) -> dict[str, Any]:
        """``detail.reference`` for a criterion that scored without examples."""
        return {
            "applied": False,
            "mode": self.mode,
            "combine": self.options["combine"],
            "examples": [],
            "calls": [],
            "note": self.note,
            "calibration": None,
        }


def _skipped_note(skipped: list[dict[str, Any]]) -> Optional[str]:
    """``config.REFERENCE_UNFIT_NOTE`` naming each skipped example, or None."""
    if not skipped:
        return None
    return REFERENCE_UNFIT_NOTE.format(n=len(skipped), items="; ".join(
        REFERENCE_UNFIT_ITEM.format(**s) for s in skipped))


def _matched_rule(matched_by: str, value: str) -> str:
    """How a criterion matched its examples, as a note says it: ``with key 'k'`` or ``named 'n'``
    (``config.REFERENCE_MATCHED_BY_KEY`` / ``REFERENCE_MATCHED_BY_NAME``)."""
    return (REFERENCE_MATCHED_BY_KEY if matched_by == "key"
            else REFERENCE_MATCHED_BY_NAME).format(value=value)


def joined_note(*notes: Optional[str]) -> Optional[str]:
    """The notes that are set, joined by "; " — None when none is."""
    kept = [n for n in notes if n]
    return "; ".join(kept) if kept else None


# A box-loop example's caption verdict by its loop side (box_selection's polarity).
_BOX_VERDICTS: dict[str, str] = {"pass": "PASS", "marginal": "MARGINAL", "fail": "FAIL"}


@dataclass
class BoxGuide:
    """What the box loop is shown for one unit (``JobReferences.box_examples``).

    Attributes:
        ask:        The ask's examples — composites.
        crops:      The same examples as region crops, for refine and verify.
        records:    ``{reference_id, criterion, polarity, composite}`` per
                    example in them (plus ``text`` with ``with_text``,
                    ``options.reference.boxes.text``), for
                    ``localization.references`` and ``references.json``.
        note:       Why there are none, or which were dropped; None when
                    there is nothing to say.
    """

    ask: list[BoxExample] = field(default_factory=list)
    crops: list[BoxExample] = field(default_factory=list)
    records: list[dict[str, Any]] = field(default_factory=list)
    note: Optional[str] = None


@dataclass
class JobReferences:
    """One job's reference plan, and what the job did with it."""

    plan: dict[str, Any]
    _images: dict[tuple[str, str], str] = field(default_factory=dict)
    _crops: dict[tuple[str, str], str] = field(default_factory=dict)
    # options.reference.boxes.text: each example's region text, None
    # included (a logo has none; asking again would OCR it again).
    _texts: dict[tuple[str, str], Optional[str]] = field(default_factory=dict)
    _calls: list[dict[str, Any]] = field(default_factory=list)
    # auto: one selection per item — the future (memo) and what it decided.
    _selecting: dict[int, "asyncio.Future[Optional[list[dict]]]"] = field(default_factory=dict)
    _selections: dict[int, dict[str, Any]] = field(default_factory=dict)

    @property
    def mode(self) -> str:
        return self.plan.get("mode", "explicit")

    # ── Guidance ──────────────────────────────────────────────────────────
    def guide(self, c: CriterionInput, item: Optional[int] = None) -> Optional[CriterionGuide]:
        """The guidance for ``c`` (on ``item``, for ``auto``); None when it does
        not use references — the model does not answer it, or it has no
        ``options.reference`` (``uses_references``: guided only on request, so
        it gets no ``detail.reference``). Every mode and answer type the model
        answers is guided (ZT-603 phase 7b): the plan's examples (fit at submit,
        ``references.model.fit``) re-judged under ``c``'s own pass block
        (``rejudged``); the matched examples that do not fit are named in the
        note (``config.REFERENCE_UNFIT_NOTE``)."""
        if not c.uses_references():
            return None
        entry = (self.plan.get("criteria") or {}).get(c.name)
        options = c.reference_options()
        answer = c.resolved_answer()
        if entry is None:
            return CriterionGuide(c.name, self.mode, options, [],
                                  note=REFERENCE_NOT_IN_PLAN_NOTE, answer=answer)
        if self.mode == "auto":
            return self._auto_guide(c, entry, options, answer, item)
        examples = [rejudged(e, answer) for e in entry["examples"]]
        skipped = list(entry["skipped"])
        # Nothing matched: the no-example note; every match skipped as unfit: the skipped note
        # alone (it names each — "no reference has one" would be false).
        note = joined_note(
            None if examples or skipped else REFERENCE_NO_EXAMPLE_NOTE.format(
                rule=_matched_rule(entry["matched_by"], entry["matched"])),
            _skipped_note(skipped))
        return CriterionGuide(c.name, self.mode, options, examples, note=note, answer=answer,
                              skipped=skipped)

    # ── auto: the per-item selection ──────────────────────────────────────
    def needs_selection(self, c: CriterionInput) -> bool:
        """Whether a unit of ``c`` waits for its item's selection call."""
        return self.mode == "auto" and c.uses_references()

    async def select(self, ctx: Any) -> Optional[list[dict]]:
        """This item's ranked matches, from ONE call made at most once per
        item (concurrent units await the same future). None when there was
        nothing to ask (empty pool, no page image) or the call failed."""
        future = self._selecting.get(ctx.item)
        if future is None:
            future = asyncio.get_running_loop().create_future()
            self._selecting[ctx.item] = future
            try:
                future.set_result(await self._select(ctx))
            except asyncio.CancelledError:
                self._selecting.pop(ctx.item, None)
                future.cancel()
                raise
            except Exception as exc:  # pragma: no cover — _select never raises
                future.set_exception(exc)
                future.exception()
                raise
        return await asyncio.shield(future)

    async def _select(self, ctx: Any) -> Optional[list[dict]]:
        pool = list(self.plan.get("pool") or [])
        record: dict[str, Any] = {
            "item": ctx.item, "status": "skipped", "matches": [], "dropped": [],
            "error": None, "reason": None, "raw": None,
        }
        self._selections[ctx.item] = record
        if not pool:
            record["reason"] = "the pool is empty — no ready reference matched the criteria and tags"
            return None
        image = ctx.image_b64()
        if image is None:
            record["reason"] = "the item has no page image to select examples for"
            return None
        # The plan holds an entry for every criterion that uses references, and
        # for no other.
        names = list(self.plan.get("criteria") or {})
        # The JOB's model makes the selection: it serves every criterion on
        # the item, so no one criterion's options.model can speak for it.
        spec = get_registry().resolve(getattr(ctx, "default_model", None))
        prompt = build_reference_selection_prompt(
            image, catalogue_text(self.plan.get("catalogue") or []), names,
            document_kind=getattr(ctx.doc, "kind", "image"), model=spec,
        )
        try:
            answer = await llm_client.call_model(
                prompt, label=f"reference/select#{ctx.item}",
                validator=selection_validator(pool), model=spec,
            )
        except Exception as exc:  # noqa: BLE001 — a failed selection only degrades
            reference_calls_total.labels(kind="selection", outcome="failed").inc()
            record.update(status="failed", error=str(exc) or type(exc).__name__)
            logger.warning("references: selection for item %d failed: %s", ctx.item, exc)
            return None
        reference_calls_total.labels(kind="selection", outcome="ok").inc()
        record.update(status="ok", matches=answer["matches"], dropped=answer["dropped"],
                      raw=answer["raw"])
        logger.info(
            "references: item %d selected %s from a pool of %d",
            ctx.item, [(m["id"], m["confidence"]) for m in answer["matches"]], len(pool),
        )
        return answer["matches"]

    def _auto_guide(
        self, c: CriterionInput, entry: dict[str, Any], options: dict[str, Any],
        answer: dict[str, Any], item: Optional[int],
    ) -> CriterionGuide:
        """The examples ``item``'s selection gives ``c`` (its plan ``entry``):
        matches that HAVE the criterion and whose example FITS it (not in the
        entry's ``skipped`` — fit at submit), at or above
        CLASSIFIER_REFERENCE_AUTO_MIN_CONFIDENCE, in rank order, at most
        CLASSIFIER_REFERENCE_MAX_PER_CRITERION; a selected one that does not
        fit is named in the note.

        "Have the criterion" follows the plan entry's ``matched_by``: ``key``
        looks the folded ``matched`` up in ``examples_by_key``, anything else
        in ``examples`` (by folded name)."""
        record = self._selections.get(item) if item is not None else None
        if record is None:
            return CriterionGuide(c.name, "auto", options, [],
                                  note=REFERENCE_AUTO_NO_SELECTION_NOTE, answer=answer)
        if record["status"] == "skipped":
            return CriterionGuide(c.name, "auto", options, [], note=record["reason"],
                                  answer=answer)
        if record["status"] == "failed":
            return CriterionGuide(c.name, "auto", options, [],
                                  note=REFERENCE_AUTO_SELECTION_FAILED_NOTE.format(
                                      error=record["error"]),
                                  answer=answer)
        by, value = entry["matched_by"], entry["matched"]
        target = value.casefold().strip()
        by_ref = self.plan.get("examples_by_key" if by == "key" else "examples") or {}
        unfit = {(s["reference_id"], s["criterion"]): s for s in entry["skipped"]}
        examples, skipped = [], []
        for match in record["matches"]:
            if match["confidence"] < REFERENCE_AUTO_MIN_CONFIDENCE:
                continue
            example = (by_ref.get(match["id"]) or {}).get(target)
            if example is None:
                continue
            why = unfit.get((example["reference_id"], example["criterion"]))
            if why is not None:
                skipped.append(why)
                continue
            examples.append({**rejudged(example, answer), "selection": {
                "confidence": match["confidence"], "reason": match["reason"]}})
            if len(examples) >= REFERENCE_MAX_PER_CRITERION:
                break
        # As the explicit guide: the skipped note alone when every kept match was unfit.
        note = joined_note(
            None if examples or skipped else REFERENCE_AUTO_NO_EXAMPLE_NOTE.format(
                rule=_matched_rule(by, value), min=REFERENCE_AUTO_MIN_CONFIDENCE),
            _skipped_note(skipped))
        return CriterionGuide(c.name, "auto", options, examples, note=note, answer=answer,
                              skipped=skipped)

    def selected_ids(self) -> list[str]:
        """Every reference some item's selection kept (any criterion, any
        confidence at or above the line), in first-seen order."""
        seen: list[str] = []
        for record in self._selections.values():
            for m in record["matches"]:
                if m["confidence"] >= REFERENCE_AUTO_MIN_CONFIDENCE and m["id"] not in seen:
                    seen.append(m["id"])
        return seen

    async def image_b64(self, example: dict[str, Any]) -> str:
        """An example's composite, base64 — read once per job, then cached."""
        key = (example["reference_id"], example["composite"])
        cached = self._images.get(key)
        if cached is not None:
            return cached
        raw = await asyncio.to_thread(reference_files.open, *key)
        if raw is None:
            raise EvaluationError(
                f"reference {example['reference_id']} was deleted after this job was "
                "submitted, so its example cannot be shown; resubmit without it"
            )
        encoded = base64.b64encode(raw).decode("ascii")
        self._images[key] = encoded
        return encoded

    async def crop_b64(self, example: dict[str, Any]) -> Optional[str]:
        """An example's region crop, base64 — cut from the reference's
        ORIGINAL page (``page.jpg``, the frame its regions are in) around its
        FIRST region by ``llm.boxes.example_crop``, the way the verify crop is
        cut from the candidate's. The first region is the right one: a
        pipeline region is the one accepted box, and a caller's first region
        is the one it named first. A polygon is cut by its bounds. Read and
        decoded once per job (cached by ``(reference_id, criterion)``).

        None when ``page.jpg`` is gone (a reference deleted after submit) or
        does not decode."""
        key = (example["reference_id"], example["criterion"])
        cached = self._crops.get(key)
        if cached is not None:
            return cached
        raw = await asyncio.to_thread(reference_files.open, example["reference_id"], PAGE_FILE)
        if raw is None:
            return None
        bounds = list(Region.from_dict(example["regions"][0]).bounds())

        def cut() -> Optional[str]:
            import cv2
            import numpy as np

            page = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            if page is None:
                return None
            crop = llm_boxes.example_crop(page, bounds)
            return None if crop is None else llm_client.encode_image_to_base64(crop)

        encoded = await asyncio.to_thread(cut)
        if encoded is not None:
            self._crops[key] = encoded
        return encoded

    async def text_of(self, example: dict[str, Any]) -> Optional[str]:
        """What the text inside an example's FIRST region says
        (``options.reference.boxes.text``), as its caption quotes it — the region
        of the reference's ORIGINAL page (``page.jpg``, the frame its regions
        are in) recognised by ``region_text`` with this process's OCR engine
        (``analysis.ocr``), in a worker thread under the process-wide OCR
        limit. Once per job per ``(reference_id, criterion)``, None included.

        **Never raises**: no engine (CLASSIFIER_OCR_ENGINE=none), a missing or
        undecodable ``page.jpg``, an OCR error or a region with no legible
        text (a logo) are all None — the example is shown without its
        sentence, as the loop's examples are never worth failing a unit."""
        key = (example["reference_id"], example["criterion"])
        if key in self._texts:
            return self._texts[key]
        text: Optional[str] = None
        try:
            engine = get_ocr_engine()
            raw = (
                await asyncio.to_thread(reference_files.open, example["reference_id"], PAGE_FILE)
                if engine is not None else None
            )
            if raw is not None:
                bounds = list(Region.from_dict(example["regions"][0]).bounds())

                def read() -> Optional[str]:
                    import cv2
                    import numpy as np

                    page = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
                    return None if page is None else region_text(page, bounds, engine)

                async with OCR_PASSES:
                    text = await asyncio.to_thread(read)
        except Exception as exc:  # noqa: BLE001 — a caption sentence never fails the unit
            logger.warning(
                "references: no region text for %s / %r: %s",
                example.get("reference_id"), example.get("criterion"), exc,
            )
            text = None
        self._texts[key] = text
        return text

    async def box_examples(
        self,
        guide: CriterionGuide,
        spec: ModelSpec,
        *,
        with_text: Optional[bool] = None,
    ) -> BoxGuide:
        """The examples the box loop shows for one unit of ``guide``'s
        criterion on ``spec``.

        Chosen by ``box_selection`` (regions only, FAIL only under a
        presence hint, one PASS-side + one FAIL at most), then loaded: the
        ask's composites through the ``image_b64`` cache, and every
        example's region crop (``crop_b64``) for refine and verify.

        **Never raises.** The score is final by now and the loop never moves
        it, so an example that cannot be loaded — a reference deleted after
        submit (``EvaluationError``), a missing or undecodable ``page.jpg``,
        any other failure — is dropped from EVERY step, with a note, so
        every step sees the same examples. Called by ``analysis.llm_eval``
        only after the loop's gate passed and the criterion's
        ``options.reference.boxes`` turns a step on, so a page that is not
        located never decodes a reference page.

        ``with_text`` — the service passes the criterion's resolved
        ``options.reference.boxes.text``; left out (a direct caller), the
        CLASSIFIER_REFERENCE_BOX_TEXT default — also reads each
        shown example's region text (``text_of``) onto its ``BoxExample``s —
        ask and crop alike, so every step's caption quotes it — and into its
        record as ``text`` (None when there was none). Off, neither the
        examples nor the records change.
        """
        if with_text is None:
            with_text = REFERENCE_BOX_TEXT
        chosen, note = box_selection(guide.examples, spec.max_images_per_prompt, guide.answer)
        out = BoxGuide(note=note)
        dropped: list[str] = []
        for example in chosen:
            rid = example["reference_id"]
            try:
                composite = await self.image_b64(example)
                crop = await self.crop_b64(example)
            except Exception as exc:  # noqa: BLE001 — a lost example never fails the unit
                dropped.append(f"{rid}: {exc}")
                continue
            if crop is None:
                dropped.append(f"{rid}: " + REFERENCE_BOX_PAGE_MISSING.format(file=PAGE_FILE))
                continue
            text = await self.text_of(example) if with_text else None
            # The example's side of the LOOP (box_selection): a rating's re-judged verdict, which
            # its caption says; a yes / a found value PASS, whose caption says what it shows
            # instead, with no verdict word (box_answer — decision F8).
            verdict = _BOX_VERDICTS[example["polarity"]]
            shown = box_answer(example, guide.answer)
            out.ask.append(BoxExample(
                criterion=example["criterion"], verdict=verdict, image_b64=composite,
                text=text, answer=shown,
            ))
            out.crops.append(BoxExample(
                criterion=example["criterion"], verdict=verdict, image_b64=crop, crop=True,
                text=text, answer=shown,
            ))
            record = {
                "reference_id": rid, "criterion": example["criterion"],
                "polarity": example["polarity"], "composite": example["composite"],
            }
            if with_text:
                record["text"] = text
            out.records.append(record)
        if dropped:
            out.note = (REFERENCE_BOX_LOAD_FAILED_NOTE if not out.ask
                        else REFERENCE_BOX_DROPPED_NOTE).format(dropped="; ".join(dropped))
            logger.warning("references: box examples for '%s': %s", guide.name, out.note)
        return out

    def record_calls(self, name: str, item: int, calls: list[dict[str, Any]]) -> None:
        """What one unit's guided calls carried, for ``references.json`` —
        each entry with its ``kind``: ``scoring``, or the box loop's
        ``box_ask`` / ``box_refine`` / ``box_verify``."""
        for call in calls:
            self._calls.append({"criterion": name, "item": item, **call})

    # ── What the job reports ──────────────────────────────────────────────
    def summary(self) -> dict[str, Any]:
        """The result's top-level ``references`` block."""
        criteria = {
            name: {
                "matched": entry["matched"],
                # name | key | criterion — which rule found the examples.
                "matched_by": entry["matched_by"],
                "combine": entry["options"]["combine"],
                "examples": [
                    {"reference_id": e["reference_id"], "criterion": e["criterion"],
                     "polarity": e["polarity"], "expected": e["expected"]}
                    for e in entry.get("examples") or []
                ],
                # The matched examples that do not fit the criterion (references.model.fit).
                "skipped": list(entry["skipped"]),
            }
            for name, entry in (self.plan.get("criteria") or {}).items()
        }
        auto = self.mode == "auto"
        return {
            "mode": self.mode,
            "requested": self.plan.get("requested"),
            "pool": self.plan.get("pool"),
            "pool_truncated": bool(self.plan.get("pool_truncated")),
            "resolved": self.selected_ids() if auto else list(self.plan.get("resolved") or []),
            "inherited": bool(self.plan.get("inherited")),
            "criteria": criteria,
            "selection": [
                {k: v for k, v in record.items() if k != "raw"}
                for _, record in sorted(self._selections.items())
            ],
            # The guided SCORING calls — an adaptive escalation's included (kind
            # `escalation`); references.json lists the box loop's guided calls too, each
            # with its `kind`.
            "calls": sum(1 for c in self._calls if c["kind"] in ("scoring", "escalation")),
            "selection_calls": sum(
                1 for r in self._selections.values() if r["status"] in ("ok", "failed")
            ),
        }

    def artifact(self) -> dict[str, Any]:
        """The ``references.json`` body: the plan, and every guided call's
        images — which example went into which call, scoring and box loop
        alike (each call's ``kind`` says which)."""
        return {
            "summary": self.summary(),
            "catalogue": self.plan.get("catalogue"),
            # Every selection with the model's own answer beside the validated one.
            "selection": [record for _, record in sorted(self._selections.items())],
            "calls": list(self._calls),
        }


# ---------------------------------------------------------------------------
# The reference page's description (creation job)
# ---------------------------------------------------------------------------


async def describe_page(
    image_b64: str, *, document_kind: str = "image", model: Optional[ModelSpec] = None,
) -> str:
    """The model's description of one page image, cut to the length cap.

    ``model`` is the creation job's (POST /references ``model``; None = the
    registry default) — always a vision model, the submit saw to that.

    Raises:
        llm.client.LLMCallError: The call failed or never produced a
            description (after MAX_LLM_RETRIES).
    """
    return await llm_client.call_model(
        build_describe_prompt(image_b64, document_kind=document_kind, model=model),
        label="reference/describe",
        validator=description_validator(REFERENCE_DESCRIPTION_MAX_CHARS),
        model=model,
    )
