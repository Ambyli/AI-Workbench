"""The prompts: how a criterion is explained to the model.

Three asks, all of them here so their wording stays consistent with each
other:

    build_llm_prompt()    — the SCORING call: ONE criterion, the rubric for
                            its hint (from ``config.HINT_RUBRICS``), the text
                            layer that criterion's OCR settings produced, and
                            the ONE candidate page image — preceded, when the
                            request lists references, by one or two worked
                            EXAMPLES (``ReferenceExample``), each a captioned
                            image with its known answer. The answer is one
                            flat JSON object — score, verdict, confidence,
                            reason. With ``style="fast"`` (an llm
                            criterion's ``options.mode: "fast"``) the same
                            prefix asks for ONE digit 0-9 instead (score =
                            digit + 1), reasoning off, read from the token's
                            probabilities (``ModelSpec.fast_body``,
                            ``llm.client.call_readout``) — wording in
                            config.py § Prompt wording (``FAST_*``).
                            With ``answer=`` (a RESOLVED label
                            ``options.answer`` — yesno / choice / levels)
                            the same prefix lists the labels instead of a
                            rubric: reasoned asks for ``ANSWER_SCAFFOLD``
                            (the label's text), fast for one letter /
                            digit / number code per label
                            (``scheme=``, ``llm.answers.readout_scheme``)
                            — wording ``config.py`` § Prompt wording,
                            "Label answers" (``LABEL_*``); a hits answer
                            (``_hits_prompt`` / ``_fast_hits_prompt``)
                            "Hits answers" (``HITS_*``). EVERY builder —
                            reasoned and fast, every answer type — takes
                            ``references``: the examples first (caption,
                            then image), ``REFERENCE_GUARD`` + the CANDIDATE
                            heading, then that type's prompt unchanged, and
                            ``REFERENCE_SYSTEM_SENTENCE`` in the system prompt
                            (ZT-603 phase 7b).
    strip_markers()       — a fast prompt's caller text minus the entry's
                            ``fast.strip_markers`` (template markers that
                            would turn reasoning back on); defined in
                            ``utils`` (``llm.answers.readout_scheme`` reads
                            the labels as shown), re-exported here.
    ReferenceExample      — one example as the prompt needs it: a plain
                            dataclass, so ``llm`` never imports ``references``;
                            its ``caption()`` speaks its answer type
                            (``config.REFERENCE_CAPTIONS``; a fast rating's
                            score − 1).
    build_bbox_prompt()   — the enforcement loop's "where is it?": one
                            criterion, one image, a box on a 0-1000 grid, and
                            the previous attempts' rejections as feedback —
                            preceded, behind the CLASSIFIER_REFERENCE_BOX_*
                            knobs, by up to two captioned EXAMPLES
                            (``BoxExample``) showing what to box.
    build_verify_prompt() — the enforcement loop's check: the CROP alone, "is
                            <criterion> visible in this?", 1-10 — or, behind
                            its knob, after examples from other documents
                            (reason written before score); behind
                            CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL (``partial``)
                            it also asks whether the crop cuts the feature
                            off, which never moves the score.
    build_marks_prompt()  — the refine pass in marks mode
                            (CLASSIFIER_LLM_BBOX_REFINE_MODE=marks): the
                            zoomed crop with every text line outlined and
                            numbered (a PDF's own lines, or OCR's), "which
                            mark(s) are <criterion>?" —
                            ``{"reason", "marks": [n, ...]}``.
                            The three box-loop builders take ``style="fast"``
                            (the loop's ``options.boxes.mode: "fast"``):
                            reasoning off, the entry's ``fast.strip_markers``
                            out of the name, the feedback and every example
                            caption — the ask and the grid refine the same
                            messages with ``ModelSpec.body(reasoning=False)``;
                            marks the mark number(s) written out
                            (``FAST_MARKS_PROMPT``, ``fast_body``); the verify
                            a one-digit readout of the crop, and with
                            ``question="partial"`` a yes / no readout of the
                            same crop (``_PARTIAL_ANSWER``) — wording in
                            config.py § Prompt wording, "The box loop's fast
                            mode". Each is guided like its reasoned twin
                            (ZT-603 phase 7b, D).
    BoxExample            — one example as the loop's prompts need it: a
                            composite or a region crop, with its verdict (a
                            rating) or what it shows (a typed example: a yes,
                            a found value — no verdict word) —
                            and, behind CLASSIFIER_REFERENCE_BOX_TEXT, the
                            text inside its region, which its caption quotes
                            (``example_text`` normalises and cuts it).
    build_describe_prompt() — a reference example's catalogue line: ONE page
                            image, "what is this, in a sentence or two" — no
                            criterion, no judgement.
    build_reference_selection_prompt() — ``references: "auto"``: ONE image (the
                            candidate page) and the text catalogue of the
                            candidate references; "which of these are useful
                            examples for this page?", ranked with confidences.
    _system_prompt()      — the shared system prompt for the small calls (plus
                            the model's reasoning line, for the rare
                            ``system_line`` model).

EVERY BUILDER TAKES ``model`` — the registry entry (``llm.models.ModelSpec``)
the request is for; None means the registry default. The entry supplies the
body's ``model`` (``served_name``), the token budget for the call kind under
its ``token_param``, ``response_format`` when ``json_mode``, its
``extra_body``, and its reasoning setting (``ModelSpec.body``). Reasoning
depth is normally a chat-template variable in the body — Muse Glimmer's
``chat_template_kwargs: {"reasoning_strength": "low"}`` — which its template
renders as "Reasoning strength: low." in the system text itself. The prompts
here therefore carry NO reasoning line for it: one in the system prompt would
override the variable. Only a model whose registry entry says
``reasoning.style: system_line`` (one with no template variable) gets a line,
appended verbatim.

A TEXT-ONLY model (``vision: false``) gets the scoring prompt without the
page image, worded for text ("You are assessing the text of a single
document page…"); the other builders always attach an image, and the submit
refuses to route a text-only model to them.

One criterion per scoring call, not all of them in one prompt: each criterion
is an independent unit of work (see ``analysis.scheduler``), so one that the
model cannot answer fails alone, a criterion's OCR settings decide what text
IT sees, and the answer needs no scaffold of keys the model could rename or
merge. The loop's small calls stay separate from the scoring call for the
same reason they always were — "and give me a box" would change the JSON the
scoring call has to produce.

IMAGES PER PROMPT. Every call is about ONE item (one page of one document),
and every call that is not reference-guided attaches exactly one image (or
none, for .txt / .docx): the plain scoring call the page, ``build_bbox_prompt``
that page (gridded) or a refine crop, ``build_verify_prompt`` the ONE crop,
``build_describe_prompt`` the reference page,
``build_reference_selection_prompt`` the candidate page (the references
themselves are a text catalogue, not images). Only a call WITH reference
examples carries more — the example image(s) first, then the candidate — and
never more than the model's ``max_images_per_prompt``, which must match its
server's ``--limit-mm-per-prompt`` (muse-glimmer: 3, a PASS example, a FAIL
example and the candidate). A guided scoring call shows composites
(``analysis.llm_eval`` plans the calls to fit); a guided box-loop call shows
at most one PASS-side and one FAIL example (``analysis.references.
box_selection``): the ask composites, the refine and verify region crops
(the verify composites when its caller passes ``verify_examples`` —
``bin/grounding_experiment.py`` only).
``build_llm_prompt(..., references=None)``, ``build_bbox_prompt`` and
``build_verify_prompt`` without references are byte-for-byte the plain
prompts — no examples, no extra system sentence — which tests pin by hash;
so is ``build_verify_prompt(..., partial=False)``, and a ``BoxExample``
without ``text`` captions exactly as before. ``build_marks_prompt`` attaches
ONE image (the marked crop) unless guided, like the refine ask it replaces.

PREFIX CACHING. The scoring prompt puts everything that depends only on the
ITEM first — system prompt, page image, context line, DOCUMENT TEXT block —
and the per-criterion parts (rubric, ``CRITERION:``, instructions) last, so
every criterion scored on one page with the same text layer shares a
byte-identical prefix that muse-glimmer's ``--enable-prefix-caching`` serves
from cache. A text block after the criterion would make vLLM re-prefill up to
~15k tokens of identical text per criterion. Keep it first;
``classifier_llm_cached_prompt_tokens_total{kind="score"}`` shows the saving.

The rubric strings (HINT_RUBRICS), the extracted-text block heading
(DOCUMENT_TEXT_HEADING) and the scoring system prompt's sentences — the
opening one (SCORING_ROLE_SENTENCE), the four source sentences
(``SCORING_*_SENTENCE``, three of them shared by the reasoned and fast
prompts), the confidence sentence (SCORING_CONFIDENCE_SENTENCE) and
JSON_ONLY_SENTENCE, which also ends every small call's system prompt — live
in config.py § LLM prompt text, and the wording the examples add (captions,
guards, headings, system sentences — ``REFERENCE_GUARD``,
``REFERENCE_SYSTEM_SENTENCE``, ``BOX_CAPTIONS`` and the rest) in config.py
§ Prompt wording — the reference examples, beside the box loop's opt-in
wording (an example's text ``BOX_CAPTION_TEXT``, the marks ask ``MARKS_*``,
the verify's shared sentences and scale ``VERIFY_SYSTEM_ROLE`` /
``VERIFY_QUESTION`` / ``VERIFY_CROP_NOTE`` / ``VERIFY_SCALE_ANCHORS`` and its
``VERIFY_PARTIAL_*``, the box loop's fast mode ``FAST_MARKS_PROMPT`` /
``FAST_VERIFY_*``) and the fast readout's (``FAST_*``), so
prompt wording can be tuned without touching the assembly logic here;
``style``'s values are ``config.PROMPT_STYLES`` (an adaptive criterion's
readout is the fast prompt, its escalation the reasoned one). This module
imports those names, so ``from llm.prompts import BOX_CANDIDATE_HEADING``
still works.
``SCORING_SCAFFOLD`` stays here: it is the answer contract ``llm.validate``
parses, not wording — as do ``ANSWER_SCAFFOLD`` (a label answer's, which
``llm.validate.label_validator`` parses), ``HITS_SCAFFOLD`` (a hits answer's,
``llm.validate.hits_validator``), ``VALUE_SCAFFOLD`` (a value answer's,
``llm.validate.value_validator``) and ``MARKS_SCAFFOLD``, the one
``llm.boxes`` parses. So does the wording built around per-call values: the scoring
call's user turn (its context line, the truncation note, the "Score this
one criterion…" instruction) and the small calls' own sentences.

Process flow position: called by ``analysis.llm_eval`` (the scoring prompt),
``llm.boxes`` (the loop's ask, refine — grid or marks — and verify) and
``analysis.references`` (the describe call, and ``example_text`` for an
example's caption); the result goes to ``llm.client``.
"""

import json
from dataclasses import dataclass
from typing import Optional, Union

from common import exactness

from config import (
    BOX_ANSWER_CAPTIONS,
    BOX_CANDIDATE_HEADING,
    BOX_CAPTION_TEXT,
    BOX_CAPTIONS,
    BOX_REFERENCE_GUARD,
    BOX_SYSTEM_SENTENCE,
    CANDIDATE_HEADING,
    DEFAULT_MODE,
    DOCUMENT_TEXT_HEADING,
    FAST_CODES_SYSTEM_LINE,
    FAST_DIGITS,
    FAST_MARKS_PROMPT,
    FAST_MARKS_REFERENCE_GUARD,
    FAST_SCORE_OFFSET,
    FAST_VERIFY_ANSWER,
    FAST_VERIFY_PARTIAL_QUESTION,
    FAST_VERIFY_PARTIAL_QUESTION_GUIDED,
    FAST_INSTRUCTION,
    FAST_RUBRICS,
    FAST_SYSTEM_LINE,
    FAST_TEXT_ONLY_SENTENCE,
    FAST_LABEL_INSTRUCTION,
    FAST_LABEL_LINE,
    FAST_LABEL_MEANS_LINE,
    FAST_ANSWER_TEXT_ONLY_SENTENCE,
    FAST_HITS_INSTRUCTION,
    FAST_VALUE_INSTRUCTION,
    FAST_VALUE_SYSTEM_LINE,
    HITS_HEADING,
    HITS_INSTRUCTION,
    HINT_RUBRICS,
    JSON_ONLY_SENTENCE,
    LLM_BBOX_FAST_MARKS_MAX_TOKENS,
    LLM_BBOX_GRID,
    MARKS_FEEDBACK_HEADING,
    MARKS_PROMPT,
    MARKS_REFERENCE_GUARD,
    MARKS_SYSTEM_PROMPT,
    MARKS_SYSTEM_ROLE,
    PROMPT_STYLES,
    REFERENCE_BOX_TEXT_MAX_CHARS,
    REFERENCE_CAPTION_CENSORED,
    REFERENCE_CAPTION_WHERE,
    REFERENCE_CAPTION_WHY,
    REFERENCE_CAPTIONS,
    REFERENCE_DESCRIPTION_MAX_CHARS,
    REFERENCE_GUARD,
    REFERENCE_SYSTEM_SENTENCE,
    SCORING_CONFIDENCE_SENTENCE,
    SCORING_IMAGE_AND_TEXT_SENTENCE,
    SCORING_IMAGE_ONLY_SENTENCE,
    SCORING_NO_IMAGE_SENTENCE,
    SCORING_ROLE_SENTENCE,
    SCORING_TEXT_ONLY_SENTENCE,
    SCORING_ANSWER_TEXT_ONLY_SENTENCE,
    LABEL_HEADINGS,
    LABEL_INSTRUCTION,
    LABEL_LINE,
    LABEL_MEANS_LINE,
    VALUE_FAST_MAX_TOKENS,
    VALUE_FORMAT_LINES,
    VALUE_HEADING,
    VALUE_INSTRUCTION,
    VERIFY_CANDIDATE_HEADING,
    VERIFY_CROP_NOTE,
    VERIFY_GUIDED_CROP_NOTE,
    VERIFY_GUIDED_QUESTION,
    VERIFY_PARTIAL_QUESTION,
    VERIFY_PARTIAL_SCAFFOLD,
    VERIFY_QUESTION,
    VERIFY_REFERENCE_NOTE,
    VERIFY_SCALE_ANCHORS,
    VERIFY_SYSTEM_ROLE,
    VERIFY_SYSTEM_SENTENCE,
)
from llm import answers as llm_answers
from llm.models import ModelSpec, get_registry
from logger import logger
# Defined in utils (llm.answers.readout_scheme reads the labels as the fast
# prompt shows them, and llm.answers cannot import this module); re-exported
# here as llm.prompts.strip_markers.
import units
from utils import strip_markers

# The answer the scoring call is asked for, verbatim in the prompt. NOT
# wording, and deliberately not in config.py with the prompt text: it is the
# answer CONTRACT that llm/validate.py parses (find_answer looks for "score";
# clamp_answer reads score / confidence / reason and recomputes verdict).
# Renaming, adding or dropping a key here is a code change on both sides,
# and it changes the scoring prompt's golden hashes in
# unit-tests/classifier/test_reference_prompts.py.
SCORING_SCAFFOLD: dict = {"score": 0, "verdict": "...", "confidence": 0, "reason": "..."}

# A label answer's (options.answer {type: label}) reasoned answer, verbatim in
# the prompt — the contract llm.validate.label_validator reads ("answer": one
# of the listed labels' text; confidence / reason as above). The answer comes
# FIRST, before any reasoning about it. A change is a code change on both
# sides and changes the LABEL_GOLDEN hashes.
ANSWER_SCAFFOLD: dict = {"answer": "...", "confidence": 0, "reason": "..."}

# A hits answer's (options.answer {type: hits}) reasoned answer, verbatim in
# the prompt — the contract llm.validate.hits_validator reads ("count": a
# whole number; confidence / reason as above; ZT-603 phase 3b: the JSON
# key is `count`, the TYPE is hits). A change is a code change on both sides
# and changes the HITS_GOLDEN hashes.
HITS_SCAFFOLD: dict = {"count": 0, "confidence": 0, "reason": "..."}

# A value answer's (options.answer {type: value}) reasoned answer, verbatim in the prompt — the
# contract llm.validate.value_validator reads ("value": the value as a string, or null when it is
# not on the page; confidence / reason as above). The value comes FIRST, as a label's answer
# does. A change is a code change on both sides and changes the VALUE_GOLDEN hashes.
VALUE_SCAFFOLD: dict = {"value": "...", "confidence": 0, "reason": "..."}

# The marks ask's answer, verbatim in the prompt — the contract
# llm.boxes.parse_marks reads ("marks": the chosen numbers, null or [] for
# none). Reason first, so the model quotes the lines before it picks them.
MARKS_SCAFFOLD: dict = {"reason": "...", "marks": [0]}

# The box loop's fast verify asks "is it cut off?" as its own readout (options.boxes.mode
# "fast" with verify_partial; build_verify_prompt(style="fast", question="partial")): a yes /
# no LABEL readout in every respect but its prompt — the default yesno answer, resolved once
# here. Its letters are llm.answers.readout_scheme's and its "yes" is units.judge_label's
# (llm.boxes reads both); nothing writes them out again.
_PARTIAL_ANSWER: dict = llm_answers.resolve({"type": "label", "kind": "yesno"}, criterion_type="llm")

# What build_verify_prompt's `question` may ask: the visibility scale (both styles), or —
# fast only — the partial readout's yes / no.
_VERIFY_QUESTIONS: tuple[str, ...] = ("visible", "partial")


def _model(model: Optional[ModelSpec]) -> ModelSpec:
    """``model``, or the registry default when None."""
    return model if model is not None else get_registry().default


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
                    ``units.score_text``, so an integer prints as it always did. None for a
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
        """The sentence shown just before this example's image (``config.REFERENCE_CAPTIONS``,
        by answer type): a rating its verdict and score — in a ``fast`` prompt the score −
        ``FAST_SCORE_OFFSET``, the readout's 0-9 digit scale (stored 8 → "PASS (7)"); a hits
        count with its verdict when it has one (a lower bound below the request's ``pass.min``
        has none); a label with its verdict when it has one; a value, or "not on
        the page". ``markers`` (a fast prompt's ``fast.strip_markers``) are removed from it.
        A rating caption is byte for byte what it always was."""
        where = REFERENCE_CAPTION_WHERE[bool(self.whole_page)]
        why = REFERENCE_CAPTION_WHY.format(reason=self.reason) if self.reason else ""
        answer = self.answer or {"type": "rating"}
        type_ = answer.get("type", "rating")
        if type_ == "hits":
            count = units.count_text(answer["count"])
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
                    criterion=self.criterion, value=units.value_text(answer["value"]), why=why,
                    where=where)
            else:
                text = REFERENCE_CAPTIONS["value"]["not_found"].format(
                    criterion=self.criterion, why=why, where=where)
        else:
            score = exactness.exact(self.score) - FAST_SCORE_OFFSET if fast else self.score
            ratings = REFERENCE_CAPTIONS["rating"]
            text = (ratings.get(self.verdict) or ratings["PASS"]).format(
                criterion=self.criterion, score=units.score_text(score), why=why, where=where)
        return strip_markers(text, markers) if markers else text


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


@dataclass(frozen=True)
class BoxExample:
    """One example for the box loop's ask, refine or verify call.

    Only examples WITH a region reach the loop (a whole page teaches no
    location), chosen by ``analysis.references.box_selection``; like
    ``ReferenceExample`` it is plain data, so ``llm`` never imports
    ``references`` or ``analysis``.

    Attributes:
        criterion: The reference criterion's name (the example's question).
        verdict:   Its side of the loop — PASS, MARGINAL or FAIL
                   (``analysis.references.box_polarity``: a rating's re-judged
                   verdict, which its caption says; a label yesno's "yes" and a
                   found value PASS, which theirs never say — ``answer``).
        image_b64: The composite (the reference's working image with the
                   criterion's outline drawn on it) or, when ``crop``, the
                   reference's ORIGINAL page cut around its first region
                   (``llm.boxes.example_crop``), no outline drawn.
        crop:      True for a region crop — it selects the crop captions.
        text:      What the text inside the example's region says
                   (CLASSIFIER_REFERENCE_BOX_TEXT, OCR'd by
                   ``analysis.references.region_text``), or None — then the
                   caption is exactly the one without it.
        answer:    A TYPED example's answer as its caption says it — a label
                   yesno's "yes" in the request criterion's spelling, a found
                   value as printed (``units.value_text``) — or None (a rating:
                   its caption is by ``verdict``).
    """

    criterion: str
    verdict: str
    image_b64: str
    crop: bool = False
    text: Optional[str] = None
    answer: Optional[str] = None

    def caption(self) -> str:
        """The sentence shown just before this example's image: a rating's by its verdict
        (``BOX_CAPTIONS``; a verdict outside the three reads as PASS, as ``ReferenceExample``'s
        does), a typed example's what it shows with no verdict word (``BOX_ANSWER_CAPTIONS`` —
        never contradicting the re-judged scoring caption), plus ``BOX_CAPTION_TEXT`` quoting
        ``text`` when there is any."""
        if self.answer is not None:
            caption = BOX_ANSWER_CAPTIONS[self.crop].format(criterion=self.criterion,
                                                            answer=self.answer)
        else:
            template = (BOX_CAPTIONS.get((self.verdict, self.crop))
                        or BOX_CAPTIONS[("PASS", self.crop)])
            caption = template.format(criterion=self.criterion)
        text = example_text(self.text)
        if text:
            caption += BOX_CAPTION_TEXT[self.crop].format(text=text)
        return caption


def example_text(raw: Optional[str], max_chars: int = REFERENCE_BOX_TEXT_MAX_CHARS) -> Optional[str]:
    """An example's region text as a caption quotes it: whitespace collapsed,
    double quotes made single (it sits inside double quotes), cut to
    ``max_chars`` with an ellipsis — or None when nothing is left. Idempotent,
    so a caller may store what it returns and pass it back."""
    if not raw:
        return None
    text = " ".join(str(raw).split()).replace('"', "'")
    if not text:
        return None
    if len(text) > max_chars:
        text = text[: max(1, max_chars - 1)].rstrip() + "…"
    return text


def _example_parts(references: list[BoxExample], markers: Optional[tuple] = None) -> list[dict]:
    """Each example as its caption then its image — the loop's guided prompts
    open with these, before the guard and the candidate. ``markers`` (a fast
    step's ``fast.strip_markers``) are removed from each caption."""
    parts: list[dict] = []
    for example in references:
        caption = example.caption()
        parts.append({"type": "text",
                      "text": strip_markers(caption, markers) if markers else caption})
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{example.image_b64}"},
            }
        )
    return parts


def build_llm_prompt(
    image_b64: str | None,
    name: str,
    hint: Optional[str] = "auto",
    document_text: str = "",
    *,
    document_kind: str = "image",
    text_truncated: bool = False,
    references: Optional[list[ReferenceExample]] = None,
    model: Optional[ModelSpec] = None,
    style: str = DEFAULT_MODE,
    answer: Optional[dict] = None,
    scheme: Optional[Union["llm_answers.ReadoutScheme", "llm_answers.HitsScheme"]] = None,
    reverse: bool = False,
) -> dict:
    """Assemble the chat completion request for ONE criterion.

    ``style`` is ``"reasoned"`` (the default: everything below, byte for byte
    what it always was) or ``"fast"`` (``options.mode: "fast"``): the same
    layout — system prompt, page image, context line, DOCUMENT TEXT block —
    so every fast criterion on a page shares that prefix, then the digit
    rubric (``config.FAST_RUBRICS``), ``CRITERION:`` and
    ``FAST_INSTRUCTION`` ("Answer with one digit."); the system prompt ends
    in ``FAST_SYSTEM_LINE`` instead of the confidence / JSON sentences
    (``SCORING_CONFIDENCE_SENTENCE``, ``JSON_ONLY_SENTENCE``), a
    ``system_line`` model's reasoning line is NOT appended, the entry's
    ``fast.strip_markers`` are removed from the criterion name, the text
    layer and every example caption, and the body is ``ModelSpec.fast_body``
    (one token, logprobs, no response_format). A fast prompt needs a model
    with a ``fast:`` block.

    ``answer`` is the RESOLVED ``options.answer`` (``llm.answers.resolve``).
    None or a rating (whatever its pass block — the rubric defines the scale,
    the pass block is the caller's judgement on top) is everything above,
    byte for byte. A HITS answer keeps the prefix and replaces what follows
    with ``CRITERION:``, ``HITS_HEADING`` and — reasoned —
    ``HITS_INSTRUCTION`` + ``HITS_SCAFFOLD`` (body kind ``answer``; no cap
    stated: a stated count is exact), or — fast — the readout's instruction
    by path (``FAST_HITS_INSTRUCTION[scheme.kind]``, ``scheme`` an
    ``llm.answers.HitsScheme``; ``FAST_SYSTEM_LINE`` for one digit,
    ``FAST_CODES_SYSTEM_LINE`` for the number; ``fast_body(max_tokens=
    scheme.max_tokens)``). A LABEL answer (yesno / choice / levels) keeps the
    prefix — system prompt, image, context line, DOCUMENT TEXT block — and
    replaces what follows:
    ``CRITERION:`` first, then the answer list (``LABEL_HEADINGS`` and a line
    per label), then the instruction. Reasoned: the labels as JSON strings
    with their meanings, ``LABEL_INSTRUCTION`` and ``ANSWER_SCAFFOLD``, the
    rating's system prompt (``SCORING_ANSWER_TEXT_ONLY_SENTENCE`` on a
    text-only page), body kind ``answer`` (the score budget, no confidence
    request). Fast: ``scheme`` (``llm.answers.readout_scheme``) names each
    label — ``A = PG&E``, ``0 = A`` or ``10 = PG&E`` — with
    ``FAST_LABEL_INSTRUCTION[scheme.kind]``; the fast system prompt
    (``FAST_ANSWER_TEXT_ONLY_SENTENCE`` on a text-only page,
    ``FAST_CODES_SYSTEM_LINE`` for number codes); ``fast.strip_markers``
    removed from every label and meaning too; ``fast_body(max_tokens=
    scheme.max_tokens)``. A VALUE answer keeps the
    prefix and replaces what follows with ``CRITERION:``, ``VALUE_HEADING`` and the format's
    line (``VALUE_FORMAT_LINES``), then — reasoned — ``VALUE_INSTRUCTION`` + ``VALUE_SCAFFOLD``
    (the label prompts' system prompt, body kind ``answer``) or — fast — a WRITTEN answer:
    ``FAST_VALUE_INSTRUCTION``, the fast system prompt ending in ``FAST_VALUE_SYSTEM_LINE``,
    ``fast_body(max_tokens=VALUE_FAST_MAX_TOKENS)`` (``llm.client.call_written``; no scheme).
    The hint's rubric is not used by a hits, label or value answer. ``reverse`` (a fast
    label answer only —
    ``options.answer.debias``'s second readout) lists the labels LAST FIRST with the
    same symbols by position (``A`` names the last label): the same builder, the list
    reversed; the prefix up to the list is unchanged, so the server's cache serves it.

    The user text is laid out context line → DOCUMENT TEXT block → rubric →
    ``CRITERION:`` → instructions + answer scaffold, so system prompt, image,
    context and text form a prefix that is byte-identical for every
    criterion on the same item and text layer (vLLM prefix caching; see the
    comment at ``user_text``).

    Document handling:
      * ``document_text`` (already truncated to the model's
        ``text_char_budget`` by the caller) is placed as a clearly-labelled block right after the
        context line, ahead of the rubric and the criterion, and the system
        prompt tells the model it may use image and text together.
      * The candidate is at most ONE image. Pass None for a text-only
        document (.txt / .docx); the content array then holds text only and
        the response format is unchanged.
      * ``references`` (worked examples) come FIRST, each as its caption then
        its image (``ReferenceExample.caption`` — by answer type; a fast
        rating's score − 1), followed by ``REFERENCE_GUARD``, the CANDIDATE
        heading and the candidate image, then that answer type's usual text —
        and ``REFERENCE_SYSTEM_SENTENCE`` in the system prompt — in EVERY
        style and answer type (ZT-603 phase 7b). Only the candidate's text
        layer is ever sent. None or [] is byte-for-byte the prompt without
        references (see the module docstring).
      * A text-only ``model`` (``vision: false``) never gets the image: the
        page's text layer is all it is shown, and the wording says so. The
        caller refuses references for such a model at submit.

    Args:
        image_b64:      Base64-encoded JPEG of the (resized) page image, or
                        None when the document has none.
        name:           The criterion.
        hint:           "quality" | "presence" | "auto" — selects the rating's rubric;
                        None for a hits / label / value answer (no rubric; options.hint
                        belongs to the rating alone).
        document_text:  The text layer for this criterion ("" if none).
        document_kind:  "image" | "pdf" | "svg" | "txt" | "docx", for context.
        text_truncated: True when document_text was cut at the char budget.
        references:     Worked examples to show before the candidate.
        model:          The registry entry the request is for (None: default).
        style:          "reasoned" (default) | "fast".
        answer:         The resolved options.answer (None = the rating).
        scheme:         A fast hits / label answer's readout scheme.
        reverse:        A fast label answer's labels listed in reverse (debias).

    Returns:
        A dict ready to POST to the model's chat-completions endpoint.

    Raises:
        ValueError: ``style`` is unknown, or "fast" on a model without a ``fast:``
            block; a fast hits / label ``answer`` without its ``scheme``; ``reverse``
            off a fast label answer.
    """
    spec = _model(model)
    if style not in PROMPT_STYLES:
        raise ValueError(f"style must be 'reasoned' or 'fast', got {style!r}")
    fast = style == "fast"
    label = llm_answers.is_label(answer)
    hits = llm_answers.is_hits(answer)
    value = llm_answers.is_value(answer)
    if reverse and not (fast and label):
        raise ValueError("only a fast label answer's list is read reversed (debias)")
    if label and fast and not isinstance(scheme, llm_answers.ReadoutScheme):
        raise ValueError("a fast label answer needs its readout scheme (llm.answers.readout_scheme)")
    if hits and fast and not isinstance(scheme, llm_answers.HitsScheme):
        raise ValueError("a fast hits answer needs its readout scheme (llm.answers.hits_scheme)")
    if fast:
        if spec.fast is None:
            raise ValueError(f"model {spec.id!r} has no fast block in models.yaml")
        name = strip_markers(name, spec.fast.strip_markers)
        document_text = strip_markers(document_text, spec.fast.strip_markers)
    # A text-only model reads the text of an image page; the page itself is
    # not sent.
    text_only_page = bool(image_b64) and not spec.vision
    if text_only_page:
        image_b64 = None
    logger.debug(
        "build_llm_prompt: '%s' model=%s hint=%s image_b64[%s] kind=%s text=%d chars "
        f"examples={len(references or [])}",
        name,
        spec.id,
        hint,
        f"{len(image_b64)} chars" if image_b64 else "none",
        document_kind,
        len(document_text),
    )

    rubrics = FAST_RUBRICS if fast else HINT_RUBRICS
    rubric_def = rubrics.get(hint) or rubrics["auto"]
    rubric = f"{rubric_def['heading']}:\n  {rubric_def['rubric']}"
    if rubric_def["extra"]:
        rubric += f"\n  {rubric_def['extra']}"

    # --- Document context: what the model is actually looking at ---
    if text_only_page:
        what = "photo" if document_kind == "image" else f"{document_kind} page"
        context_line = (
            f"You are assessing the text of a single document page (a {what}); the "
            "page image is not shown to you. Judge the criterion from the extracted "
            "text below."
        )
    elif document_kind == "image":
        context_line = "You are assessing a single image."
    elif image_b64:
        context_line = f"You are assessing a 1-page {document_kind} document."
    else:
        context_line = (
            f"You are assessing a {document_kind} document that has no page image. "
            "Judge the criterion from the extracted text below."
        )

    # --- Extracted text block (truncation already applied by the caller) ---
    text_block = ""
    if document_text.strip():
        truncation_note = (
            "\n[text truncated at the configured character budget]"
            if text_truncated
            else ""
        )
        text_block = (
            f"\n\n{DOCUMENT_TEXT_HEADING}:\n"
            "---\n"
            f"{document_text}{truncation_note}\n"
            "---\n"
        )

    if value:
        build = _fast_value_prompt if fast else _value_prompt
        return build(
            spec, image_b64, name, document_text, answer, scheme,
            context_line=context_line, text_block=text_block, text_only_page=text_only_page,
            references=references,
        )
    if label or hits:
        if hits:
            build = _fast_hits_prompt if fast else _hits_prompt
        else:
            build = _fast_label_prompt if fast else _label_prompt
        if reverse:
            return _fast_label_prompt(
                spec, image_b64, name, document_text, answer, scheme,
                context_line=context_line, text_block=text_block, text_only_page=text_only_page,
                reverse=True, references=references,
            )
        return build(
            spec, image_b64, name, document_text, answer, scheme,
            context_line=context_line, text_block=text_block, text_only_page=text_only_page,
            references=references,
        )
    if fast:
        return _fast_prompt(
            spec, image_b64, name, document_text, rubric,
            context_line=context_line, text_block=text_block, text_only_page=text_only_page,
            references=references,
        )

    scaffold = json.dumps(SCORING_SCAFFOLD, indent=2)
    # ORDER IS DELIBERATE — prefix caching. Everything up to the rubric
    # (system prompt, page image, context line, DOCUMENT TEXT block) depends
    # only on the item and the criterion's text layer, so every criterion on
    # the same page with the same text layer sends a byte-identical prefix and
    # muse-glimmer's --enable-prefix-caching serves it from cache instead of
    # re-prefilling up to ~15k tokens of text per criterion. Only the rubric,
    # the CRITERION line and the instructions differ. Do not move the text
    # block back below the criterion. (With reference examples the examples
    # precede the candidate, so the prefix differs per criterion anyway.)
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"{rubric}\n\n"
        f"CRITERION: {name}\n\n"
        "Score this one criterion. Return ONLY this JSON object, filled in — "
        "'score' is 1-10 on the rubric above, 'verdict' is PASS (7-10), "
        "MARGINAL (4-6) or FAIL (1-3), 'confidence' is 0-100, and 'reason' "
        "is one or two sentences of evidence:\n\n"
        f"{scaffold}"
    )

    source_sentence = _source_sentence(image_b64, document_text, text_only_page)

    system_prompt = _guided_system(
        f"{SCORING_ROLE_SENTENCE}"
        f"{source_sentence}"
        f"{SCORING_CONFIDENCE_SENTENCE}"
        f"{JSON_ONLY_SENTENCE}",
        references,
    )
    # Reasoning depth normally rides in the body (chat_template_kwargs, see
    # the module docstring); only a `system_line` model gets a line here.
    system_prompt = _system_prompt(system_prompt, spec)

    user_content: list[dict] = _guided_parts(references)
    if image_b64:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
            }
        )
    user_content.append({"type": "text", "text": user_text})

    # The budget (models.yaml max_tokens.score) covers reasoning + the JSON
    # answer; reasoning is stripped server-side by --reasoning-parser so
    # `content` is JSON only. No temperature override: the server's
    # --generation-config auto applies the model's published sampling (Muse
    # Glimmer: temperature 1.0, top_p 0.95, top_k 64 — its card warns against
    # greedy decoding). Consistency comes from json_object mode plus
    # llm.validate.clamp_answer().
    return spec.body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "score",
    )


def _source_sentence(image_b64: str | None, document_text: str, text_only_page: bool) -> str:
    """The scoring system prompt's sentence about what the model is given —
    the page image, its text, or both (config.py § LLM prompt text:
    ``SCORING_TEXT_ONLY_SENTENCE``, ``SCORING_IMAGE_AND_TEXT_SENTENCE``,
    ``SCORING_NO_IMAGE_SENTENCE``, ``SCORING_IMAGE_ONLY_SENTENCE``; the fast
    prompt swaps only the text-only one, ``FAST_TEXT_ONLY_SENTENCE``)."""
    if text_only_page:
        return SCORING_TEXT_ONLY_SENTENCE
    if document_text.strip():
        # Both modalities are available: say so explicitly, and warn that the
        # text may be OCR output so the model treats near-misses sensibly.
        return SCORING_IMAGE_AND_TEXT_SENTENCE if image_b64 else SCORING_NO_IMAGE_SENTENCE
    return SCORING_IMAGE_ONLY_SENTENCE


def _fast_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    rubric: str,
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(style="fast")``'s request: the reasoned prompt's
    layout (image, context line, DOCUMENT TEXT block first — the cached
    prefix), then the digit rubric, ``CRITERION:`` and ``FAST_INSTRUCTION``;
    ``ModelSpec.fast_body``. The name and the text arrive with the entry's
    ``fast.strip_markers`` already removed, and ``rubric`` is the hint's
    ``FAST_RUBRICS`` entry (heading, rubric, extra). ``references`` open the user
    turn (``_guided_parts`` — each caption's score on the digit scale, the markers
    removed) and add ``REFERENCE_SYSTEM_SENTENCE``."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"{rubric}\n\n"
        f"CRITERION: {name}\n\n"
        f"{FAST_INSTRUCTION}"
    )
    source_sentence = (
        FAST_TEXT_ONLY_SENTENCE if text_only_page
        else _source_sentence(image_b64, document_text, text_only_page)
    )
    # No reasoning line, even for a `system_line` model: the readout is the
    # answer with reasoning OFF (fast.chat_template_kwargs), and a reasoning
    # line would ask for the opposite.
    system_prompt = _guided_system(
        f"{SCORING_ROLE_SENTENCE}{source_sentence}{FAST_SYSTEM_LINE}", references)
    user_content: list[dict] = _guided_parts(
        references, fast=True, markers=spec.fast.strip_markers)
    if image_b64:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
            }
        )
    user_content.append({"type": "text", "text": user_text})
    return spec.fast_body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
    )


def _image_and_text(image_b64: str | None, user_text: str,
                    prefix: Optional[list[dict]] = None) -> list[dict]:
    """The user turn: ``prefix`` (a guided prompt's examples, guard and CANDIDATE heading —
    ``_guided_parts``; none unguided), the page image (when there is one), then the text."""
    content: list[dict] = list(prefix or [])
    if image_b64:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}})
    content.append({"type": "text", "text": user_text})
    return content


def _label_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: object,
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(answer=<label>)``'s reasoned request: the scoring
    prompt's prefix, then ``CRITERION:``, the labels (each a JSON string,
    ``LABEL_LINE`` / ``LABEL_MEANS_LINE``) under
    ``LABEL_HEADINGS``, ``LABEL_INSTRUCTION`` and ``ANSWER_SCAFFOLD``; the
    rating's system prompt (role, source, confidence, JSON — with
    ``SCORING_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only source) plus a
    ``system_line`` model's reasoning line; body kind ``answer``. ``references``:
    the examples first (``_guided_parts``) and ``REFERENCE_SYSTEM_SENTENCE``."""
    lines = [
        (LABEL_MEANS_LINE if item["means"] else LABEL_LINE).format(
            label=json.dumps(item["label"], ensure_ascii=False), means=item["means"])
        for item in llm_answers.labels_of(answer)
    ]
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        f"{LABEL_HEADINGS[llm_answers.kind_of(answer)]}\n"
        + "\n".join(lines)
        + f"\n\n{LABEL_INSTRUCTION}\n\n"
        + json.dumps(ANSWER_SCAFFOLD, indent=2)
    )
    return _answer_body(spec, image_b64, document_text, user_text, text_only_page, references)


def _answer_body(spec: ModelSpec, image_b64: str | None, document_text: str, user_text: str,
                 text_only_page: bool, references: Optional[list[ReferenceExample]]) -> dict:
    """A reasoned hits, label or value request: the rating's system prompt (role, source —
    ``SCORING_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only one —, confidence, JSON, then
    ``REFERENCE_SYSTEM_SENTENCE`` when guided) plus a ``system_line`` model's reasoning line;
    the user turn the examples (when guided), the page image and ``user_text``; body kind
    ``answer``."""
    source_sentence = (
        SCORING_ANSWER_TEXT_ONLY_SENTENCE if text_only_page
        else _source_sentence(image_b64, document_text, text_only_page)
    )
    system_prompt = _system_prompt(
        _guided_system(
            f"{SCORING_ROLE_SENTENCE}{source_sentence}{SCORING_CONFIDENCE_SENTENCE}"
            f"{JSON_ONLY_SENTENCE}", references),
        spec,
    )
    return spec.body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user",
             "content": _image_and_text(image_b64, user_text, _guided_parts(references))},
        ],
        "answer",
    )


def _fast_body(spec: ModelSpec, image_b64: str | None, document_text: str, user_text: str,
               text_only_page: bool, last: str, max_tokens: int,
               references: Optional[list[ReferenceExample]]) -> dict:
    """A fast hits, label or value request: the fast system prompt (role, source —
    ``FAST_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only one —, ``last``, then
    ``REFERENCE_SYSTEM_SENTENCE`` when guided), no reasoning line; the user turn the examples
    (when guided — the entry's ``fast.strip_markers`` out of every caption), the page image and
    ``user_text``; ``fast_body(max_tokens=max_tokens)``."""
    source_sentence = (
        FAST_ANSWER_TEXT_ONLY_SENTENCE if text_only_page
        else _source_sentence(image_b64, document_text, text_only_page)
    )
    system_prompt = _guided_system(f"{SCORING_ROLE_SENTENCE}{source_sentence}{last}", references)
    prefix = _guided_parts(references, fast=True, markers=spec.fast.strip_markers)
    return spec.fast_body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _image_and_text(image_b64, user_text, prefix)},
        ],
        max_tokens=max_tokens,
    )


def _fast_label_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: "llm_answers.ReadoutScheme",
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    reverse: bool = False,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(style="fast", answer=<label>, scheme=...)``'s
    readout: the prefix, ``CRITERION:``, one ``FAST_LABEL_LINE`` per
    label (its scheme symbol, then the label as plain text — and its
    meaning), ``FAST_LABEL_INSTRUCTION[scheme.kind]``; the fast system
    prompt (``FAST_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only source,
    ``FAST_CODES_SYSTEM_LINE`` for number codes), no reasoning line;
    ``fast.strip_markers`` removed from every label and meaning (the name
    and the text arrive stripped); ``fast_body(max_tokens=
    scheme.max_tokens)``. ``reverse``: the labels listed last first
    (``_fast_label_list``), everything else the same — the examples of a guided
    debiased answer too (both orders are shown the same ones). ``references``:
    ``_fast_body``'s."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        + _fast_label_list(spec, answer, scheme, reverse=reverse)
    )
    last = FAST_CODES_SYSTEM_LINE if scheme.kind == "codes" else FAST_SYSTEM_LINE
    return _fast_body(spec, image_b64, document_text, user_text, text_only_page, last,
                      scheme.max_tokens, references)


def _fast_label_list(spec: ModelSpec, answer: dict, scheme: "llm_answers.ReadoutScheme", *,
                     reverse: bool = False) -> str:
    """A fast label readout's answer list and instruction: ``LABEL_HEADINGS`` for the
    answer's kind, one ``FAST_LABEL_LINE`` (``FAST_LABEL_MEANS_LINE`` with a meaning) per
    label — its scheme symbol, then the label as plain text — with ``fast.strip_markers``
    removed from every label and meaning, then ``FAST_LABEL_INSTRUCTION[scheme.kind]``.
    ``reverse`` lists the labels last first, the symbols still in position order (a
    debiased answer's second readout; ``llm.answers.label_probs`` maps them back).
    Shared by ``_fast_label_prompt`` and the fast verify's partial readout."""
    markers = spec.fast.strip_markers
    items = llm_answers.labels_of(answer)
    if len(scheme.symbols) != len(items):
        raise ValueError(f"the scheme names {len(scheme.symbols)} symbols for {len(items)} labels")
    if reverse:
        items = items[::-1]
    lines = []
    for symbol, item in zip(scheme.symbols, items):
        label = strip_markers(item["label"], markers)
        means = strip_markers(item["means"], markers) if item["means"] else None
        lines.append((FAST_LABEL_MEANS_LINE if means else FAST_LABEL_LINE).format(
            symbol=symbol, label=label, means=means))
    return (
        f"{LABEL_HEADINGS[llm_answers.kind_of(answer)]}\n"
        + "\n".join(lines)
        + f"\n\n{FAST_LABEL_INSTRUCTION[scheme.kind]}"
    )


def _hits_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: object,
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(answer=<hits>)``'s reasoned request: the scoring
    prompt's prefix, then ``CRITERION:``, ``HITS_HEADING``, ``HITS_INSTRUCTION`` and
    ``HITS_SCAFFOLD`` — no cap stated (a stated count is exact); the label prompts' system
    prompt (``SCORING_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only source) plus a
    ``system_line`` model's reasoning line; body kind ``answer`` (``_answer_body``, which
    opens a guided one with its examples)."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        f"{HITS_HEADING}\n\n"
        f"{HITS_INSTRUCTION}\n\n"
        + json.dumps(HITS_SCAFFOLD, indent=2)
    )
    return _answer_body(spec, image_b64, document_text, user_text, text_only_page, references)


def _fast_hits_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: "llm_answers.HitsScheme",
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(style="fast", answer=<hits>, scheme=...)``'s FIRST readout: the
    prefix, ``CRITERION:``, ``HITS_HEADING``, ``FAST_HITS_INSTRUCTION[scheme.kind]``
    (one digit, "9 or more" → 9; or the number, digits only); the fast system prompt
    (``FAST_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only source) ending in ``FAST_SYSTEM_LINE``
    (digit) or ``FAST_CODES_SYSTEM_LINE`` (number), no reasoning line; ``fast_body(max_tokens=
    scheme.max_tokens)`` (``_fast_body``, which opens a guided one with its examples). A
    continuation readout is this body's messages plus the prefilled assistant message
    (``ModelSpec.prefill_body`` — ``llm.client.call_hits_readout``), so a guided one carries
    the same examples."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        f"{HITS_HEADING}\n\n"
        f"{FAST_HITS_INSTRUCTION[scheme.kind]}"
    )
    last = FAST_CODES_SYSTEM_LINE if scheme.kind == "number" else FAST_SYSTEM_LINE
    return _fast_body(spec, image_b64, document_text, user_text, text_only_page, last,
                      scheme.max_tokens, references)


def _value_lines(answer: dict) -> str:
    """A value prompt's ask after ``CRITERION:``: ``VALUE_HEADING`` and the format's line."""
    return f"{VALUE_HEADING}\n{VALUE_FORMAT_LINES[answer['format']]}"


def _value_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: object,
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(answer=<value>)``'s reasoned request: the scoring prompt's prefix, then
    ``CRITERION:``, ``VALUE_HEADING`` and the format's line, ``VALUE_INSTRUCTION`` and
    ``VALUE_SCAFFOLD``; the label prompts' system prompt (``SCORING_ANSWER_TEXT_ONLY_SENTENCE``
    as the text-only source) plus a ``system_line`` model's reasoning line; body kind
    ``answer`` (``_answer_body``, which opens a guided one with its examples)."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        f"{_value_lines(answer)}\n\n"
        f"{VALUE_INSTRUCTION}\n\n"
        + json.dumps(VALUE_SCAFFOLD, indent=2)
    )
    return _answer_body(spec, image_b64, document_text, user_text, text_only_page, references)


def _fast_value_prompt(
    spec: ModelSpec,
    image_b64: str | None,
    name: str,
    document_text: str,
    answer: dict,
    scheme: object,
    *,
    context_line: str,
    text_block: str,
    text_only_page: bool,
    references: Optional[list[ReferenceExample]] = None,
) -> dict:
    """``build_llm_prompt(style="fast", answer=<value>)``'s WRITTEN answer (``llm.client
    .call_written``): the prefix, ``CRITERION:``, ``VALUE_HEADING`` and the format's line,
    ``FAST_VALUE_INSTRUCTION`` (the value alone, or nothing — an empty answer — when it is not
    on the page); the fast system prompt (``FAST_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only
    source) ending in
    ``FAST_VALUE_SYSTEM_LINE``, no reasoning line; ``fast_body(max_tokens=
    VALUE_FAST_MAX_TOKENS)`` — greedy, posted once (``_fast_body``, which opens a guided one
    with its examples). The name and the text arrive with ``fast.strip_markers`` already
    removed."""
    user_text = (
        f"{context_line}"
        f"{text_block}\n\n"
        f"CRITERION: {name}\n\n"
        f"{_value_lines(answer)}\n\n"
        f"{FAST_VALUE_INSTRUCTION}"
    )
    return _fast_body(spec, image_b64, document_text, user_text, text_only_page,
                      FAST_VALUE_SYSTEM_LINE, VALUE_FAST_MAX_TOKENS, references)


def _system_prompt(instruction: str, model: Optional[ModelSpec] = None) -> str:
    """A system prompt, plus the model's reasoning line when it has one.

    Only a registry entry with ``reasoning.style: system_line`` (a model whose
    chat template has no reasoning variable) has a line. Muse Glimmer's depth
    is ``chat_template_kwargs.reasoning_strength`` in the body, which its
    template renders into the system text itself — a line here would OVERRIDE
    that variable, so it never gets one (``llm.models`` refuses the
    combination at load).
    """
    line = _model(model).reasoning_line
    if line:
        return f"{instruction}\n{line}"
    return instruction


def _box_style(style: str, spec: ModelSpec) -> bool:
    """Whether a box-loop builder's ``style`` is ``"fast"`` (the loop's ``options.boxes.mode:
    "fast"``), after the checks every fast box prompt shares: a known style and a model with a
    ``fast:`` block. A fast step is guided wherever its reasoned twin is (ZT-603 phase 7b, D)."""
    if style not in PROMPT_STYLES:
        raise ValueError(f"style must be 'reasoned' or 'fast', got {style!r}")
    if style != "fast":
        return False
    if spec.fast is None:
        raise ValueError(f"model {spec.id!r} has no fast block in models.yaml")
    return True


def build_bbox_prompt(
    image_b64: str,
    name: str,
    *,
    feedback: list[str] | None = None,
    grid: float = LLM_BBOX_GRID,
    gridlines: bool = False,
    grid_step: int = 100,
    zoomed: bool = False,
    references: Optional[list[BoxExample]] = None,
    model: Optional[ModelSpec] = None,
    style: str = DEFAULT_MODE,
) -> dict:
    """Ask for ONE criterion's bounding box on the attached page image.

    Two optional aids, both measured to matter (see config.LLM_BBOX_GRIDLINES):
    ``gridlines`` says a labelled coordinate grid is drawn on the attached
    image and tells the model to read positions off it; ``zoomed`` says the
    image is a crop of a larger page (the refine pass) and that the answer
    is on THIS image's grid. Neither changes the answer's shape.

    One criterion per call rather than all of them at once: a model that has
    to place eight boxes in one JSON object places them worse than a model
    asked about one thing, and a rejected box needs criterion-specific
    feedback on the retry, which a shared call cannot carry.

    The answer is requested on a 0-``grid`` square of the ATTACHED image —
    the ≤1000-px working page, the same pixels the scoring call saw. The grid
    is relative, so ``common.vision.grid_to_pixels`` converts it straight into
    ORIGINAL page pixels without the working scale ever appearing in the
    prompt.

    ``references`` (the ``CLASSIFIER_REFERENCE_BOX_ASK`` / ``_REFINE`` knobs,
    ``llm.boxes``) come FIRST, each as its caption then its image, followed by
    ``BOX_REFERENCE_GUARD``, the CANDIDATE heading and the candidate, then the
    usual text with "the attached image" / "THIS image" naming "the CANDIDATE
    image" ("the zoomed CANDIDATE image" on the refine pass), and
    ``BOX_SYSTEM_SENTENCE`` in the system prompt. They show the model WHAT to
    box — the loop's weakness is identification (a logo asked for, the
    company heading boxed), not placement. The feedback block is unchanged.
    None or [] is byte-for-byte the prompt without them (pinned by hash).

    ``style="fast"`` (the box loop's ``options.boxes.mode: "fast"``) sends
    the same user text and system instruction byte for byte, with the
    entry's ``fast.strip_markers`` removed from ``name``, every feedback
    line and every example caption (a template marker would turn thinking
    back on), no ``system_line`` reasoning line, and the body with reasoning
    off (``ModelSpec.body(..., "box", reasoning=False)``: the entry's
    sampling, ``response_format`` and ``max_tokens.box`` kept) — guided as
    the reasoned ask is; it needs a model with a ``fast:`` block.

    Args:
        image_b64:  Base64 JPEG of the ONE page image (or refine crop) the
                    box is asked on — the only image unless ``references``.
        name:       The criterion to locate.
        feedback:   One sentence per previous rejected attempt, newest last.
                    Empty on attempt 1.
        grid:       Grid span (default 1000).
        gridlines:  The attached image carries a labelled grid every
                    ``grid_step`` units (common.vision.draw_grid_overlay).
        grid_step:  Spacing of that grid, for the sentence that describes it.
        zoomed:     The attached image is a crop of a larger page.
        references: Examples to show before the candidate — composites (the
                    ask), or region crops (the refine pass).
        style:      "reasoned" (default) | "fast".

    Returns:
        A dict ready to POST to the vLLM /v1/chat/completions endpoint.

    Raises:
        ValueError: ``style`` is unknown, or "fast" on a model without a ``fast:``
            block.
    """
    spec = _model(model)
    fast = _box_style(style, spec)
    markers = spec.fast.strip_markers if fast else None
    if fast:
        name = strip_markers(name, markers)
        feedback = [strip_markers(line, markers) for line in feedback or []]
    span = int(grid)
    # How the prompt names the image it asks about. Unguided these are the
    # exact strings it always had; with examples the candidate is one image
    # of several, so every sentence about it names it.
    if references:
        attached = "the zoomed CANDIDATE image" if zoomed else "the CANDIDATE image"
        this_image = grid_over = "the CANDIDATE image"
        spans, crop_is = "The CANDIDATE image spans", "The CANDIDATE image is"
    else:
        attached, this_image, grid_over = "the attached image", "THIS image", "the image"
        spans, crop_is = "The image spans", "This image is"
    aids = ""
    if gridlines:
        aids += (
            f"\nA coordinate grid is drawn over {grid_over}: thin red lines every "
            f"{int(grid_step)} units, numbered along every edge. Read x off the numbers "
            "along the top and bottom, y off the numbers along the left and right, and "
            "interpolate between lines.\n"
        )
    if zoomed:
        aids += (
            f"\n{crop_is} a zoomed-in crop of a larger document, and the feature "
            f"should be inside it. Answer on {this_image}'s 0 to {span} grid.\n"
        )
    scaffold = json.dumps(
        {"bbox": [0, 0, 0, 0], "confidence": 0, "reason": "..."}, indent=2
    )
    retry_block = ""
    if feedback:
        retry_block = (
            "\n\nYour previous answer(s) were rejected:\n"
            + "\n".join(f"  - {line}" for line in feedback)
            + "\nGive a DIFFERENT box this time.\n"
        )

    user_text = (
        f"Locate this feature in {attached}: {name}\n\n"
        f"{spans} 0 to {span} in BOTH directions, whatever its real "
        "pixel size. Answer with the tightest rectangle that contains the "
        f"feature, as [x1, y1, x2, y2] with x1 < x2 and y1 < y2, every number "
        f"between 0 and {span}.\n"
        f"{retry_block}{aids}\n"
        "Rules:\n"
        f"  - A box covering the whole image is NOT an answer. Box the feature, "
        "not the photograph.\n"
        f"  - If the feature is not visible in {this_image}, answer with "
        '"bbox": null — do not guess a location.\n'
        "  - 'confidence' is 0-100: how sure you are that the box contains the "
        "feature.\n"
        "  - 'reason' names what you see inside the box, in one sentence.\n\n"
        "Return ONLY this JSON object:\n\n"
        f"{scaffold}"
    )

    system_prompt = (
        "You locate features in images. You answer with coordinates "
        f"and nothing else. {JSON_ONLY_SENTENCE}"
    )
    user_content: list[dict] = []
    if references:
        system_prompt += f" {BOX_SYSTEM_SENTENCE}"
        user_content.extend(_example_parts(references, markers))
        user_content.append(
            {
                "type": "text",
                "text": f"{BOX_REFERENCE_GUARD.format(span=span)}\n\n{BOX_CANDIDATE_HEADING}:",
            }
        )
    user_content.append(
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
        }
    )
    user_content.append({"type": "text", "text": user_text})

    # Small budget (models.yaml max_tokens.box): the answer is ~60 tokens of
    # JSON. It is still four figures for a reasoning model because reasoning
    # tokens are spent before it — a budget exhausted mid-reasoning returns
    # empty content, which call_model_json treats as a parse failure. A fast
    # ask keeps that budget (reasoning off spends none of it) and gets no
    # reasoning line: its body turns reasoning off.
    prompt = spec.body(
        [
            {"role": "system",
             "content": system_prompt if fast else _system_prompt(system_prompt, model)},
            {"role": "user", "content": user_content},
        ],
        "box",
        reasoning=not fast,
    )
    logger.debug(
        "build_bbox_prompt: '%s' grid=%d feedback=%d line(s) gridlines=%s zoomed=%s "
        "examples=%d style=%s",
        name, span, len(feedback or []), gridlines, zoomed, len(references or []), style,
    )
    return prompt


def _verify_scale(*, fast: bool = False) -> str:
    """The verify's scale, from ``config.VERIFY_SCALE_ANCHORS``, then a blank line. Reasoned:
    "Score 1-10:", each anchor's score right-aligned in two columns ("  10 = …", "   7 = …").
    Fast: "Score 0-9:" (``FAST_DIGITS``), each anchor on its digit, score −
    ``FAST_SCORE_OFFSET`` ("  9 = …", "  6 = …") — the digit the readout reads."""
    if fast:
        lines = "".join(
            f"  {score - FAST_SCORE_OFFSET} = {phrase}\n" for score, phrase in VERIFY_SCALE_ANCHORS
        )
        return f"Score {FAST_DIGITS[0]}-{FAST_DIGITS[-1]}:\n{lines}\n"
    lines = "".join(f"  {score:>2} = {phrase}\n" for score, phrase in VERIFY_SCALE_ANCHORS)
    return f"Score 1-10:\n{lines}\n"


def _guided_verify_opening(name: str) -> str:
    """The guided verify's opening, in both box modes: ``VERIFY_GUIDED_QUESTION``,
    ``VERIFY_REFERENCE_NOTE`` (then a blank line) and ``VERIFY_GUIDED_CROP_NOTE``."""
    return (VERIFY_GUIDED_QUESTION.format(name=name)
            + VERIFY_REFERENCE_NOTE.format(name=name) + "\n\n" + VERIFY_GUIDED_CROP_NOTE)


def _fast_verify_prompt(crop_b64: str, name: str, spec: ModelSpec, question: str,
                        references: Optional[list[BoxExample]] = None) -> dict:
    """``build_verify_prompt(style="fast", question=...)``: a readout of the crop with
    reasoning off. The system prompt is ``VERIFY_SYSTEM_ROLE`` + ``FAST_SYSTEM_LINE`` and the
    image the same crop for both questions, so the partial readout reuses the visibility
    readout's prefix; only the text after the image differs. ``"visible"``:
    ``VERIFY_QUESTION`` + ``VERIFY_CROP_NOTE`` (the reasoned opening), the scale on digits,
    ``FAST_VERIFY_ANSWER`` — one digit. ``"partial"``: ``VERIFY_CROP_NOTE``,
    ``FAST_VERIFY_PARTIAL_QUESTION``, then ``_PARTIAL_ANSWER``'s yes / no list as a fast label
    readout shows it (``_fast_label_list``, the letters from ``llm.answers.readout_scheme``).
    ``fast.strip_markers`` are removed from the name; ``fast_body``.

    ``references`` (the box loop's region crops, ZT-603 phase 7b): both readouts open with them
    (``_example_parts``, the markers out of every caption) and ``VERIFY_CANDIDATE_HEADING``
    before the crop — the same prefix again — and add ``VERIFY_SYSTEM_SENTENCE``; the visibility
    readout then asks the guided verify's opening (``_guided_verify_opening``) on the digit
    scale, the partial one ``VERIFY_GUIDED_CROP_NOTE`` + ``FAST_VERIFY_PARTIAL_QUESTION_GUIDED``
    and its list."""
    markers = spec.fast.strip_markers
    name = strip_markers(name, markers)
    if question == "visible":
        opening = (_guided_verify_opening(name) if references
                   else VERIFY_QUESTION.format(name=name) + VERIFY_CROP_NOTE)
        text = opening + _verify_scale(fast=True) + FAST_VERIFY_ANSWER
        max_tokens = 1
    else:
        scheme = llm_answers.readout_scheme(_PARTIAL_ANSWER, spec.fast)
        ask = (VERIFY_GUIDED_CROP_NOTE + FAST_VERIFY_PARTIAL_QUESTION_GUIDED.format(name=name)
               if references
               else VERIFY_CROP_NOTE + FAST_VERIFY_PARTIAL_QUESTION.format(name=name))
        text = ask + "\n\n" + _fast_label_list(spec, _PARTIAL_ANSWER, scheme)
        max_tokens = scheme.max_tokens
    system_prompt = f"{VERIFY_SYSTEM_ROLE} {FAST_SYSTEM_LINE}"
    prefix: list[dict] = []
    if references:
        system_prompt += f" {VERIFY_SYSTEM_SENTENCE}"
        prefix = _example_parts(references, markers) + [
            {"type": "text", "text": f"{VERIFY_CANDIDATE_HEADING}:"}]
    return spec.fast_body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _image_and_text(crop_b64, text, prefix)},
        ],
        max_tokens=max_tokens,
    )


def build_verify_prompt(
    crop_b64: str,
    name: str,
    *,
    references: Optional[list[BoxExample]] = None,
    model: Optional[ModelSpec] = None,
    partial: bool = False,
    style: str = DEFAULT_MODE,
    question: str = "visible",
) -> dict:
    """Ask whether ``name`` is visible in a CROP, with no other context.

    This is the half of the loop that makes a box mean something. A model
    that names a plausible region of a photo it has already been told
    contains solar panels is not evidence; a model that sees 300×300 pixels
    with no surroundings and still says "solar panels" is.

    The candidate crop is the only image of the CANDIDATE in this call — the
    page it came from is deliberately absent, because showing the page back
    would reintroduce exactly the context the check is trying to remove.

    ``references`` (the ``CLASSIFIER_REFERENCE_BOX_VERIFY`` knob,
    ``llm.boxes``) are examples from OTHER documents — region crops (the
    reference's feature cut from its own original), or the composites when a
    caller passes ``verify_examples`` (``bin/grounding_experiment.py
    --verify-images composite``) — shown first, each captioned, then the
    CANDIDATE heading, the candidate crop, and the question asked of "the
    CANDIDATE crop" with ``VERIFY_REFERENCE_NOTE``; ``VERIFY_SYSTEM_SENTENCE``
    joins the system prompt. An example is not page context: it says nothing
    about where the candidate crop came from, only what KIND of thing the
    criterion means, which is the blind spot the verify has (shown only the
    company heading and asked about a logo, it can say yes).

    The wording says the examples come from other documents because a
    reference is normally a different company's: the first wording ("what X
    looks like here") made the model score a correct logo 1 on every attempt
    because it did not look like the reference's logo. A guided verify also
    writes its ``reason`` BEFORE its ``score`` (the scaffold's key order), so
    it says what it sees before it judges; ``_score_of`` reads the key
    whatever its position, and the 1-10 scale is unchanged. None or [] is
    byte-for-byte the prompt without them (pinned by hash).

    ``partial`` (CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL, ``llm.boxes``) adds a
    ``"partial"`` key LAST in the scaffold and ``VERIFY_PARTIAL_QUESTION``
    after the reason sentence: does the crop show the feature but cut part of
    it off? It is a separate field on purpose — the score is still "is it
    visible", on the same scale, so LLM_BBOX_VERIFY_PASS keeps its meaning;
    ``partial`` only changes what a REJECTED attempt's retry is told. False
    is byte-for-byte the prompt without it (pinned by hash).

    ``style="fast"`` (the box loop's ``options.boxes.mode: "fast"``) is a
    readout with reasoning off (``_fast_verify_prompt``): ``question="visible"``
    asks the same question on the same 1-10 scale written on digits 0-9, one
    digit read from its probabilities; ``question="partial"`` is the partial
    check as its OWN yes / no readout of the same crop (a readout answers one
    question, so ``partial=True`` is refused under fast). Both are guided by
    ``references`` as the reasoned verify is; it needs a model with a
    ``fast:`` block.

    Args:
        crop_b64:   Base64 JPEG of the padded crop, taken from the ORIGINAL
                    page image (not the ≤1000-px working copy — the crop of a
                    downscaled page is too soft to judge).
        name:       The criterion being verified.
        references: Examples to show before the candidate crop.
        partial:    Also ask whether the crop cuts the feature off (reasoned).
        style:      "reasoned" (default) | "fast".
        question:   "visible" (default) | "partial" (fast only).

    Returns:
        A dict ready to POST to the vLLM /v1/chat/completions endpoint.

    Raises:
        ValueError: An unknown ``style`` or ``question``; "fast" with ``partial=True``
            or on a model without a ``fast:`` block; a reasoned ``question="partial"``.
    """
    spec = _model(model)
    fast = _box_style(style, spec)
    if question not in _VERIFY_QUESTIONS:
        raise ValueError(f"question must be 'visible' or 'partial', got {question!r}")
    if fast:
        if partial:
            raise ValueError(
                "the fast verify asks 'partial' as its own readout (question='partial'), "
                "never partial=True"
            )
        return _fast_verify_prompt(crop_b64, name, spec, question, references)
    if question != "visible":
        raise ValueError(
            "question='partial' is the fast verify's second readout; a reasoned verify asks "
            "it with partial=True"
        )
    extra = dict(VERIFY_PARTIAL_SCAFFOLD) if partial else {}
    if references:
        scaffold = json.dumps({"reason": "...", "score": 0, **extra}, indent=2)
        opening = _guided_verify_opening(name)
        seen = (
            "Write 'reason' first, what you actually see in the CANDIDATE crop, in one "
            "sentence; then 'score'."
        )
        crop = "the CANDIDATE crop"
    else:
        scaffold = json.dumps({"score": 0, "reason": "...", **extra}, indent=2)
        opening = VERIFY_QUESTION.format(name=name) + VERIFY_CROP_NOTE
        seen = "'reason' says what you actually see, in one sentence."
        crop = "the crop"
    if partial:
        seen += " " + VERIFY_PARTIAL_QUESTION.format(crop=crop, name=name)
    user_text = (
        f"{opening}"
        f"{_verify_scale()}"
        f"{seen}\n\n"
        "Return ONLY this JSON object:\n\n"
        f"{scaffold}"
    )
    system_prompt = f"{VERIFY_SYSTEM_ROLE} {JSON_ONLY_SENTENCE}"
    user_content: list[dict] = []
    if references:
        system_prompt += f" {VERIFY_SYSTEM_SENTENCE}"
        user_content.extend(_example_parts(references))
        user_content.append({"type": "text", "text": f"{VERIFY_CANDIDATE_HEADING}:"})
    user_content.append(
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{crop_b64}"},
        }
    )
    user_content.append({"type": "text", "text": user_text})
    return _model(model).body(
        [
            {"role": "system", "content": _system_prompt(system_prompt, model)},
            {"role": "user", "content": user_content},
        ],
        "box",
    )


def build_marks_prompt(
    image_b64: str,
    name: str,
    *,
    marks: int,
    feedback: list[str] | None = None,
    references: Optional[list[BoxExample]] = None,
    model: Optional[ModelSpec] = None,
    style: str = DEFAULT_MODE,
) -> dict:
    """Ask which numbered mark(s) on the refine crop are ``name``.

    The refine pass in marks mode (CLASSIFIER_LLM_BBOX_REFINE_MODE=marks,
    ``llm.boxes``): the attached image is the zoomed crop of the ORIGINAL
    page, with every text line in it outlined and numbered 1..``marks``
    (``common.vision.draw_marks_overlay``) — a digital PDF's own lines, or
    OCR's (``llm.boxes.marks_lines_in``); the wording says neither, so the
    prompt is the same whichever drew them. Placing a box is replaced by
    recognising a line, so the answer is as precise as the lines' boxes;
    several numbers are one feature written over several lines (a label and
    its value). The answer is ``MARKS_SCAFFOLD`` — reason first, quoting the
    lines picked — and ``"marks": null`` (or ``[]``) says none of the lines is
    the feature, after which the loop tries the grid refine.

    ``feedback`` is the earlier attempts' rejections, under
    ``MARKS_FEEDBACK_HEADING`` (their coordinates are on the whole page, not
    this crop — what helps is their meaning: "it cut the label off").
    ``references`` (the CLASSIFIER_REFERENCE_BOX_REFINE knob) come first, as
    in ``build_bbox_prompt``, with ``MARKS_REFERENCE_GUARD`` (the grid guard
    talks about a grid this image does not have), the CANDIDATE heading and
    the same system sentence. All wording is in config.py § Prompt wording.

    ``style="fast"`` (the box loop's ``options.boxes.mode: "fast"``) keeps the
    question's head (``MARKS_PROMPT_HEAD``: the image, the count, the feedback
    block, the "every mark whose line IS part of the feature" rule) and asks
    for the mark number(s) written out — ``FAST_MARKS_PROMPT``, "0" for none —
    under ``MARKS_SYSTEM_ROLE`` alone (no JSON sentence, no reasoning line),
    with the entry's ``fast.strip_markers`` removed from ``name``, every
    feedback line and every example caption; the body is ``ModelSpec.fast_body(max_tokens=
    LLM_BBOX_FAST_MARKS_MAX_TOKENS)`` — greedy, logprobs, reasoning off, no
    ``response_format``, a ceiling the answer stops well inside. Guided as the
    reasoned marks ask is, with ``FAST_MARKS_REFERENCE_GUARD`` (its "0 is still the
    answer"); it needs a model with a ``fast:`` block.

    Args:
        image_b64:  Base64 JPEG of the marked refine crop.
        name:       The criterion to find.
        marks:      How many marks are drawn (numbered 1..marks).
        feedback:   One sentence per previous rejected attempt, newest last.
        references: Examples to show before the candidate.
        style:      "reasoned" (default) | "fast".

    Returns:
        A dict ready to POST to the vLLM /v1/chat/completions endpoint.

    Raises:
        ValueError: ``style`` is unknown, or "fast" on a model without a ``fast:``
            block.
    """
    spec = _model(model)
    fast = _box_style(style, spec)
    markers = spec.fast.strip_markers if fast else None
    if fast:
        name = strip_markers(name, markers)
        feedback = [strip_markers(line, markers) for line in feedback or []]
    if references:
        attached, crop_is, this_image = (
            "the zoomed CANDIDATE image", "The CANDIDATE image is", "the CANDIDATE image",
        )
    else:
        attached, crop_is, this_image = "the attached image", "This image is", "this image"
    feedback_block = ""
    if feedback:
        feedback_block = (
            f"\n{MARKS_FEEDBACK_HEADING}\n"
            + "\n".join(f"  - {line}" for line in feedback)
            + "\n"
        )
    if fast:
        user_text = FAST_MARKS_PROMPT.format(
            attached=attached, crop_is=crop_is, this_image=this_image, name=name,
            count=int(marks), feedback=feedback_block,
        )
        system_prompt = MARKS_SYSTEM_ROLE
    else:
        user_text = MARKS_PROMPT.format(
            attached=attached, crop_is=crop_is, this_image=this_image, name=name,
            count=int(marks), feedback=feedback_block,
            scaffold=json.dumps(MARKS_SCAFFOLD, indent=2),
        )
        system_prompt = MARKS_SYSTEM_PROMPT
    user_content: list[dict] = []
    if references:
        system_prompt += f" {BOX_SYSTEM_SENTENCE}"
        user_content.extend(_example_parts(references, markers))
        guard = FAST_MARKS_REFERENCE_GUARD if fast else MARKS_REFERENCE_GUARD
        user_content.append({"type": "text", "text": f"{guard}\n\n{BOX_CANDIDATE_HEADING}:"})
    user_content.append(
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
        }
    )
    user_content.append({"type": "text", "text": user_text})
    logger.debug(
        "build_marks_prompt: '%s' marks=%d feedback=%d line(s) examples=%d style=%s",
        name, int(marks), len(feedback or []), len(references or []), style,
    )
    if fast:
        # Greedy, posted once (llm.client.call_written): the mark number(s) and the end, at
        # most the ceiling — an answer that reaches it is never read.
        return spec.fast_body(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            max_tokens=LLM_BBOX_FAST_MARKS_MAX_TOKENS,
        )
    # The same small budget as the ask it replaces (models.yaml max_tokens.box).
    return _model(model).body(
        [
            {"role": "system", "content": _system_prompt(system_prompt, model)},
            {"role": "user", "content": user_content},
        ],
        "box",
    )


def build_describe_prompt(
    image_b64: str, *, document_kind: str = "image", model: Optional[ModelSpec] = None,
) -> dict:
    """Ask for a short, neutral description of ONE reference page.

    The description is a catalogue line: it is what ``references: "auto"``
    reads to decide which stored examples are worth showing beside a
    candidate, so it names what the page IS and what is distinctive about it
    — never how good it is, and never an answer to a criterion (the
    reference's answers are stored separately, and a description that
    repeated them would bias the selection).

    Args:
        image_b64:     Base64 JPEG of the working page image — the one image.
        document_kind: "image" | "pdf" | "svg", for the opening sentence.

    Returns:
        A dict ready to POST to the vLLM /v1/chat/completions endpoint.
    """
    what = "photo or image" if document_kind == "image" else f"page of a {document_kind}"
    scaffold = json.dumps({"description": "..."}, indent=2)
    user_text = (
        f"Describe this {what} in one or two sentences for a catalogue of example "
        "documents: what kind of document or scene it is, and the visible features "
        "that set it apart (layout, notable objects, headings). Be factual and "
        "specific. Do not judge its quality and do not guess at anything you "
        f"cannot see. At most {REFERENCE_DESCRIPTION_MAX_CHARS} characters.\n\n"
        "Return ONLY this JSON object:\n\n"
        f"{scaffold}"
    )
    return _model(model).body(
        [
            {
                "role": "system",
                "content": _system_prompt(
                    "You write short, factual catalogue descriptions of images. "
                    f"{JSON_ONLY_SENTENCE}",
                    model,
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                    },
                    {"type": "text", "text": user_text},
                ],
            },
        ],
        "describe",
    )


def build_reference_selection_prompt(
    image_b64: str,
    catalogue: str,
    criteria: list[str],
    *,
    document_kind: str = "image",
    model: Optional[ModelSpec] = None,
) -> dict:
    """Ask which stored references are useful examples for ONE candidate page.

    The candidate page is the ONE image; the references are described in
    text (``references.render.catalogue_text``: id, title, description, tags,
    and each usable criterion with its expected verdict). The model ranks
    the references that show the same kind of document or scene — whose
    answers would teach it what the criteria mean HERE — with a 0-100
    confidence each. It does not score anything: the scoring calls come
    after, with the chosen examples' images.

    Args:
        image_b64:     Base64 JPEG of the candidate's working page image.
        catalogue:     The pool as catalogue text.
        criteria:      The names of the criteria the examples are for.
        document_kind: "image" | "pdf" | "svg", for the opening sentence.

    Returns:
        A dict ready to POST to the vLLM /v1/chat/completions endpoint.
    """
    what = "photo or image" if document_kind == "image" else f"{document_kind} page"
    names = ", ".join(f"'{n}'" for n in criteria)
    scaffold = json.dumps(
        {"matches": [{"id": "r0123456789ab", "confidence": 0, "reason": "..."}]}, indent=2
    )
    user_text = (
        f"The attached {what} is about to be assessed against these criteria: {names}.\n\n"
        "Below is a catalogue of stored reference examples, each with its known answers. "
        "Pick the references that show the SAME kind of document or scene as the attached "
        "image, so that their known answers are useful worked examples for judging it. A "
        "reference about a different kind of thing is not useful, however its answers "
        "read.\n\n"
        f"CATALOGUE:\n{catalogue}\n\n"
        "Rules:\n"
        "  - List only references that apply, best first; an empty list is a valid answer.\n"
        "  - 'id' is copied exactly from the catalogue.\n"
        "  - 'confidence' is 0-100: how sure you are the reference is a useful example here.\n"
        "  - 'reason' says in one sentence what the image and the reference have in common.\n\n"
        "Return ONLY this JSON object:\n\n"
        f"{scaffold}"
    )
    logger.debug(
        "build_reference_selection_prompt: %d criteria, catalogue %d chars",
        len(criteria), len(catalogue),
    )
    return _model(model).body(
        [
            {
                "role": "system",
                "content": _system_prompt(
                    "You match an image to stored reference examples. You rank catalogue "
                    f"entries; you do not score the image. {JSON_ONLY_SENTENCE}",
                    model,
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                    },
                    {"type": "text", "text": user_text},
                ],
            },
        ],
        "select",
    )
