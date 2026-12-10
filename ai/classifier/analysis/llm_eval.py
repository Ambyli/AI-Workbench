"""The `llm` evaluator: ONE scoring call for one criterion, then maybe boxes.

Each (``llm`` criterion, item) is its own unit of work and its own model
call, sent to ITS model — ``options.model``, else the job's ``model``
(``DocumentContext.default_model``), else the registry default
(``models.yaml``): the item's page image (one page, so there is no page to
choose) plus the text layer ITS ``options.ocr`` produces, truncated to that
model's ``text_char_budget``, scored on the rubric ITS ``options.hint``
selects. A model that cannot answer fails this criterion alone. The model's
registry id is ``detail.model``.

**``options.mode: "fast"``** replaces that scoring call with ONE readout
(``_fast``): the same prompt prefix asking for a digit 0-9 with reasoning off
(``build_llm_prompt(style="fast")``, ``ModelSpec.fast_body``), read from the
token's probabilities (``inference.reading.call_readout`` — posted once, never
retried) and rated by ``llm.confidence.rate_readout``: the band with the most
mass is the verdict, the most probable score inside it the score,
``round(100 × that mass)`` the confidence, a service-written line of the
band probabilities the reason; ``detail.confidence``
keeps its shape with source ``readout`` (plus ``unseen_bound``). An
incomplete or capped readout
fails the unit, naming mode ``reasoned``. A GUIDED fast criterion makes one
readout per example group (``_guided_readout``), each calibrated as an unguided
one, combined by ``options.reference.combine``. ``detail.mode`` echoes ``options.mode``
only when it was sent. The box loop after a fast score runs per
``options.boxes.mode`` (default reasoned), exactly as it does after a
reasoned one — the box mode never follows ``options.mode``.

**``options.mode: "adaptive"``** (``_adaptive``) runs that readout, then —
when its confidence is under the threshold (``options.escalate_below``, else
the model's ``fast.escalate_below_for(<answer type>, <kind>)``) or it was
incomplete / capped —
today's REASONED scoring call on the registry's ESCALATION model
(``CLASSIFIER_ESCALATION_MODEL``; ``_escalate``, label ``escalate/<name>``,
call kind ``escalate``): its text budget, vision, reasoning and confidence
method — guided by the same examples when the criterion is (its calls planned
for the ESCALATION model's image limit). The escalated answer is the unit's
(``detail.model`` the escalation id, ``detail.mode`` ``reasoned``), else the
readout's (``detail.mode`` ``fast``); ``detail.escalation`` records whether,
why, the threshold and signal, a failure and — when it escalated — the
readout it replaced. A failed escalation keeps a complete readout's answer;
only an unreadable readout whose escalation failed errors the unit. The box
loop stays on the criterion's own model, per ``options.boxes.mode``.
``detail.escalations`` is
the page's tally (units 1: escalated, failed, why — ``_unit_escalations``);
its declaration's ``rebuild`` (``combine_escalations``) sums the members'
at every aggregate level, so a criterion over five pages reads "escalated on
2 of 5 pages".

**A hits or label ``options.answer``** (``{type: hits}`` — a count — or
``{type: label, kind: yesno / choice / levels}`` — ``llm.answers``) asks for
and reports that answer (``detail.answer``) instead of the 1-10 rating:
reasoned, ``build_llm_prompt(answer=…)`` and ``llm.validate.hits_validator`` /
``label_validator`` (label ``answer/<name>``, call kind ``answer`` — never
measured, so no ``llm.confidence`` block); fast, ``_answer_readout`` — a hits
count read one digit (``9`` = 9 or more) or as the number written out with
its unwritten digit branches resolved by prefilled continuations
(``llm.answers.hits_scheme``, the same function the submit check calls;
``llm.client.call_hits_readout``; label ``resolve/<name>#k`` for each
continuation) and rated by ``llm.answers.rate_hits``; a label one letter /
digit per label, or a number code above the model's ``label_cap``
(``llm.answers.readout_scheme``) rated by ``llm.answers.rate_label`` — a
yesno / choice with ``options.answer.debias`` read twice, the labels as
listed and reversed (label ``fast_reversed/<name>``), the answer the mean of
the two RAW readouts, never calibrated (``detail.answer.orders`` keeps each);
adaptive, that readout and, when its signal is under
``fast.escalate_below_for(hits | label, kind)``, the answer's reasoned call on
the escalation model (label ``escalate_answer/<name>``). A hits answer
scores 10 / 1 (PASS iff the count reaches ``pass.min``), a label with a
verdict 10 / 1 (PASS iff P(pass) > 0.5) — a choice / levels without
``pass.labels`` has none (score and verdict null); never MARGINAL; its detail carries ``answer``,
never ``hint`` or ``confidence``. Guided, its calls combine by its own aggregate
formula under any / all (``_combine_typed``: ``units.combining.combine`` / ``llm.answers.combine``)
and POOL into one answer judged as one under mean (``llm.answers.guided_mean`` — the
user's rule C); a hits
answer never locates, a label's box gate is its final answer — a yesno
answered yes (``llm.answers.wants_boxes``), never a score.
``combine_answers`` rebuilds ``detail.answer`` at every aggregate level by
its rule (``analysis.aggregate._answer_level``): any / worst the kept
member's, a hits mean / sum and a label mean the level's result.

**A value ``options.answer``** (``{type: value, format: text | number | date}``)
asks for the value the criterion names and reports it (``detail.answer``): reasoned,
``build_llm_prompt(answer=…)`` and ``llm.validate.value_validator`` (label
``answer/<name>``, kind ``answer``; a value that does not parse as its format is a
retry, never stored as text); fast, a WRITTEN answer (``inference.reading.call_written``,
label ``fast/<name>``, kind ``fast`` — greedy, posted once) read by
``llm.answers.read_written_value`` and rated by ``rate_written_value`` (its
confidence the probability of the whole written answer, uncalibrated; an answer
that reached ``VALUE_FAST_MAX_TOKENS``, was empty, carried no token probabilities
or does not parse is the readout's refusal — the unit errors in fast, it escalates
in adaptive); adaptive, that and — under ``fast.escalate_below.value`` or
unreadable — the reasoned value call on the escalation model
(``escalate_answer/<name>``). PASS when found, FAIL when not (10 / 1); its box
gate is ``found``; guided like any answer (any / all only); ``options.hint``
never reaches it (refused at submit).

**Every path sets the unit it judged from** (``Outcome.unit`` — ZT-603 phase
3b): a rating's score and the distribution ``detail.confidence`` measured (a
point when none; a guided ``combine: mean`` its pool's — rule C), a
count's distribution, a label's over its labels. **A rating is judged under
the criterion's rating pass block** (``units.answering.rating_pass``: its
``options.answer.pass``, else the default bands) at every site — the
reasoned / escalation validators, the guided combine, the measured
confidence block, the fast readout's bands — and the box loop's presence gate
is that block's ``min`` (``llm.boxes.wants_boxes``).

A TEXT-ONLY model (``vision: false``) is sent the text layer and no image;
an item with no text at all fails the unit ("no text available for a
text-only model"), and the box loop never runs for it (the submit refuses
boxes on such a model; the gate below is the second line).

When the request lists ``references``, the criterion has ``options.reference``
(a criterion is guided only with it) and they hold examples that FIT it
(``analysis.references.JobReferences.guide``; ``references.model.fit``), its
one call — every answer type, every mode (ZT-603 phase 7b): the reasoned
scoring or answer call, a fast criterion's readout, an adaptive one's readout
AND its escalation — becomes one call PER example group: ``plan_calls`` pairs
two examples in one contrastive call (three images: the two, then the
candidate) when the model admits three images — a PASS-side with a FAIL one,
or for a label two different labels — else one example per call (two images).
The calls run concurrently, each taking its own slot of the model's
``max_concurrent``, and their answers combine by ``options.reference.combine``
— the answer type's own aggregate formula (a rating today's: ``any`` the best,
with its reason; a hits, label or value answer ``units.combining.combine`` /
``llm.answers.combine``, exactly as an aggregate level over the same units). A
call that fails is left out and noted; when EVERY call fails the unit fails,
exactly as a plain call's failure does (a fast criterion's refused readouts: a
unit error; an adaptive one's: it escalates). What was shown and answered is
``detail.reference`` — on every criterion with ``options.reference`` of a
request with references, ``applied: false`` (with a note) when no example
matched.

With ``options.boxes`` (true, or an object of the loop's settings) the
bounding-box enforcement loop (``llm.boxes``) runs right after, gated on the
(combined) presence score — hint presence/auto, a score at or over the
criterion's PASS line (its rating pass block's ``min``), a page image to
crop — for at most ``options.boxes.max_attempts`` attempts, per
``options.boxes.mode``: ``reasoned`` (unset) or ``fast`` (reasoning off on
the criterion's own fast-capable model — ``llm.boxes``' FAST MODE). It never
changes the score.

**The loop runs with the CRITERION's settings**
(``api.criterion_options.box_loop_settings`` over its resolved options):
``options.boxes.mode`` / ``.max_attempts`` / ``.refine`` /
``.verify_partial`` / ``.verify_min_span`` and ``options.reference.boxes``
(its ``ask`` / ``refine`` / ``verify`` steps and ``text``), each already
resolved to the criterion's value or, unset, the
service default (the CLASSIFIER_LLM_BBOX_* / CLASSIFIER_REFERENCE_BOX_* env
vars; ``boxes.mode`` has none — unset is reasoned), and passed to the loop and
the example builder EXPLICITLY — so two criteria on one page can run the loop
two ways, and ``options_used`` says how each ran. The loop's own env defaults
are for direct callers only. With nothing set and the env defaults off,
every keyword is today's value and every prompt is today's. A fast loop
whose model lost its ``fast`` block after submit (the registry changed) is
skipped with a WARNING — never a unit error, never a silent reasoned run.

When the guide applied and the criterion's ``reference.boxes`` turns a step
on, the examples the loop may show are built AFTER the gate passed
(``JobReferences.box_examples``: regions only, FAIL only under a presence
hint, composites for the ask and region crops for refine and verify; with
``reference.boxes.text`` each one's
region text) and handed to the loop, which shows each step its examples when
that step is on — in both box modes. Every unit of a criterion with a guide
records what the loop was
shown as ONE ``localization.references`` entry tagged with its ``item``
(``applied: false`` with a note when nothing was shown — every step off, no
example with a region, a load failure), each call that carried
examples in ``references.json`` (``kind: box_ask | box_refine | box_verify``)
and in ``classifier_reference_calls_total``. Without references in the
request — or without ``options.reference`` on the criterion — the key is
absent and the loop sends one image, exactly as before.

The loop is also handed the marks refine's (``options.boxes.refine: "marks"``)
three tiers of text lines, ORIGINAL page pixels each, and numbers the first
that has one in its window: the page's own PDF / SVG lines
(``TextLayer.native_lines`` — exact, so a digital PDF needs no OCR at all),
the line boxes of the text layer the scoring call read (``TextLayer.lines``
— no second pass of the page), then an OCR pass of the window alone
(``DocumentContext.window_lines``, injected as a callable so ``llm`` never
imports ``analysis``) — left out under the criterion's ``options.ocr:
"never"``, which promised no recognition. In grid mode none is read.

    evaluate()       — the shared evaluator interface.
    evaluate_with()  — the same for a name and RESOLVED llm options, which is
                       how a `cv` criterion's "llm" fallback reaches it (its
                       ``reference`` guide passed through).
    _guided_rating() / _guided_answer() / _guided_readout()
                     — the reference-guided calls (a reasoned rating, a
                       reasoned hits / label / value answer, a fast readout of
                       either), combined.
    _readout()       — the one-token readout, rated (fast and adaptive).
    _answer_readout() — the same for a hits answer (one digit, or the number
                       resolved by continuations — ``llm.answers.rate_hits``) or a
                       label answer (letters / digits / number codes —
                       ``llm.answers.rate_label``).
    _fast()          — ``options.mode: "fast"``: the readout or a unit error.
    _adaptive()      — ``options.mode: "adaptive"``: the readout, escalated
                       when unsure (``_escalate``, the reasoned call on the
                       escalation model).
    _box_reference_entry() — what the loop was shown: the unit's
                       ``localization.references`` entry, references.json
                       rows and the metric.
    _budgeted()      — the text layer truncated to the prompt budget.

Every call is posted by ``inference.transport._post``, which holds a slot of
the model's ``max_concurrent`` limit, so that limit bounds them all.

Progress: ``evaluate_with`` checkpoints ``"<name>: scored"`` on the job's
gauge (``common.jobs.progress``) right after the scoring answer — the first
of the two steps ``analysis.scheduler`` gives an llm unit with boxes; the
unit's exit credits the second, located or not.

Process flow position: one of the four evaluators ``analysis.scheduler``
dispatches to; also called by ``analysis.cv_eval``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional

from common.jobs import progress
from common import phrasing

from analysis.context import DocumentContext
from analysis.outcome import empty_localization
from analysis.references import BoxGuide, CriterionGuide, combine, joined_note, plan_calls
from analysis.result_specs import REFERENCE_FIELD
from api.criterion_options import ReferenceBoxes, box_loop_settings
from api.schemas import CriterionInput
from config import (
    ADAPTIVE_BOTH_FAILED,
    DEBIAS_ORDERS,
    DEBIAS_READOUT_REFUSED,
    ESCALATION_NO_TEXT,
    ESCALATION_UNAVAILABLE_AT_RUN,
    ESCALATION_WHY_CONFIDENCE,
    ESCALATIONS_FAILED_NOUNS,
    ESCALATIONS_SUMMARY,
    ESCALATIONS_SUMMARY_FAILED,
    ESCALATIONS_UNIT_NOUNS,
    FAST_UNIT_ERROR_FIX,
    READOUT_SCHEME_CHANGED,
    REFERENCE_BOX_KNOBS_OFF_NOTE,
    REFERENCE_BOX_STEPS_OFF_NOTE,
    REFERENCE_CALIBRATION_UNGUIDED,
    REFERENCE_CALLS_FAILED_NOTE,
    REFERENCE_ESCALATION_CALLS_FAILED_NOTE,
    REFERENCE_NO_ROOM_AT_RUN,
    REFERENCE_READOUTS_FAILED_ESCALATED_NOTE,
)
# Modules, not names: a test scripts the model by replacing
# `inference.calling.call_model` / `call_model_json`, and must reach the one object
# every caller uses.
from inference import calling
from inference import reading as inference_reading
from inference.exceptions import LLMCallError, ReadoutIncomplete
from llm import answers as llm_answers
from llm import boxes as llm_boxes
from llm import client as llm_client
from llm import confidence as llm_confidence
from llm.prompts import ReferenceExample, build_llm_prompt
from llm.validate import answer_validator, hits_validator, label_validator, value_validator
from metrics import escalations_total, reference_calls_total
# A module, not names: the registry is looked up at call time (tests swap it).
from models import registry as models_registry
from models.runtime import ModelSpec
from results import registry as results_registry
from results.evaluation import EvaluationError, Outcome
from results.specification import (
    AGGREGATE_FIELD,
    METRIC_FIELD,
    UNIT_FIELD,
    FieldSpec,
    RebuildContext,
    ResultSpec,
    with_metric,
)
from scoring import headline as scoring_headline
from scoring.settings import FAST_DIGITS, SCORE_HI, SCORE_LO
from service.log import logger
from units import answering, rounding
from units import combining as units_combining
from units import detail as units_detail
from units.settings import LABEL_PASS_ABOVE
from vocabulary.modality import READOUT_MODES


def _budgeted(text: str, budget: int) -> tuple[str, bool]:
    """The text truncated to the model's ``text_char_budget``, and whether it was."""
    if budget and len(text) > budget:
        logger.info("llm_eval: truncating %d chars to the %d-char budget", len(text), budget)
        return text[:budget], True
    return text, False


def model_for(opts: dict, ctx: DocumentContext) -> ModelSpec:
    """The registry entry a unit runs on: ``options.model``, else the job's
    model, else the registry default."""
    return models_registry.get_registry().resolve(
        opts.get("model") or getattr(ctx, "default_model", None)
    )


# The keys of detail.escalations — the adaptive tally LLM_RESULT's
# `escalations` field describes — and of its `why`: the reasons a unit
# escalated or tried to, the `why` label values of
# classifier_escalations_total (metrics.py). For the tests and for callers.
ESCALATIONS_KEYS: tuple[str, ...] = (
    "units", "escalated", "escalation_failed", "readout_failed", "why", "models", "summary",
)
ESCALATIONS_WHY_KEYS: tuple[str, ...] = ("confidence", "incomplete", "cap")


def _escalations(
    *, units: int, escalated: int, failed: int, readout_failed: int,
    why: dict[str, int], models: list[str],
) -> dict:
    """``detail.escalations`` from its counts, the summary written from them
    (``config.ESCALATIONS_SUMMARY``, its failed tail only when one failed)."""
    summary = ESCALATIONS_SUMMARY.format(
        escalated=escalated, units=units, unit_noun=phrasing.plural(ESCALATIONS_UNIT_NOUNS, units),
    )
    if failed:
        summary += ESCALATIONS_SUMMARY_FAILED.format(
            failed=failed, failed_noun=phrasing.plural(ESCALATIONS_FAILED_NOUNS, failed),
        )
    return {
        "units": units,
        "escalated": escalated,
        "escalation_failed": failed,
        "readout_failed": readout_failed,
        "why": {key: int(why.get(key, 0)) for key in ESCALATIONS_WHY_KEYS},
        "models": models,
        "summary": summary,
    }


def _unit_escalations(
    *, why: Optional[str] = None, answered_by: Optional[str] = None,
    readout_failed: bool = False,
) -> dict:
    """One adaptive unit's ``detail.escalations`` — itself, counted once
    (units 1). ``why`` is the reason it tried to escalate (an
    ``ESCALATIONS_WHY_KEYS`` key), None when the readout stood;
    ``answered_by`` the escalation model's id when its answer is the unit's,
    None when the escalation failed; ``readout_failed`` an incomplete /
    capped readout (which only reaches here escalated: with a failed
    escalation the unit errors)."""
    tried = why is not None
    escalated = answered_by is not None
    return _escalations(
        units=1,
        escalated=int(escalated),
        failed=int(tried and not escalated),
        readout_failed=int(readout_failed),
        why={why: 1} if tried else {},
        models=[answered_by] if escalated else [],
    )


def combine_escalations(tallies: list[dict], context: Optional[RebuildContext] = None) -> dict:
    """``detail.escalations`` of an aggregate — the ``rebuild`` of its
    declaration below (``result_specs.aggregated_detail`` calls it under
    every rule): the counted members' tallies summed. A member is a unit
    (units 1) or a document's aggregate (its pages already summed), so
    ``units`` counts the LEAF units — the pages — never the documents.
    ``models`` keeps each escalation id once, in member order; the summary
    is rewritten from the sums. The level's ``context`` changes nothing (a
    tally is counts, whatever the rule)."""
    models: list[str] = []
    for tally in tallies:
        for model_id in tally["models"]:
            if model_id not in models:
                models.append(model_id)
    return _escalations(
        units=sum(t["units"] for t in tallies),
        escalated=sum(t["escalated"] for t in tallies),
        failed=sum(t["escalation_failed"] for t in tallies),
        readout_failed=sum(t["readout_failed"] for t in tallies),
        why={key: sum(t["why"][key] for t in tallies) for key in ESCALATIONS_WHY_KEYS},
        models=models,
    )


def combine_answers(answers: list[dict], context: Optional[RebuildContext]) -> dict:
    """``detail.answer`` of an aggregate — the ``rebuild`` of its
    declaration below: ``llm.answers.combine`` over the counted members'
    answers and the level's result unit (``context.unit``, its rule's
    formula), by the level's rule (any / worst keep the member the rule chose,
    ``context.chosen``), the criterion's RESOLVED answer and whether it has a
    verdict. Its own output goes back in, so the levels nest.

    Raises:
        ValueError: No ``context`` — a hits or label answer is only aggregated by
            ``analysis.aggregate``'s answer branch, which always passes one.
    """
    if context is None:
        raise ValueError("a hits or label answer is rebuilt with its level's context (the rule, "
                         "the result unit, the resolved answer, whether it has a verdict)")
    return llm_answers.combine(answers, rule=context.rule, answer=context.options["answer"],
                               judged=context.judged, unit=context.unit, chosen=context.chosen)


# `detail.answer`'s keys per answer type (llm.answers.LABEL_DETAIL / HITS_DETAIL, declared
# beside their producers) as FieldSpecs — the generated `$defs.answer_detail` is the union on
# `type` of the two (common.apidocs.generate.union_on; test_api_schemas.py), which LLM_RESULT's
# `answer` references (`ref`).
LABEL_DETAIL_FIELDS: dict[str, FieldSpec] = {
    key: FieldSpec(f.description, f.kind, nullable=f.nullable, when=f.when)
    for key, f in llm_answers.LABEL_DETAIL.items()
}
HITS_DETAIL_FIELDS: dict[str, FieldSpec] = {
    key: FieldSpec(f.description, f.kind, nullable=f.nullable)
    for key, f in llm_answers.HITS_DETAIL.items()
}
VALUE_DETAIL_FIELDS: dict[str, FieldSpec] = {
    key: FieldSpec(f.description, f.kind, nullable=f.nullable)
    for key, f in llm_answers.VALUE_DETAIL.items()
}

# When `hint` and `confidence` are present: a hits, label or value answer has neither.
_RATING_WHEN = "the answer is the 1-10 rating (options.answer unset or rating)"


# The detail an `llm` result carries — declared here, beside the code that
# builds it, and registered by type (results.registry). Checked against
# real output by unit-tests/classifier/test_result_specs.py.
LLM_RESULT = ResultSpec(
    type="llm",
    metric="score",
    metric_from="score",
    fields={
        "metric": METRIC_FIELD,
        "value": FieldSpec(
            f"The model's score, {SCORE_LO}-{SCORE_HI}; under a rating `mean` the members' mean, "
            "unrounded; a hits, label or value answer (options.answer): "
            f"{SCORE_HI} PASS / {SCORE_LO} FAIL — under a `mean` / `sum` aggregate too, where it is "
            f"the aggregate's score (never a mean of the members' {SCORE_HI}s and {SCORE_LO}s); "
            "null for a label choice / levels without pass.labels, which has no verdict",
            "number", nullable=True,
        ),
        "hint": FieldSpec("The rubric the model was asked to use", "string", stable=True,
                          when=_RATING_WHEN),
        "model": FieldSpec(
            "The registry id of the model that answered (GET /models): options.model, "
            "else the request's model, else the registry default — under options.mode "
            "'adaptive', the escalation model's id when it escalated "
            "(detail.escalation); under a `mean` aggregate, the first member's (adaptive "
            "members may differ — each unit's is in items[])", "string", stable=True,
        ),
        "image_sent": FieldSpec(
            "Whether the page image was attached to the call that answered (never, for "
            "a text-only model); under a `mean` aggregate, the first member's (each "
            "unit's is in items[])", "boolean",
            stable=True,
        ),
        "text_sent": FieldSpec(
            "The text attached to the call that answered: `{chars, truncated, budget, "
            "source}` (budget: that model's text_char_budget)", "object",
        ),
        "confidence": FieldSpec(
            "How sure the model was, measured per models.yaml `confidence.method` "
            "(llm.confidence): `{method, source: logprobs | sampling | stated | readout, "
            "headline: stated | calibrated | readout, stated, stated_defaulted, calibrated, "
            "verdict_probability, band: {PASS, MARGINAL, FAIL}, distribution: "
            "{\"1\"..\"10\"}, expected_score, entropy_bits, certainty, coverage, "
            "unresolved: [{values, mass}], samples: null | {asked, answered, agreement, "
            "stated_mean}, note}` — the distribution keys are null when source is "
            "`stated`; under options.mode 'fast' method and source are `readout` (the "
            "one-token readout's digit probabilities, score = digit + 1), `stated` is "
            "null, headline is `readout` (or `calibrated` after the entry's "
            "fast.calibration.rating), and the block adds `unseen_bound` (an estimate of "
            "what the digits missing from the top-k hold); under options.mode 'adaptive' "
            "it is the readout's block when the readout stood and the escalation model's "
            "measured block when it escalated",
            "object", when=_RATING_WHEN,
        ),
        "answer": FieldSpec(
            "A hits, label or value answer (options.answer {type: hits}, {type: label, kind: yesno "
            "/ choice / levels} or {type: value, format}) — what the model answered, in place of "
            "`hint` and `confidence`: "
            "hits `{type, count, censored, confidence, source, calibrated, coverage, unseen_bound, "
            "unresolved_mass, readout, calls, tokens, stated_defaulted}`, label `{type, kind, "
            "label, index, confidence, source, calibrated, coverage, unseen_bound, readout, "
            "tokens, stated_defaulted}` plus, on a debiased readout (options.answer.debias), "
            "`orders` — each of its two readouts' own data, raw —, value `{type, format, value, "
            "written, found, confidence, source, written_tokens, stated_defaulted}` "
            "(`$defs.answer_detail`, the union on `type`; GET "
            "/answer-types `result.answer`). A label's distribution and P(pass) are detail.unit's. A "
            "readout's (fast, or adaptive when it stood) or a stated answer's (reasoned, or "
            "adaptive when it escalated — `source` says which). Rebuilt at every aggregate level "
            "by its rule: any / worst / all keep the chosen member's whole (its own confidence; a "
            "value's the first member that found it / that did not); a "
            "hits mean / sum takes the level's count and the members' lowest confidence, a label "
            "mean the mixture's label and confidence. A reference-guided mean (detail.reference) "
            "pools its calls as ONE answer judged as one is: readouts their averaged "
            "distribution, reasoned calls each one's confidence as support for its own side",
            "object", when="options.answer is hits, label or value",
            rebuild=combine_answers, ref="answer_detail",
        ),
        "mode": FieldSpec(
            "How the model answered: `reasoned` | `fast` — the criterion's options.mode "
            "as sent; under 'adaptive', `fast` when the readout stood and `reasoned` when "
            "it escalated; under a `mean` aggregate, the first member's (adaptive members "
            "may differ — each unit's is in items[], and detail.escalations counts them)",
            "string", stable=True,
            when="options.mode was sent",
        ),
        "escalation": FieldSpec(
            "What the adaptive mode did: `{escalated, model, threshold, signal, why, "
            "error, fast}` — `model` the escalation model's id (CLASSIFIER_ESCALATION_MODEL), "
            "`threshold` the 0-100 confidence it escalates under (options.escalate_below, "
            "else the model's fast.escalate_below.<answer type>[.<label kind>]), `signal` the readout's "
            "confidence (null when the readout was incomplete / capped; a label without a verdict — "
            "a choice / levels without pass.labels — its label's own probability), `why` null | "
            "'confidence 62 < 80' | the readout's "
            "'readout incomplete: …' / 'probability cap reached: …', `error` null or why "
            "the escalation failed (the readout's answer then stands, escalated false), "
            "`fast` null or — only when it escalated — the readout it replaced: "
            "`{model, score, verdict, confidence, label, count, coverage}` (score / verdict / "
            "confidence null when the readout was incomplete, and score / verdict for a label "
            "without a verdict; `label` a label answer's label, "
            "`count` a hits answer's count, null otherwise; a value answer's adds `value`, the "
            "value it read — null when not found or unreadable)",
            "object", when="options.mode was 'adaptive'",
        ),
        "escalations": FieldSpec(
            "What the adaptive mode did across the pages this result covers: `{units, "
            "escalated, escalation_failed, readout_failed, why: {confidence, incomplete, cap}, "
            "models, summary}` — `units` the pages counted (a unit counts itself, units 1; an "
            "aggregate sums its members', so a criterion's are its documents' pages added; an "
            "errored or skipped unit is excluded, as from the aggregate's `values`), "
            "`escalated` those the escalation model answered, `escalation_failed` those whose "
            "escalation failed (the readout's answer stood), `readout_failed` those whose "
            "readout could not be read (incomplete / capped — each escalated), `why` each "
            "page that escalated or tried to, by reason (they add up to escalated + "
            "escalation_failed), `models` the escalation model ids that answered, `summary` "
            "e.g. 'escalated on 2 of 5 pages' (+ ' and 1 escalation failed'). Rebuilt at "
            "every aggregate level from all its members, under every rule (never one "
            "member's), and kept under `mean`",
            "object", when="options.mode was 'adaptive'", rebuild=combine_escalations,
        ),
        "reference": REFERENCE_FIELD,
        "unit": UNIT_FIELD,
        "aggregate": AGGREGATE_FIELD,
    },
    notes=(
        "The model's answer is the top-level score / verdict / confidence / reason; "
        "detail records what it was shown.",
        "A rating is judged under the criterion's rating pass block (options.answer.pass; "
        "the default bands when unset); the box loop locates when the score reaches its "
        "pass.min.",
        "The top-level confidence is detail.confidence.stated unless the model's "
        "models.yaml entry says `headline: calibrated` and this answer has the "
        "calibration's signal (then detail.confidence.calibrated).",
        "Under options.mode 'fast' the answer is a one-token readout: the verdict is the "
        "band with the most probability, the score the most probable score inside it, "
        "the confidence round(100 × that band's probability) and the reason a "
        "service-written line of the three band probabilities.",
        "Under options.mode 'adaptive' the readout answers unless its confidence is under "
        "the threshold or it could not be read; then the escalation model's reasoned "
        "scoring call answers (detail.model, detail.confidence and every top-level field "
        "are its), guided by the same examples when the criterion is. A failed escalation "
        "keeps a complete "
        "readout's answer (detail.escalation.error); the unit errors only when the "
        "readout was incomplete too. detail.escalations counts what happened over every "
        "page the result covers ('escalated on 2 of 5 pages'); each page's "
        "detail.escalation is in items[].",
        "A hits, label or value answer (options.answer {type: hits | label | value}) reports "
        "`answer` instead of `hint` and `confidence`: a count PASSES at pass.min or more, a "
        f"label iff its P(pass) — rounded, detail.unit.bands.PASS — is over {LABEL_PASS_ABOVE}, "
        f"a value when it was found (score {SCORE_HI}, else FAIL and {SCORE_LO}; never "
        "MARGINAL), the top-level confidence the answer's; a choice / levels without pass.labels "
        "has no verdict and reports its label alone. A label yesno's box loop runs on a yes, a "
        "value's where it was found; a count never locates.",
        "Box-loop results are in `localization`, not `detail`.",
        "A cv criterion answered by the llm fallback has this shape, `reference` included.",
    ),
)

# The keys of detail.escalation and of its `fast` (the readout an escalation
# replaced) — the shape LLM_RESULT's `escalation` field describes, built by
# _adaptive below; for the tests and for callers. A value answer's `fast` adds
# its readout's `value` (ESCALATION_FAST_VALUE_KEYS), so every other answer's
# stays byte-identical.
ESCALATION_KEYS: tuple[str, ...] = (
    "escalated", "model", "threshold", "signal", "why", "error", "fast",
)
ESCALATION_FAST_KEYS: tuple[str, ...] = (
    "model", "score", "verdict", "confidence", "label", "count", "coverage",
)
ESCALATION_FAST_VALUE_KEYS: tuple[str, ...] = ESCALATION_FAST_KEYS + ("value",)


@results_registry.result_spec(LLM_RESULT)
async def evaluate(c: CriterionInput, ctx: DocumentContext) -> Outcome:
    """Score ``c`` with one model call (or its guided calls); locate it when
    ``options.boxes``."""
    guide = ctx.references.guide(c, ctx.item) if ctx.references is not None else None
    return await evaluate_with(c.name, c.resolved_options(), ctx, reference=guide,
                               judged=c.has_verdict())


@results_registry.result_spec(LLM_RESULT)
async def evaluate_with(
    name: str,
    opts: dict,
    ctx: DocumentContext,
    *,
    reference: Optional[CriterionGuide] = None,
    judged: bool = True,
) -> Outcome:
    """Score under RESOLVED llm options — one call, or the reference-guided
    calls combined — then the loop if asked.

    ``judged`` is whether the criterion's answer has a verdict
    (``CriterionInput.has_verdict``): false only for a label choice / levels
    without ``pass.labels``, whose readout reason names its labels'
    probabilities alone (``config.FAST_LABEL_REASON_UNJUDGED`` — no P(pass)). It
    is never the criterion's ``score``: a ``score: false`` criterion runs and
    reports exactly as a ``score: true`` one (``score`` only leaves the
    overall, ``analysis.weighting``).

    A hits, label or value ``opts["answer"]`` answers a count, a label or the value read: reasoned
    by its prompt and validator (call kind ``answer``), fast by
    :func:`_answer_readout`, adaptive by both (the escalation's kind
    ``escalate_answer``); never measured (no ``detail.confidence``, no
    ``detail.hint`` — ``detail.answer`` instead; its resolved options carry no
    ``hint``), guided like a rating (its calls combined by its own formula), and
    it locates only as a yesno answered yes or a value that was found.

    Raises:
        inference.exceptions.LLMCallError: The scoring call failed (HTTP error, or no
            parseable answer after MAX_LLM_RETRIES) — for guided calls, every
            one of them did; a readout's own request failed. The scheduler
            turns it into ``status: "error"``.
        EvaluationError: A guiding reference was deleted after submit, the
            model is text-only and the item has no text at all, a fast
            readout was incomplete / capped, or an adaptive one was AND its
            escalation failed, or a hits or label answer's readout scheme no
            longer fits the model (the registry changed).
    """
    spec = model_for(opts, ctx)
    _, layer = await ctx.text_document(opts["ocr"])
    text, truncated = _budgeted(layer.text, spec.text_char_budget)
    # A text-only model is never shown the page: build_llm_prompt drops the
    # image for it (and words the prompt for text); `image_b64` here is what
    # was SENT.
    page_b64 = ctx.image_b64()
    image_b64 = page_b64 if spec.vision else None
    if not spec.vision and not text.strip():
        raise EvaluationError(
            f"no text available for a text-only model ({spec.id!r}): this page has no "
            f"text layer (source {layer.source!r}) — use a vision model, or OCR"
        )

    def prompt(examples: Optional[list[ReferenceExample]] = None) -> dict:
        return build_llm_prompt(
            page_b64,
            name,
            opts["hint"],
            text,
            document_kind=ctx.doc.kind,
            text_truncated=truncated,
            references=examples,
            model=spec,
        )

    mode = opts.get("mode")
    # A hits, label or value options.answer — the RESOLVED one; None or a rating is the 1-10 rating.
    typed_answer = (opts.get("answer") if llm_answers.reports_answer("llm", opts.get("answer"))
                    else None)
    typed = typed_answer is not None
    # The rating pass block every rating verdict is read under: the criterion's, else the
    # default bands (the box gate's default).
    rating_pass = answering.rating_pass("llm", opts)
    reference_detail: Optional[dict] = None
    # What the reported answer's call was: its model and what it was sent —
    # the criterion's own unless an adaptive readout escalated.
    answered = _Sent(spec, image_b64 is not None, _text_sent(text, truncated, spec, layer))
    detail_mode = mode
    escalation_detail: Optional[dict] = None
    escalations_detail: Optional[dict] = None
    # detail.answer of a hits or label answer: the readout's, the stated one's, or —
    # adaptive — the escalation's when it escalated (the box gate reads it).
    answer_detail: Optional[dict] = None
    confidence_block: Optional[dict] = None
    # The unit this answer is judged from (units.unit.Unit — ZT-603 phase 3b): the readout's
    # distribution, a measured one, or a point; a label's over its labels.
    unit: Optional[Any] = None
    # Guided (the request's references hold examples for it — every mode and answer type,
    # ZT-603 phase 7b): one call per example group on its model, combined by
    # options.reference.combine — the answer type's own aggregate formula.
    guided = _guided(reference)
    if mode == "fast":
        # The one-token readout (guided: one per call group, combined), posted once, no retry.
        if typed:
            answer, answer_detail, unit, reference_detail = await _fast_answer(
                name, opts, spec, ctx, page_b64, text, text_truncated=truncated,
                answer=typed_answer, judged=judged, guide=reference,
            )
            headline = answer["confidence"]
        else:
            answer, confidence_block, headline, unit, reference_detail = await _fast(
                name, opts, spec, ctx, page_b64, text, text_truncated=truncated,
                rating_pass=rating_pass, guide=reference,
            )
    elif mode == "adaptive":
        # The readout, then — when it is unsure or unreadable — the reasoned
        # call on the escalation model; guided, both by the same examples.
        result = await _adaptive(
            name, opts, spec, ctx, page_b64, text, layer, text_truncated=truncated,
            judged=judged, answer=typed_answer, rating_pass=rating_pass, guide=reference,
        )
        answer, confidence_block, headline = result.answer, result.block, result.headline
        answer_detail = result.answer_detail
        unit = result.unit
        escalation_detail = result.escalation
        escalations_detail = result.escalations
        detail_mode = result.mode
        reference_detail = result.reference
        if result.sent is not None:
            answered = result.sent
    elif typed and guided:
        # A reasoned hits, label or value answer's guided calls, combined by its own formula.
        combined, calls, rows, _ = await _guided_answer(
            name, spec, ctx, reference, page_b64, text, truncated=truncated,
            answer=typed_answer, judged=judged,
        )
        _record(ctx, name, "scoring", calls, reference, rows, typed=True)
        if combined is None:
            raise calls.first_error()
        answer, answer_detail, unit = (
            scoring_headline.headline_of(combined), combined["detail"], combined["unit"]
        )
        headline = combined["confidence"]
        reference_detail = _reference_detail(reference, calls, reference.options["combine"], rows)
    elif typed:
        # A reasoned hits or label answer: the count / the label asked for and parsed as text
        # (call kind `answer`, never measured).
        answer = await calling.call_model(
            build_llm_prompt(
                page_b64, name, None, text, document_kind=ctx.doc.kind,
                text_truncated=truncated, model=spec, answer=typed_answer,
            ),
            label=f"answer/{name}", validator=_answer_validator(name, typed_answer, judged),
            model=spec,
        )
        answer_detail, unit = _stated(answer, typed_answer, judged)
        headline = answer["confidence"]
    elif guided:
        answer, calls, rows = await _guided_rating(
            name, opts, spec, ctx, reference, page_b64, text, truncated=truncated,
            rating_pass=rating_pass,
        )
        _record(ctx, name, "scoring", calls, reference, rows, typed=False)
        if answer is None:
            raise calls.first_error()
        reference_detail = _reference_detail(reference, calls, reference.options["combine"], rows)
    else:
        answer = await calling.call_model(
            prompt(), label=f"score/{name}", validator=answer_validator(name, rating_pass), model=spec,
        )
    if reference is not None and reference_detail is None:
        reference_detail = reference.unapplied_detail()
    # The unit's first progress step (of two when it has boxes). Whether the
    # loop then runs or is skipped, the scheduler's task exit credits the
    # second; for a one-step unit (no boxes, or a `cv` criterion's llm
    # fallback) the cap makes this a label update only.
    progress.checkpoint(f"{name}: scored", logger=logger)

    if mode not in READOUT_MODES and not typed:
        # What the model's own sampling says about this answer (models.yaml
        # `confidence`), and which number is the headline: the stated one,
        # until the entry is flipped to `headline: calibrated` with a fitted
        # curve. (A hits or label call is never measured: its headline is
        # the answer's own.)
        confidence_block, headline = llm_confidence.assess(answer, spec.confidence, rating_pass)
        # Its unit: the score and the distribution that block reports (a point when nothing
        # was measured; a guided combine: mean, its pool's score — rule C — and the mixture of
        # its calls' measured distributions).
        unit = llm_confidence.rating_unit(answer, spec.confidence)
    if reference_detail is not None and reference_detail["applied"]:
        # A — the answer that stood was calibrated by a curve fitted on UNGUIDED answers: a
        # readout's fast.calibration leaf (applied to each guided readout before they
        # combined), or a reasoned answer's confidence.calibration headline.
        calibrated = ((answer_detail or {}).get("calibrated") if typed
                      else (confidence_block or {}).get("headline") == "calibrated")
        reference_detail["calibration"] = REFERENCE_CALIBRATION_UNGUIDED if calibrated else None

    outcome = Outcome(
        method="llm",
        score=answer["score"],
        verdict=answer["verdict"],
        confidence=headline,
        reason=answer["reason"],
        # The model's headline number is its score (null for a label without a verdict).
        detail=with_metric(
            {
                # The rating's rubric and measured confidence, or a hits /
                # label answer's detail.answer in their place.
                **({} if typed else {"hint": opts["hint"]}),
                "model": answered.spec.id,
                "image_sent": answered.image_sent,
                "text_sent": answered.text_sent,
                **({"answer": answer_detail} if typed else {"confidence": confidence_block}),
                # Only when the criterion sent options.mode, so a result
                # without it is exactly what it always was.
                **({"mode": detail_mode} if detail_mode is not None else {}),
                **({"escalation": escalation_detail} if escalation_detail is not None else {}),
                # The page's own tally (units 1); every aggregate level
                # rebuilds it from its members (combine_escalations).
                **({"escalations": escalations_detail} if escalations_detail is not None
                   else {}),
                **({"reference": reference_detail} if reference_detail is not None else {}),
            },
            "llm", answer["score"],
        ),
        localization=empty_localization(),
        text_layer=ctx.layer_ref(opts["ocr"], layer),
        unit=unit,
    )

    if opts["boxes"] is None:
        return outcome
    if not spec.supports_boxes:
        # Refused at submit; the second line, should the registry have
        # changed between the submit and this run.
        logger.info("llm_eval: '%s' asked for boxes but model %s is text-only", name, spec.id)
        return outcome
    if image_b64 is None or ctx.geometry is None:
        logger.info("llm_eval: '%s' asked for boxes but there is no page image", name)
        return outcome
    if typed:
        # A typed answer's gate is its FINAL answer — a yesno answered yes,
        # whatever `pass` says, or a value that was found — never a score (a
        # `pass: ["no"]` yesno scores 10 on a "no"); a count never locates
        # (refused at submit).
        if not llm_answers.wants_boxes(answer_detail):
            logger.info(
                "llm_eval: '%s' not located — answer %r (the loop runs on a label yesno "
                "answered yes, or a value that was found)", name,
                (answer_detail or {}).get("label", (answer_detail or {}).get("found")),
            )
            return outcome
    elif not llm_boxes.wants_boxes(opts["hint"], answer, rating_pass):
        logger.info(
            "llm_eval: '%s' not located — hint=%s score=%s (the loop needs "
            "presence/auto and a score >= the criterion's pass.min %s)",
            name, opts["hint"], answer["score"], rating_pass["min"],
        )
        return outcome

    # The loop's settings for THIS criterion: its own values, else the
    # service defaults (resolve() filled them in), passed explicitly.
    loop = box_loop_settings(opts)
    if loop["box_mode"] == "fast" and spec.fast is None:
        # Refused at submit (BOX_MODE_NO_FAST_BLOCK); the registry changed
        # since — the loop is skipped, never run reasoned, never a unit error.
        logger.warning(
            "llm_eval: '%s' not located — options.boxes.mode fast needs a fast block, "
            "and model %s has none (the registry changed since submit)", name, spec.id,
        )
        return outcome
    # The loop's reference examples: built only now (the gate passed) and
    # only when a step would show them, so a page that is not located — or a
    # criterion whose reference.boxes leaves every step off — never decodes a
    # reference page. Both box modes alike (ZT-603 phase 7b, D).
    box_guide: Optional[BoxGuide] = None
    knobs_on = loop["guide_ask"] or loop["guide_refine"] or loop["guide_verify"]
    if reference is not None and reference.applied and knobs_on:
        box_guide = await ctx.references.box_examples(
            reference, spec, with_text=loop["reference_text"],
        )

    regions, loc = await llm_boxes.locate_criterion(
        name,
        image_b64=image_b64,
        original_image=ctx.page.image_bgr,
        geometry=ctx.geometry,
        max_attempts=loop["max_attempts"],
        working_image=ctx.working_image,
        ask_b64=await ctx.ask_image_b64(),
        model=spec,
        ask_examples=box_guide.ask if box_guide else None,
        crop_examples=box_guide.crops if box_guide else None,
        guide_ask=loop["guide_ask"],
        guide_refine=loop["guide_refine"],
        guide_verify=loop["guide_verify"],
        # The marks refine's tiers, all in ORIGINAL page pixels (the frame
        # `original_image` is in), read only in marks mode: the page's own
        # PDF / SVG lines, the OCR layer this criterion's options.ocr
        # already produced, then OCR of the window alone — never under
        # ocr: "never", which asked for no recognition.
        native_lines=layer.native_lines,
        text_lines=layer.lines,
        window_lines=None if opts["ocr"] == "never" else ctx.window_lines,
        refine_mode=loop["refine_mode"],
        verify_partial=loop["verify_partial"],
        verify_min_span=loop["verify_min_span"],
        box_mode=loop["box_mode"],
    )
    outcome.regions = regions
    outcome.localization = loc.as_dict()
    if reference is not None:
        outcome.localization["references"] = [
            _box_reference_entry(name, ctx, reference, box_guide, loc, knobs_on)
        ]
    return outcome


@dataclass
class _Sent:
    """The call whose answer a unit reports: its model, and what it was sent
    (``detail.model`` / ``image_sent`` / ``text_sent``)."""

    spec: ModelSpec
    image_sent: bool
    text_sent: dict


def _text_sent(text: str, truncated: bool, spec: ModelSpec, layer: Any) -> dict:
    """``detail.text_sent`` for a call that was sent ``text`` under ``spec``'s
    budget."""
    return {
        "chars": len(text),
        "truncated": truncated,
        "budget": spec.text_char_budget,
        "source": layer.source,
    }


def _answer_validator(name: str, answer: dict, judged: bool):
    """The reasoned call's validator for a hits, label or value answer (``answer/<name>``,
    ``escalate_answer/<name>``); ``judged`` whether a label has a verdict (a hits count and a
    value always do)."""
    if answering.is_hits(answer):
        return hits_validator(name, answer)
    if answering.is_value(answer):
        return value_validator(name, answer)
    return label_validator(name, answer, judged)


def _stated(parsed: dict, answer: dict, judged: bool) -> tuple[dict, Any]:
    """A STATED hits, label or value answer's ``(detail.answer, unit)`` (a reasoned call, or an
    adaptive escalation)."""
    if answering.is_hits(answer):
        return (llm_answers.stated_hits_detail(parsed),
                llm_answers.stated_hits_unit(parsed))
    if answering.is_value(answer):
        return (llm_answers.stated_value_detail(parsed, answer),
                llm_answers.stated_value_unit(parsed, answer))
    return (llm_answers.stated_label_detail(parsed, answer, judged),
            llm_answers.stated_label_unit(parsed, answer, judged))


def _no_fast_block(spec: ModelSpec) -> EvaluationError:
    """The unit error for a fast / adaptive criterion whose model lost its
    ``fast:`` block between submit and run (the submit check refuses it
    now)."""
    return EvaluationError(
        f"model {spec.id!r} has no fast block in models.yaml any more (the registry "
        f"changed after this job was submitted){FAST_UNIT_ERROR_FIX}"
    )


async def _readout(
    name: str,
    opts: dict,
    spec: ModelSpec,
    page_b64: Optional[str],
    text: str,
    *,
    document_kind: str,
    text_truncated: bool,
    rating_pass: dict,
    references: Optional[list[ReferenceExample]] = None,
    label_suffix: str = "",
) -> tuple[dict, Any]:
    """The one-token readout for one unit, rated: ``(rated, readout)``.

    ONE ``inference.reading.call_readout`` (label ``fast/<name>``, kind ``fast``) of
    ``build_llm_prompt(style="fast")`` — the digits 0-9, score = digit + 1 —
    and ``llm.confidence.rate_readout`` over it under the criterion's ``rating_pass`` block,
    after the entry's ``fast.calibration.rating`` temperature when one is fitted. ``rated``
    has the scoring answer's keys (score, verdict, confidence, reason) and
    the ``block`` (``detail.confidence``); ``readout`` is the
    ``common.logprobs.OptionReadout``. A guided call (one of :func:`_guided_readout`'s) passes
    its ``references`` (each caption's score on the readout's 0-9 scale) and its
    ``label_suffix`` (``/ref<k>``); calibrated exactly as an unguided readout (A).

    Raises:
        EvaluationError: The model has no ``fast:`` block any more (the
            registry changed after submit).
        inference.exceptions.ReadoutIncomplete / ReadoutCapped: The readout could not
            be believed — the caller decides (fast fails the unit, adaptive
            escalates).
        inference.exceptions.LLMCallError: The request failed (a server refusing
            ``top_logprobs`` is named).
    """
    if spec.fast is None:
        raise _no_fast_block(spec)
    prompt = build_llm_prompt(
        page_b64, name, opts["hint"], text,
        document_kind=document_kind, text_truncated=text_truncated, model=spec, style="fast",
        references=references,
    )
    readout = await inference_reading.call_readout(
        prompt, labels=FAST_DIGITS, label=f"fast/{name}{label_suffix}", model=spec,
    )
    rated = llm_confidence.rate_readout(readout, rating_pass, spec.fast.calibration_for("rating"))
    logger.info(
        "llm_eval: '%s' fast readout on %s → %s (%s, confidence %d, coverage %.3f)",
        name, spec.id, rated["score"], rated["verdict"], rated["confidence"], readout.coverage,
    )
    return rated, readout


async def _answer_readout(
    name: str,
    opts: dict,
    spec: ModelSpec,
    page_b64: Optional[str],
    text: str,
    *,
    document_kind: str,
    text_truncated: bool,
    answer: dict,
    judged: bool,
    references: Optional[list[ReferenceExample]] = None,
    label_suffix: str = "",
) -> tuple[dict, Any]:
    """A hits, label or value answer's readout for one unit, rated: ``(rated, readout)`` — beside
    :func:`_readout`, which stays the 1-10 rating's. A guided call (one of
    :func:`_guided_readout`'s) passes its ``references`` — every prompt of it carries them: a
    debiased answer's two orders and a hits number path's continuations (their prefix) — and its
    ``label_suffix`` (``/ref<k>``); each readout is calibrated exactly as an unguided one (A).
    Each scheme is computed on the RUN-TIME spec by the same function the submit check called:

      * value — no scheme: ONE written answer (``build_llm_prompt(style="fast")`` for the
        value, ``inference.reading.call_written``, label ``fast/<name>``, kind ``fast``;
        greedy, posted once, at most ``config.VALUE_FAST_MAX_TOKENS``), read by
        ``llm.answers.read_written_value`` — an empty answer (the end token alone, its
        probability listed) is not found; an answer that reached the ceiling, carries no token
        probabilities (an empty one included) or does not parse as the format raises
        ``inference.exceptions.ReadoutIncomplete`` with its sentence (fast fails the unit, adaptive
        escalates) — and rated by ``rate_written_value`` (never calibrated). ``rated`` is
        ``{score, verdict, confidence, reason, value, found, signal, detail, unit}``; the
        ``readout`` returned is the ``Written`` answer;

      * hits — ``llm.answers.hits_scheme`` (one digit, or the number written out with its
        unwritten digit branches resolved by prefilled continuations on an entry with
        ``fast.prefill``): ``llm.client.call_hits_readout`` (label ``fast/<name>``, its
        continuations ``resolve/<name>#k``), then ``llm.answers.rate_hits`` — after the entry's
        ``fast.calibration.hits`` on the one-digit path. ``rated`` is ``{score, verdict,
        confidence, reason, count, signal, unit, detail}``;
      * label — ``llm.answers.readout_scheme`` (letters, digits when a label is a readout
        letter, number codes above the entry's ``label_cap``): ONE ``call_readout`` (label
        ``fast/<name>``, kind ``fast``), then ``llm.answers.rate_label`` — after the entry's
        ``fast.calibration.label.<kind>`` when one is fitted (never on codes). ``rated`` is
        ``{score, verdict, confidence, reason, label, index, signal, detail, unit}``. A
        DEBIASED yesno / choice (``options.answer.debias``) posts TWO readouts, in order: the
        labels as listed (``fast/<name>``), then reversed (``build_llm_prompt(reverse=True)``,
        label ``fast_reversed/<name>``, kind ``fast``; the same scheme — its symbols name
        positions); either refused or capped raises that refusal, named by its order
        (``config.DEBIAS_READOUT_REFUSED``: fast fails the unit, adaptive escalates — a given
        readout refused posts no reversed one); ``rate_label(reversed_readout=)`` reads the
        mean of the two RAW readouts — no calibration (the leaf was fitted on the given order
        alone), so none is passed. The ``readout`` returned is the given order's.

    ``detail`` = ``detail.answer``.

    Raises:
        EvaluationError: The model has no ``fast:`` block any more, or the
            scheme cannot read the answer on it now
            (``config.READOUT_SCHEME_CHANGED`` — the registry changed after
            submit).
        inference.exceptions.ReadoutIncomplete / ReadoutCapped: The readout could not
            be believed — the caller decides.
        inference.exceptions.LLMCallError: The request failed.
    """
    if spec.fast is None:
        raise _no_fast_block(spec)
    if answering.is_value(answer):
        prompt = build_llm_prompt(
            page_b64, name, None, text,
            document_kind=document_kind, text_truncated=text_truncated, model=spec, style="fast",
            answer=answer, references=references,
        )
        written = await inference_reading.call_written(prompt, label=f"fast/{name}{label_suffix}",
                                                       model=spec)
        try:
            read = llm_answers.read_written_value(written, answer)
        except llm_answers.ValueUnreadable as exc:
            # The readout's refusal, as an unreadable one-token readout's: fast fails the unit,
            # adaptive escalates (`why` the sentence, counted as incomplete).
            raise ReadoutIncomplete(exc.summary, summary=exc.summary) from exc
        rated = llm_answers.rate_written_value(read, answer)
        logger.info(
            "llm_eval: '%s' value fast readout (%s) on %s → found %s (%s, confidence %d)",
            name, answer["format"], spec.id, rated["found"], rated["verdict"], rated["confidence"],
        )
        return rated, written
    if answering.is_hits(answer):
        try:
            scheme = llm_answers.hits_scheme(answer, spec.fast)
        except llm_answers.HitsSchemeError as exc:
            why = exc.message(name, spec.id, models_registry.get_registry().prefill_ids())
            raise EvaluationError(READOUT_SCHEME_CHANGED.format(model=spec.id, why=why)
                                  + FAST_UNIT_ERROR_FIX) from exc
        prompt = build_llm_prompt(
            page_b64, name, None, text,
            document_kind=document_kind, text_truncated=text_truncated, model=spec, style="fast",
            answer=answer, scheme=scheme, references=references,
        )
        readout = await llm_client.call_hits_readout(
            prompt, scheme, label=f"fast/{name}{label_suffix}", model=spec)
        rated = llm_answers.rate_hits(readout, scheme, answer,
                                      calibration=spec.fast.calibration_for("hits"))
        logger.info(
            "llm_eval: '%s' hits fast readout (%s) on %s → %s (%s, confidence %d, coverage %.3f, "
            "calls %d)", name, scheme.kind, spec.id, rated["count"], rated["verdict"],
            rated["confidence"], readout.coverage, readout.steps,
        )
        return rated, readout
    try:
        scheme = llm_answers.readout_scheme(answer, spec.fast)
    except llm_answers.AnswerSchemeError as exc:
        raise EvaluationError(
            READOUT_SCHEME_CHANGED.format(model=spec.id, why=exc.message(name, spec.id))
            + FAST_UNIT_ERROR_FIX
        ) from exc
    codes = (scheme.code_lo, scheme.code_hi) if scheme.code_lo is not None else None

    def label_prompt(reverse: bool) -> dict:
        return build_llm_prompt(
            page_b64, name, None, text,
            document_kind=document_kind, text_truncated=text_truncated, model=spec, style="fast",
            answer=answer, scheme=scheme, references=references,
            **({"reverse": True} if reverse else {}),
        )

    if not llm_answers.is_debiased(answer):
        readout = await inference_reading.call_readout(
            label_prompt(False), labels=scheme.symbols, label=f"fast/{name}{label_suffix}",
            model=spec, codes=codes,
        )
        rated = llm_answers.rate_label(
            readout, scheme, answer, judged=judged,
            calibration=spec.fast.calibration_for("label", answering.kind_of(answer)))
        # Its own line: the rating's prints a score with %d, which a label
        # without a verdict does not have.
        logger.info(
            "llm_eval: '%s' label fast readout (%s) on %s → %r (%s, confidence %d, coverage %.3f)",
            name, scheme.kind, spec.id, rated["label"], rated["verdict"], rated["confidence"],
            readout.coverage,
        )
        return rated, readout
    # Debiased (options.answer.debias): the labels as listed, then reversed — each its own
    # readout, posted once, in that order (the second shares the first's cached prefix: the
    # prompts differ only in the list). Either refused or capped is the readout's failure
    # (named by its order); the answer is the mean of the two RAW readouts — no calibration:
    # the kind's leaf was fitted on the given order alone and describes neither the reversed
    # readout nor the mean.
    given_order, reversed_order = DEBIAS_ORDERS
    given = await _order_readout(
        label_prompt(False), scheme, label=f"fast/{name}{label_suffix}", spec=spec, codes=codes,
        order=given_order)
    reversed_ = await _order_readout(
        label_prompt(True), scheme, label=f"fast_reversed/{name}{label_suffix}", spec=spec,
        codes=codes, order=reversed_order)
    rated = llm_answers.rate_label(given, scheme, answer, judged=judged, reversed_readout=reversed_)
    logger.info(
        "llm_eval: '%s' debiased label fast readouts (%s) on %s → %r (%s, confidence %d, "
        "coverage %.3f / %.3f)", name, scheme.kind, spec.id, rated["label"], rated["verdict"],
        rated["confidence"], given.coverage, reversed_.coverage,
    )
    return rated, given


async def _order_readout(prompt: dict, scheme: Any, *, label: str, spec: ModelSpec,
                         codes: Optional[tuple[int, int]], order: str) -> Any:
    """One readout of a debiased label answer (``order``: ``config.DEBIAS_ORDERS``):
    ``inference.reading.call_readout``, its refusal re-raised as the same class (so fast and
    adaptive treat it as any refused readout: ``reason``, the readout) with its summary —
    and its ``service_summary`` — naming the order (``config.DEBIAS_READOUT_REFUSED``)."""
    try:
        return await inference_reading.call_readout(prompt, labels=scheme.symbols, label=label,
                                                    model=spec, codes=codes)
    except ReadoutIncomplete as exc:
        summary = DEBIAS_READOUT_REFUSED.format(summary=exc.summary, order=order)
        raise type(exc)(summary, summary=summary, readout=exc.readout,
                        service_summary=DEBIAS_READOUT_REFUSED.format(
                            summary=exc.service_summary, order=order)) from exc


# ---------------------------------------------------------------------------
# Reference-guided calls (ZT-603 phase 7b): every answer type, every mode
# ---------------------------------------------------------------------------


def _guided(guide: Optional[CriterionGuide]) -> bool:
    """Whether a unit's guide applies (it has examples): its calls are guided."""
    return guide is not None and guide.applied


@dataclass
class _GuidedCalls:
    """One guided stage's calls (``_guided_calls``): the plan (example indices per call), each
    call's result or its exception, the survivors, and the candidate's image count."""

    plan: list[list[int]]
    results: list[Any]
    survivors: list[tuple[int, Any]]
    candidate: int

    def first_error(self) -> Optional[BaseException]:
        return next((r for r in self.results if isinstance(r, BaseException)), None)

    def failure(self) -> Optional[BaseException]:
        """What a guided READOUT stage whose every call failed raises: the first REFUSED readout
        (``inference.exceptions.ReadoutIncomplete`` / ``ReadoutCapped``) when any call was
        refused — whatever the call order, so adaptive escalates (its trigger) and a fast unit's
        error is
        that refusal's — else the first error (every call a transport error: the unit errors,
        as an unguided readout's does)."""
        refused = next((r for r in self.results if isinstance(r, ReadoutIncomplete)),
                       None)
        return refused if refused is not None else self.first_error()


def _shown(guide: CriterionGuide, images: dict[int, str], call: list[int]) -> list[ReferenceExample]:
    """The examples of one call as the prompt needs them: each one's re-judged verdict, stored
    score, reason (null for a readout's service sentence → none), composite and expected
    answer (its caption speaks the answer type) — a label in the REQUEST criterion's spelling
    (``llm.answers.spelled_as``: its entry with the same ``label_key``), never the
    reference's."""
    out = []
    for i in call:
        e = guide.examples[i]
        answer = e["expected"].get("answer")
        if (answer or {}).get("type") == "label" and guide.answer is not None:
            answer = {**answer, "label": llm_answers.spelled_as(answer["label"], guide.answer)}
        out.append(ReferenceExample(
            criterion=e["criterion"],
            verdict=e["expected"]["verdict"],
            # As stored: an integer prints as it always did; a decimal as stored.
            score=e["expected"]["score"],
            reason=e["expected"].get("reason") or "",
            image_b64=images[i],
            whole_page=e.get("region_source") == "whole_page",
            answer=answer,
        ))
    return out


async def _guided_calls(guide: CriterionGuide, ctx: DocumentContext, spec: ModelSpec,
                        call_one: Any, *, candidate: int) -> _GuidedCalls:
    """One guided stage on ``spec``: the calls planned to fit ITS ``max_images_per_prompt``
    (``plan_calls`` — a label answer pairs two different labels), the composites read once per
    job (a reference deleted after submit raises ``EvaluationError``), every call
    ``call_one(k, examples)`` run concurrently (each its own slot of the model's
    ``max_concurrent``), counted in ``classifier_reference_calls_total{kind="scoring"}``. A
    call's failure is kept as its result (an ``EvaluationError`` — the registry changed since
    submit — is raised at once: every call would hit it); a cancel re-raises.

    Raises:
        EvaluationError: No call can be planned — ``spec`` takes fewer than two images now (the
            registry changed since submit, which refuses such a model):
            ``config.REFERENCE_NO_ROOM_AT_RUN``.
    """
    plan = plan_calls(guide.examples, spec.max_images_per_prompt, by_label=guide.by_label)
    if not plan:
        raise EvaluationError(REFERENCE_NO_ROOM_AT_RUN.format(
            model=spec.id, images=spec.max_images_per_prompt))
    images = {i: await ctx.references.image_b64(guide.examples[i]) for call in plan for i in call}
    results = await asyncio.gather(
        *(call_one(k, _shown(guide, images, call)) for k, call in enumerate(plan)),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, Exception):
            raise result  # a cancel: the job is being torn down
    for result in results:
        if isinstance(result, EvaluationError):
            raise result
    survivors = [(k, r) for k, r in enumerate(results) if not isinstance(r, BaseException)]
    reference_calls_total.labels(kind="scoring", outcome="ok").inc(len(survivors))
    if len(results) > len(survivors):
        reference_calls_total.labels(kind="scoring", outcome="failed").inc(
            len(results) - len(survivors)
        )
    return _GuidedCalls(plan, list(results), survivors, candidate)


def _combine_typed(survivors: list[tuple[int, dict]], rule: str, answer: dict,
                   judged: bool, *, readouts: bool = False,
                   cap: Optional[int] = None) -> tuple[dict, Optional[int]]:
    """A hits, label or value answer's guided calls combined by ``options.reference.combine``.
    ``any`` / ``all`` are its OWN aggregate formula — exactly what an aggregate level does over
    the same units (``analysis.aggregate._answer_level``): each call's unit
    ``units.combining.combine``d under the rule (``all`` → worst), the ``units.combining.pick``ed
    call kept whole (its score, verdict, confidence and reason), ``detail.answer`` rebuilt by
    ``llm.answers.combine``, the unit tagged with the rule as a level's is. A ``mean`` POOLS the
    calls into ONE answer judged as one is (the user's rule C, ``llm.answers.guided_mean`` —
    ``units.pooling.pool_readouts`` for ``readouts``, a fast / adaptive criterion's guided
    readouts, ``cap`` a hits scheme's "C or more" count; ``units.pooling.pool_stated`` for
    reasoned calls): its unit the pool's, untagged. Returns ``(combined, the chosen call or
    None)`` — ``combined`` has a rated readout's keys (``signal`` = the confidence; ``label`` /
    ``count`` / ``value`` the answer's)."""
    members = [r for _, r in survivors]
    which = units_combining.normal_rule(rule)
    call: Optional[int] = None
    if which == "mean":
        out = llm_answers.guided_mean(members, answer, judged=judged, readouts=readouts, cap=cap)
    else:
        unit_list = [m["unit"] for m in members]
        block = answering.pass_block("llm", {"answer": answer})
        result = units_combining.combine(unit_list, which, judged=judged,
                                         pass_indexes=answering.pass_indexes(answer, block))
        chosen = units_combining.pick(unit_list, which, judged=judged)
        detail = llm_answers.combine([m["detail"] for m in members], rule=which, answer=answer,
                                     judged=judged, unit=result, chosen=chosen)
        out = {k: members[chosen][k] for k in ("score", "verdict", "confidence", "reason")}
        out.update(detail=detail, unit=result)
        call = survivors[chosen][0]
    detail = out["detail"]
    out.update(signal=out["confidence"], label=detail.get("label"), count=detail.get("count"),
               value=detail.get("value"))
    return out, call


def _rows(calls: _GuidedCalls, rule: str, chosen: Optional[int], *, typed: bool, opts: dict,
          verdict_probability: Any = None) -> list[dict]:
    """``detail.reference.calls``: one row per call — ``{call, images, score, verdict,
    confidence, verdict_probability, reason, chosen, error}`` for a rating (today's; a readout's
    verdict probability its block's), ``{call, images, score, verdict, confidence, reason,
    answer, unit, chosen, error}`` for a hits, label or value answer (``answer`` the call's
    ``detail.answer``, ``unit`` its ``detail.unit`` — each call's own data, as a level hands its
    members' units up). ``chosen``: the call an any / all kept, every answered call under
    mean."""
    rows = []
    for k, (call, result) in enumerate(zip(calls.plan, calls.results)):
        failed = isinstance(result, BaseException)
        row: dict[str, Any] = {
            "call": k,
            "images": len(call) + calls.candidate,
            "score": None if failed else result["score"],
            "verdict": None if failed else result["verdict"],
            "confidence": None if failed else result["confidence"],
        }
        if not typed:
            row["verdict_probability"] = None if failed else verdict_probability(result)
        row["reason"] = None if failed else result["reason"]
        if typed:
            row["answer"] = None if failed else result["detail"]
            row["unit"] = None if failed else units_detail.report_for(result["unit"], "llm", opts)
        row["chosen"] = (k == chosen) if rule != "mean" else not failed
        row["error"] = str(result) if failed else None
        rows.append(row)
    return rows


def _record(ctx: DocumentContext, name: str, kind: str, calls: _GuidedCalls,
            guide: CriterionGuide, rows: list[dict], *, typed: bool) -> None:
    """``references.json``: each guided call — its ``kind`` (``scoring``, or ``escalation``
    for an adaptive criterion's escalation), the examples it carried, its score and error (and
    a typed answer's ``answer``)."""
    ctx.references.record_calls(name, ctx.item, [
        {
            "kind": kind,
            "call": k,
            "images": rows[k]["images"],
            "examples": [
                {"reference_id": guide.examples[i]["reference_id"],
                 "criterion": guide.examples[i]["criterion"],
                 "composite": guide.examples[i]["composite"],
                 "polarity": guide.examples[i]["polarity"]}
                for i in call
            ],
            "score": rows[k]["score"],
            "error": rows[k]["error"],
            **({"answer": rows[k]["answer"]} if typed else {}),
        }
        for k, call in enumerate(calls.plan)
    ])


def _reference_detail(guide: CriterionGuide, calls: _GuidedCalls, rule: str,
                      rows: list[dict]) -> dict:
    """``detail.reference`` of a guided unit: ``{applied, mode, combine, examples, calls, note,
    calibration}`` — each example with its expected answer (its verdict re-judged under this
    criterion's pass block), polarity, region and call; ``note`` the guide's (skipped examples
    that do not fit) and the failed calls'; ``calibration`` filled by ``evaluate_with`` once the
    answer that stood is known (A)."""
    call_of = {i: k for k, call in enumerate(calls.plan) for i in call}
    failed = sum(1 for row in rows if row["error"])
    return {
        "applied": True,
        "mode": guide.mode,
        "combine": rule,
        "examples": [
            {
                "reference_id": e["reference_id"],
                "criterion": e["criterion"],
                "expected": {"answer": e["expected"].get("answer"),
                             "score": e["expected"]["score"],
                             "verdict": e["expected"]["verdict"]},
                "polarity": e["polarity"],
                "region": e.get("region_source"),
                "call": call_of.get(i),
            }
            for i, e in enumerate(guide.examples)
        ],
        "calls": rows,
        "note": joined_note(guide.note, REFERENCE_CALLS_FAILED_NOTE.format(
            failed=failed, calls=len(rows)) if failed else None),
        "calibration": None,
    }


async def _guided_rating(
    name: str, opts: dict, spec: ModelSpec, ctx: DocumentContext, guide: CriterionGuide,
    page_b64: Optional[str], text: str, *, truncated: bool, rating_pass: dict,
    label: str = "score",
) -> tuple[Optional[dict], _GuidedCalls, list[dict]]:
    """A rating's reasoned guided calls on ``spec`` (the criterion's model — label
    ``score/<name>/ref<k>`` — or adaptive's escalation model, ``escalate/…``), combined by
    ``options.reference.combine`` (``analysis.references.combine``: any the best, all the
    lowest; a mean POOLS them into one answer judged as one is — ``llm.confidence.mean_stated``,
    the user's rule C: each call's headline confidence is support for its own verdict band, the
    band with the most support wins with its calls' mean score, and its measured distribution is
    the MIXTURE of the calls'), each answer judged under the criterion's ``rating_pass``.
    Returns ``(answer | None when every call failed, the calls, detail.reference.calls rows)``
    — a pooled answer carries its pooled headline for ``llm.confidence.assess``."""

    async def one(k: int, shown: list[ReferenceExample]) -> dict:
        return await calling.call_model(
            build_llm_prompt(page_b64, name, opts["hint"], text, document_kind=ctx.doc.kind,
                             text_truncated=truncated, references=shown, model=spec),
            label=f"{label}/{name}/ref{k}", validator=answer_validator(name, rating_pass),
            model=spec,
        )

    calls = await _guided_calls(guide, ctx, spec, one, candidate=1 if page_b64 and spec.vision else 0)
    rule = guide.options["combine"]
    answer, chosen = None, None
    if calls.survivors and rule == "mean":
        # Rule C: the calls pool into one answer judged as one (llm.confidence.mean_stated) —
        # its stated and calibrated numbers the winning band's support, its unit's distribution
        # the MIXTURE of the calls' measured ones (any / all keep the chosen call's answer whole,
        # its measurement with it).
        answer = llm_confidence.mean_stated([r for _, r in calls.survivors], spec.confidence,
                                            rating_pass)
    elif calls.survivors:
        answer, chosen = combine(calls.survivors, rule)
    rows = _rows(calls, rule, chosen, typed=False, opts=opts, verdict_probability=lambda r:
                 llm_confidence.assess(r, spec.confidence, rating_pass)[0]["verdict_probability"])
    logger.info(
        "llm_eval: '%s' guided by %d example(s) in %d call(s) on %s, combine=%s → %s",
        name, len(guide.examples), len(calls.plan), spec.id, rule,
        answer["score"] if answer is not None else "every call failed",
    )
    return answer, calls, rows


async def _guided_answer(
    name: str, spec: ModelSpec, ctx: DocumentContext, guide: CriterionGuide,
    page_b64: Optional[str], text: str, *, truncated: bool, answer: dict, judged: bool,
    label: str = "answer",
) -> tuple[Optional[dict], _GuidedCalls, list[dict], dict]:
    """A hits, label or value answer's reasoned guided calls on ``spec`` (label
    ``answer/<name>/ref<k>``, or adaptive's escalation, ``escalate_answer/…``), each stated
    answer made a unit (``_stated``) and the calls combined by the answer type's own formula
    (:func:`_combine_typed` — a mean POOLS them, the user's rule C: each call's stated
    confidence is support for its own side / label). Returns ``(combined | None when every call
    failed, the calls, the rows, the resolved options the rows' units were reported under)``."""

    async def one(k: int, shown: list[ReferenceExample]) -> dict:
        parsed = await calling.call_model(
            build_llm_prompt(page_b64, name, None, text, document_kind=ctx.doc.kind,
                             text_truncated=truncated, model=spec, answer=answer,
                             references=shown),
            label=f"{label}/{name}/ref{k}", validator=_answer_validator(name, answer, judged),
            model=spec,
        )
        detail, unit = _stated(parsed, answer, judged)
        return {**scoring_headline.headline_of(parsed), "detail": detail, "unit": unit}

    calls = await _guided_calls(guide, ctx, spec, one, candidate=1 if page_b64 and spec.vision else 0)
    rule = guide.options["combine"]
    combined, chosen = (_combine_typed(calls.survivors, rule, answer, judged)
                        if calls.survivors else (None, None))
    opts = {"answer": answer}
    rows = _rows(calls, rule, chosen, typed=True, opts=opts)
    logger.info(
        "llm_eval: '%s' %s answer guided by %d example(s) in %d call(s) on %s, combine=%s → %s",
        name, answer["type"], len(guide.examples), len(calls.plan), spec.id, rule,
        combined["verdict"] if combined is not None else "every call failed",
    )
    return combined, calls, rows, opts


async def _guided_readout(
    name: str, opts: dict, spec: ModelSpec, ctx: DocumentContext, guide: CriterionGuide,
    page_b64: Optional[str], text: str, *, truncated: bool, rating_pass: dict,
    answer: Optional[dict], judged: bool,
) -> tuple[Optional[dict], dict, Optional[BaseException]]:
    """A fast (or adaptive's) guided readouts — ONE readout per call group (``_readout`` /
    ``_answer_readout`` with the call's examples: a debiased label answer's two orders shown the
    same examples, a hits number path's continuations their prefix), label
    ``fast/<name>/ref<k>``, each calibrated exactly as an unguided readout (the leaf fitted on
    unguided readouts — A) and then combined by ``options.reference.combine``: a rating by its
    own rule (any the best, all the lowest — kept whole), a hits, label or value answer by its
    type's formula (:func:`_combine_typed`); a ``mean`` POOLS the readouts and judges the pool as
    ONE readout (the user's rule C: each score / count / label's probability averaged across the
    readouts, then the type's own single-readout rule — ``llm.confidence.mean_readouts``,
    ``llm.answers.guided_mean`` — verdict, score / count / label, confidence and reason all read
    off that average). Recorded in ``references.json``. Returns ``(combined rated |
    None when every readout failed, detail.reference, what failed — the first REFUSED readout
    when any was, else the first error: ``_GuidedCalls.failure``)`` — the caller decides (fast
    fails the unit, adaptive escalates on a refusal; every call a transport error errors the
    unit)."""
    typed = answer is not None

    async def one(k: int, shown: list[ReferenceExample]) -> dict:
        if typed:
            rated, _ = await _answer_readout(
                name, opts, spec, page_b64, text, document_kind=ctx.doc.kind,
                text_truncated=truncated, answer=answer, judged=judged, references=shown,
                label_suffix=f"/ref{k}",
            )
        else:
            rated, _ = await _readout(
                name, opts, spec, page_b64, text, document_kind=ctx.doc.kind,
                text_truncated=truncated, rating_pass=rating_pass, references=shown,
                label_suffix=f"/ref{k}",
            )
        return rated

    if spec.fast is None:
        raise _no_fast_block(spec)
    calls = await _guided_calls(guide, ctx, spec, one, candidate=1 if page_b64 and spec.vision else 0)
    rule = guide.options["combine"]
    rated, chosen = None, None
    if calls.survivors and typed:
        # A hits readout pool reads its count by the scheme's "C or more" cap, as one readout.
        cap = llm_answers.hits_scheme(answer, spec.fast).cap if answering.is_hits(answer) else None
        rated, chosen = _combine_typed(calls.survivors, rule, answer, judged, readouts=True,
                                       cap=cap)
    elif calls.survivors and rule == "mean":
        rated = llm_confidence.mean_readouts([r for _, r in calls.survivors], rating_pass)
    elif calls.survivors:
        rated, chosen = combine(calls.survivors, rule)
    rows = _rows(calls, rule, chosen, typed=typed, opts=opts,
                 verdict_probability=lambda r: r["block"]["verdict_probability"])
    _record(ctx, name, "scoring", calls, guide, rows, typed=typed)
    logger.info(
        "llm_eval: '%s' fast readout guided by %d example(s) in %d readout(s) on %s, "
        "combine=%s → %s", name, len(guide.examples), len(calls.plan), spec.id, rule,
        rated["verdict"] if rated is not None else "every readout failed",
    )
    return rated, _reference_detail(guide, calls, rule, rows), calls.failure()


async def _fast_answer(
    name: str,
    opts: dict,
    spec: ModelSpec,
    ctx: DocumentContext,
    page_b64: Optional[str],
    text: str,
    *,
    text_truncated: bool,
    answer: dict,
    judged: bool,
    guide: Optional[CriterionGuide] = None,
) -> tuple[dict, dict, Any, Optional[dict]]:
    """The fast readout of a hits, label or value answer for one unit: ``(answer,
    detail.answer, unit, detail.reference)`` — :func:`_answer_readout` (guided:
    :func:`_guided_readout`, its calls combined), whose refusal fails the unit as
    :func:`_fast`'s does. ``detail.reference`` None when unguided.

    Raises:
        EvaluationError: As :func:`_answer_readout`, or the readout was
            incomplete or capped (``config.FAST_UNIT_ERROR_FIX`` appended) — guided, every
            readout failed and the first REFUSED one is named (whatever the call order).
        inference.exceptions.LLMCallError: The request failed (guided: every one, none refused).
    """
    reference_detail = None
    try:
        if _guided(guide):
            rated, reference_detail, error = await _guided_readout(
                name, opts, spec, ctx, guide, page_b64, text, truncated=text_truncated,
                rating_pass=answering.rating_pass("llm", opts), answer=answer, judged=judged,
            )
            if rated is None:
                raise error
        else:
            rated, _ = await _answer_readout(
                name, opts, spec, page_b64, text, document_kind=ctx.doc.kind,
                text_truncated=text_truncated, answer=answer, judged=judged,
            )
    except ReadoutIncomplete as exc:
        raise EvaluationError(f"{exc.summary}{FAST_UNIT_ERROR_FIX}") from exc
    return scoring_headline.headline_of(rated), rated["detail"], rated["unit"], reference_detail


async def _fast(
    name: str,
    opts: dict,
    spec: ModelSpec,
    ctx: DocumentContext,
    page_b64: Optional[str],
    text: str,
    *,
    text_truncated: bool,
    rating_pass: dict,
    guide: Optional[CriterionGuide] = None,
) -> tuple[dict, dict, int, Any, Optional[dict]]:
    """The fast readout for one unit: ``(answer, detail.confidence, headline,
    unit, detail.reference)`` — :func:`_readout` (guided: :func:`_guided_readout`, its readouts
    combined), whose refusal fails the unit. ``detail.reference`` None when unguided.

    Raises:
        EvaluationError: The model has no ``fast:`` block any more (the
            registry changed after submit), or the readout was incomplete or
            capped — the message ends "— use mode 'reasoned' for this
            criterion" (``config.FAST_UNIT_ERROR_FIX``); guided, every readout failed and the
            first REFUSED one is named (whatever the call order).
        inference.exceptions.LLMCallError: The request failed (a server refusing
            ``top_logprobs`` is named); guided, every one, none refused.
    """
    reference_detail = None
    try:
        if _guided(guide):
            rated, reference_detail, error = await _guided_readout(
                name, opts, spec, ctx, guide, page_b64, text, truncated=text_truncated,
                rating_pass=rating_pass, answer=None, judged=True,
            )
            if rated is None:
                raise error
        else:
            rated, _ = await _readout(
                name, opts, spec, page_b64, text,
                document_kind=ctx.doc.kind, text_truncated=text_truncated, rating_pass=rating_pass,
            )
    except ReadoutIncomplete as exc:
        raise EvaluationError(f"{exc.summary}{FAST_UNIT_ERROR_FIX}") from exc
    return (
        scoring_headline.headline_of(rated), rated["block"], rated["confidence"], rated["unit"],
        reference_detail,
    )


@dataclass
class _Adaptive:
    """What :func:`_adaptive` reports for one unit."""

    answer: dict                # score, verdict, confidence, reason
    block: Optional[dict]       # detail.confidence (None for a hits or label answer)
    headline: int               # the top-level confidence
    mode: str                   # detail.mode: "fast" (the readout stood) | "reasoned"
    escalation: dict            # detail.escalation (ESCALATION_KEYS)
    escalations: dict           # detail.escalations: this unit's tally (ESCALATIONS_KEYS)
    sent: Optional[_Sent]       # the escalation call, when it answered; None = the readout's
    # A hits, label or value answer's detail.answer: the readout's, or the escalation's when
    # it escalated — the one the box gate reads. None for the rating.
    answer_detail: Optional[dict] = None
    # The unit of the answer that stood (units.unit.Unit): the readout's or the escalation's.
    unit: Optional[Any] = None
    # detail.reference of a guided unit: the readout's calls, and — when it escalated — the
    # escalation's (escalation_calls). None unguided.
    reference: Optional[dict] = None


class _EscalationFailed(Exception):
    """The escalation could not run at all (the entry unavailable at run
    time, a text-only escalation model on a page with no text). Its message
    is ``detail.escalation.error``."""


async def _adaptive(
    name: str,
    opts: dict,
    spec: ModelSpec,
    ctx: DocumentContext,
    page_b64: Optional[str],
    text: str,
    layer: Any,
    *,
    text_truncated: bool,
    judged: bool,
    answer: Optional[dict] = None,
    rating_pass: dict,
    guide: Optional[CriterionGuide] = None,
) -> _Adaptive:
    """``options.mode: "adaptive"`` for one unit: the readout on the
    criterion's model (``spec``), then — only when it is unsure — today's
    REASONED scoring call on the escalation model. ``answer`` is a hits or label
    answer (resolved), or None for the 1-10 rating (judged under ``rating_pass``, the
    criterion's block — a non-default one sends its own ``escalate_below``).

    **Guided** (``guide`` applies — ZT-603 phase 7b, C): the readout is
    :func:`_guided_readout` (one readout per call group, each calibrated as an unguided one,
    combined — a ``mean`` the readouts POOLED and judged as one readout, rule C) and its
    COMBINED confidence is the signal;
    when every readout failed and ANY was refused, that refusal is the refused readout (it
    escalates, whatever the call order); every one a transport error errors the unit (as
    unguided); the escalation's reasoned call is guided by the same examples,
    planned for the ESCALATION model's ``max_images_per_prompt`` (:func:`_escalate`).
    ``detail.reference`` holds the readout's calls and, when it escalated, the escalation's
    (``escalation_calls``).

    **When it escalates.** The readout raised ``ReadoutIncomplete`` (``why``
    its summary, "readout incomplete: …") or ``ReadoutCapped`` ("probability
    cap reached: …"), or its SIGNAL — the readout's headline confidence,
    after the entry's ``fast.calibration.<answer type>`` when fitted — is
    under the THRESHOLD: ``options.escalate_below``, else the criterion's
    model's ``fast.escalate_below.<answer type>[.<label kind>]`` (``why``
    "confidence 62 < 80", ``config.ESCALATION_WHY_CONFIDENCE``). At or
    over the threshold the readout is the answer (``detail.mode``
    ``fast``). A hits or label answer reads :func:`_answer_readout` (its
    signal: the verdict side's probability; a label without a verdict, its
    label's own).

    **The escalation** (:func:`_escalate`): ``build_llm_prompt`` reasoned —
    the same hint, the same text layer and OCR rule, truncated to the
    ESCALATION model's ``text_char_budget``, the page image only when it has
    ``vision``, its reasoning and budgets; label
    ``escalate/<name>`` (call kind ``escalate``), measured per ITS
    ``confidence.method`` — a hits or label answer's own prompt and validator,
    label ``escalate_answer/<name>`` (kind ``escalate_answer``, never
    measured; its ``detail.answer`` the stated one). Its answer is the
    unit's (``detail.mode`` ``reasoned``, ``detail.model`` the escalation
    id, its own ``detail.confidence`` / ``detail.answer``), with
    ``escalation.fast`` the readout it replaced (``label`` a label answer's,
    ``count`` a hits answer's, else null). Counted in ``classifier_escalations_total{model, why,
    outcome}``, and in the unit's ``detail.escalations``
    (``_unit_escalations``: the same ``why``; escalated or failed).

    **A failed escalation** (an HTTP error, a timeout, an unparseable
    answer, the entry unavailable at run time, a text-only escalation model
    with no text): a complete readout's answer stands (``escalated: false``,
    ``error`` the reason). Only when the readout was incomplete / capped AND
    the escalation failed does the unit error
    (``config.ADAPTIVE_BOTH_FAILED``, naming both). The error is the call's
    own message.

    Raises:
        EvaluationError: The model has no ``fast:`` block any more, a hits or
            label answer's scheme no longer fits it, or the readout and the
            escalation both failed.
        inference.exceptions.LLMCallError: The readout's own request failed (a
            transport error is not "unsure": the unit errors as in fast).
    """
    if spec.fast is None:
        raise _no_fast_block(spec)
    typed = answer is not None
    threshold = opts.get("escalate_below")
    if threshold is None:
        # A debiased label answer reads its kind's leaf too (no leaf of its own) — a threshold
        # chosen on CALIBRATED given-order readouts, applied to the raw mean (API.md § Debias).
        threshold = (spec.fast.escalate_below_for(answer["type"], answering.kind_of(answer))
                     if typed else spec.fast.escalate_below_for("rating"))
    escalation = models_registry.get_registry().escalation
    refused: Optional[ReadoutIncomplete] = None
    rated: Optional[dict] = None
    readout = None
    reference_detail: Optional[dict] = None
    try:
        if _guided(guide):
            rated, reference_detail, error = await _guided_readout(
                name, opts, spec, ctx, guide, page_b64, text, truncated=text_truncated,
                rating_pass=rating_pass, answer=answer, judged=judged,
            )
            if rated is None:
                raise error
            if not typed:
                rated = {**rated, "signal": rated["confidence"], "label": None}
        elif typed:
            rated, readout = await _answer_readout(
                name, opts, spec, page_b64, text, document_kind=ctx.doc.kind,
                text_truncated=text_truncated, answer=answer, judged=judged,
            )
        else:
            rated, readout = await _readout(
                name, opts, spec, page_b64, text,
                document_kind=ctx.doc.kind, text_truncated=text_truncated, rating_pass=rating_pass,
            )
            # The rating's signal is its headline confidence; it has no label or count.
            rated = {**rated, "signal": rated["confidence"], "label": None}
    except ReadoutIncomplete as exc:
        refused = exc
        readout = exc.readout
    detail = {
        "escalated": False,
        "model": escalation.id,
        "threshold": int(threshold),
        "signal": rated["signal"] if rated is not None else None,
        "why": None,
        "error": None,
        "fast": None,
    }
    if rated is not None and rated["signal"] >= threshold:
        logger.info(
            "llm_eval: '%s' adaptive: the readout stands (confidence %d >= %d)",
            name, rated["signal"], threshold,
        )
        return _Adaptive(scoring_headline.headline_of(rated), rated.get("block"), rated["confidence"],
                         "fast", detail,
                         _unit_escalations(), None, rated["detail"] if typed else None,
                         rated["unit"], reference_detail)

    if refused is not None:
        detail["why"] = refused.summary
        metric_why = "cap" if refused.reason == "cap" else "incomplete"
    else:
        detail["why"] = ESCALATION_WHY_CONFIDENCE.format(signal=rated["signal"], threshold=threshold)
        metric_why = "confidence"
    trace: dict[str, Any] = {}
    try:
        escalated, sent = await _escalate(
            name, opts, escalation, ctx, page_b64, layer, answer=answer, judged=judged,
            rating_pass=rating_pass, guide=guide, trace=trace,
        )
    except (LLMCallError, _EscalationFailed) as exc:
        escalations_total.labels(model=escalation.id, why=metric_why, outcome="failed").inc()
        logger.warning(
            "llm_eval: '%s' adaptive: the escalation to %s failed (%s): %s",
            name, escalation.id, detail["why"], exc,
        )
        error = str(exc) or type(exc).__name__
        if refused is not None:
            raise EvaluationError(ADAPTIVE_BOTH_FAILED.format(
                readout=refused.summary, model=escalation.id, error=error,
            )) from exc
        detail["error"] = error
        return _Adaptive(scoring_headline.headline_of(rated), rated.get("block"), rated["confidence"],
                         "fast", detail, _unit_escalations(why=metric_why), None,
                         rated["detail"] if typed else None, rated["unit"],
                         _with_escalation_calls(reference_detail, trace))

    escalations_total.labels(model=escalation.id, why=metric_why, outcome="ok").inc()
    detail["escalated"] = True
    if _guided(guide) and rated is not None:
        # The combined readout's own data: a typed answer's detail.answer.coverage, a rating's
        # block coverage (the chosen readout's, or the pooled readouts' mean).
        coverage = (rated["detail"].get("coverage") if typed
                    else rated["block"]["coverage"])
    else:
        # A hits or label answer's detail.answer.coverage (its readout's, rounded — a debiased
        # answer's the lower of its two); the rating's readout, or a refused one's, rounded; a
        # value's written answer has none.
        coverage = (
            rated["detail"].get("coverage") if typed and rated is not None
            else None if typed and answering.is_value(answer)
            else rounding.rounded(readout.coverage) if readout is not None
            else None
        )
    detail["fast"] = {
        "model": spec.id,
        "score": rated["score"] if rated is not None else None,
        "verdict": rated["verdict"] if rated is not None else None,
        "confidence": rated["confidence"] if rated is not None else None,
        "label": rated.get("label") if rated is not None else None,
        "count": rated.get("count") if rated is not None else None,
        "coverage": coverage,
    }
    if typed and answering.is_value(answer):
        # The value the readout read (null when not found, or when it could not be read).
        detail["fast"]["value"] = rated.get("value") if rated is not None else None
    if typed:
        # A stated hits or label answer: never measured; its headline is its own.
        block, headline = None, escalated["confidence"]
        answer_detail, unit = escalated["detail"], escalated["unit"]
        logger.info(
            "llm_eval: '%s' adaptive: escalated to %s (%s) → %r (%s)",
            name, escalation.id, detail["why"],
            answer_detail.get("label", answer_detail.get("count", answer_detail.get("found"))),
            escalated["verdict"],
        )
    else:
        # The escalation model's own measurement and headline (models.yaml
        # `confidence`), as for any reasoned answer on it.
        block, headline = llm_confidence.assess(escalated, escalation.confidence, rating_pass)
        unit = llm_confidence.rating_unit(escalated, escalation.confidence)
        answer_detail = None
        logger.info(
            "llm_eval: '%s' adaptive: escalated to %s (%s) → %s (%s)",
            name, escalation.id, detail["why"], escalated["score"], escalated["verdict"],
        )
    tally = _unit_escalations(
        why=metric_why, answered_by=escalation.id, readout_failed=refused is not None,
    )
    return _Adaptive(scoring_headline.headline_of(escalated), block, headline, "reasoned", detail,
                     tally, sent, answer_detail, unit,
                     _with_escalation_calls(_escalated_readouts(reference_detail, guide), trace))


def _escalated_readouts(reference_detail: Optional[dict],
                        guide: Optional[CriterionGuide]) -> Optional[dict]:
    """A guided adaptive unit that ESCALATED: when some (or every one) of its guided readouts
    failed, the note says so in ``config.REFERENCE_READOUTS_FAILED_ESCALATED_NOTE`` — the answer
    is the escalation's, so no readout "combines the rest"; unchanged otherwise."""
    if reference_detail is None or guide is None:
        return reference_detail
    rows = reference_detail["calls"]
    failed = sum(1 for row in rows if row["error"])
    if not failed:
        return reference_detail
    return {**reference_detail, "note": joined_note(
        guide.note, REFERENCE_READOUTS_FAILED_ESCALATED_NOTE.format(failed=failed,
                                                                    calls=len(rows)))}


def _with_escalation_calls(reference_detail: Optional[dict], trace: dict) -> Optional[dict]:
    """``detail.reference`` plus ``escalation_calls`` — the guided escalation's rows, each with
    the examples it carried (``examples``: indexes into ``detail.reference.examples``; its plan
    fits the escalation model) — and its failed calls in the note, when the escalation ran
    guided; unchanged otherwise."""
    rows = trace.get("calls")
    if reference_detail is None or rows is None:
        return reference_detail
    failed = sum(1 for row in rows if row["error"])
    return {
        **reference_detail,
        "note": joined_note(reference_detail["note"], REFERENCE_ESCALATION_CALLS_FAILED_NOTE.format(
            failed=failed, calls=len(rows)) if failed else None),
        "escalation_calls": rows,
    }


async def _escalate(
    name: str,
    opts: dict,
    escalation: ModelSpec,
    ctx: DocumentContext,
    page_b64: Optional[str],
    layer: Any,
    *,
    answer: Optional[dict] = None,
    judged: bool = True,
    rating_pass: dict,
    guide: Optional[CriterionGuide] = None,
    trace: Optional[dict] = None,
) -> tuple[dict, _Sent]:
    """The escalation call: today's REASONED scoring call for the criterion,
    on the ESCALATION model — ``build_llm_prompt`` with the same hint and
    text layer, the text truncated to ITS ``text_char_budget``, the page
    image only when it has ``vision`` (``build_llm_prompt`` drops it for a
    text-only entry), its reasoning, budgets and ``confidence`` request.
    ``(answer, what was sent)``.

    A hits, label or value ``answer`` (resolved) asks its reasoned prompt instead,
    label ``escalate_answer/<name>`` (call kind ``escalate_answer`` — never
    measured, so ``inference.calling`` neither asks for logprobs / samples nor looks
    for a ``score``), parsed by ``llm.validate.hits_validator`` /
    ``label_validator`` / ``value_validator`` (``judged`` whether a label has a
    verdict); its result carries ``detail`` (the stated ``detail.answer``) and ``unit``. A
    rating is parsed under the criterion's ``rating_pass``.

    **Guided** (``guide`` applies — ZT-603 phase 7b, C): the same examples, the calls planned
    for the ESCALATION model's ``max_images_per_prompt`` (labels ``escalate/<name>/ref<k>`` /
    ``escalate_answer/<name>/ref<k>``), combined by ``options.reference.combine`` as the
    criterion's own reasoned calls are; each call's row (with the examples it carried) goes into
    ``trace["calls"]`` — when every call failed too, before the first error is raised — and
    ``references.json`` (kind ``escalation``).

    Raises:
        _EscalationFailed: The entry is unavailable now (its key unset since
            submit), it is text-only and the page has no text, or — guided — it takes
            fewer than two images now (``config.REFERENCE_NO_ROOM_AT_RUN``: the
            registry changed since submit).
        inference.exceptions.LLMCallError: The call failed (HTTP, timeout, no parseable
            answer after the retries) — guided, every one of them.
    """
    if not escalation.available:
        raise _EscalationFailed(ESCALATION_UNAVAILABLE_AT_RUN.format(
            model=escalation.id, reason=escalation.unavailable_reason,
        ))
    text, truncated = _budgeted(layer.text, escalation.text_char_budget)
    if not escalation.vision and not text.strip():
        raise _EscalationFailed(ESCALATION_NO_TEXT.format(
            model=escalation.id, source=layer.source,
        ))
    image_sent = bool(page_b64) and escalation.vision
    sent = _Sent(escalation, image_sent, _text_sent(text, truncated, escalation, layer))
    if _guided(guide):
        if escalation.max_images_per_prompt < 2:
            # No example fits beside the candidate (a text-only or one-image entry since
            # submit): the escalation cannot run guided, so a complete readout stands.
            raise _EscalationFailed(REFERENCE_NO_ROOM_AT_RUN.format(
                model=escalation.id, images=escalation.max_images_per_prompt))
        if answer is not None:
            result, calls, rows, _ = await _guided_answer(
                name, escalation, ctx, guide, page_b64, text, truncated=truncated,
                answer=answer, judged=judged, label="escalate_answer",
            )
        else:
            result, calls, rows = await _guided_rating(
                name, opts, escalation, ctx, guide, page_b64, text, truncated=truncated,
                rating_pass=rating_pass, label="escalate",
            )
        for row, call in zip(rows, calls.plan):
            row["examples"] = list(call)
        _record(ctx, name, "escalation", calls, guide, rows, typed=answer is not None)
        if trace is not None:
            trace["calls"] = rows
        if result is None:
            raise calls.first_error()
        return result, sent
    if answer is not None:
        prompt = build_llm_prompt(
            page_b64, name, None, text,
            document_kind=ctx.doc.kind, text_truncated=truncated, model=escalation, answer=answer,
        )
        result = await calling.call_model(
            prompt, label=f"escalate_answer/{name}",
            validator=_answer_validator(name, answer, judged), model=escalation,
        )
        result_detail, result_unit = _stated(result, answer, judged)
        result = {**result, "detail": result_detail, "unit": result_unit}
    else:
        prompt = build_llm_prompt(
            page_b64, name, opts["hint"], text,
            document_kind=ctx.doc.kind, text_truncated=truncated, model=escalation,
        )
        result = await calling.call_model(
            prompt, label=f"escalate/{name}", validator=answer_validator(name, rating_pass),
            model=escalation,
        )
    return result, sent


def _box_reference_entry(
    name: str,
    ctx: DocumentContext,
    guide: CriterionGuide,
    box_guide: Optional[BoxGuide],
    loc: llm_boxes.Localization,
    knobs_on: bool,
) -> dict:
    """One unit's ``localization.references`` entry — what the box loop was
    shown — after recording each call that carried examples in
    ``references.json`` and ``classifier_reference_calls_total``.

    Tagged with its ``item`` here, so the aggregate merge is plain
    concatenation. ``applied`` is whether any step carried examples; when
    none did, the ``note`` says why, in order: the guide's own note when the
    guide did not apply; every step off — ``knobs_on`` is the criterion's
    resolved ``reference.boxes`` — or ``box_examples``'. Every step off reads
    as it always did while the service defaults are off too; with a default
    on, the criterion's own ``reference.boxes`` is what turned them off, and
    the note says so. The same in both box modes (a fast loop is guided
    wherever a reasoned one is — ZT-603 phase 7b, D)."""
    examples = box_guide.records if box_guide else []
    for call in loc.guided_calls:
        reference_calls_total.labels(
            kind=call["kind"], outcome="ok" if call["ok"] else "failed",
        ).inc()
    if loc.guided_calls:
        ctx.references.record_calls(name, ctx.item, [
            {
                "kind": call["kind"],
                "attempt": call["attempt"],
                "images": call["images"],
                "example_images": "composite" if call["kind"] == "box_ask" else "crop",
                "examples": examples,
                "ok": call["ok"],
            }
            for call in loc.guided_calls
        ])
    applied = any(loc.guided.values())
    if not guide.applied:
        note = guide.note
    elif not knobs_on:
        # The service defaults of the steps.
        defaults = ReferenceBoxes().resolve()
        note = (
            REFERENCE_BOX_STEPS_OFF_NOTE
            if defaults["ask"] or defaults["refine"] or defaults["verify"]
            else REFERENCE_BOX_KNOBS_OFF_NOTE
        )
    else:
        note = box_guide.note if box_guide else None
    return {
        "item": ctx.item,
        "applied": applied,
        "examples": examples,
        "ask": loc.guided["ask"],
        "refine": loc.guided["refine"],
        "verify": loc.guided["verify"],
        "note": note,
    }
