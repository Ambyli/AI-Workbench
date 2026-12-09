"""Two-level aggregation: a criterion's per-item results → one answer.

Every criterion runs once per ITEM (one page of one document), so it has as
many results as the request has pages. ``options.aggregate`` says how they
collapse, in two steps:

    pages      each document's items → that document's answer
    documents  the documents' answers → the criterion's answer

A ``text`` criterion with ``options.scope: "document"`` already has one unit
per document, so only the documents step applies (``aggregate_used`` says
so).

**Each level applies its rule to its members' units, and judges once**
(ZT-603 phase 3b). Every member hands up the exact unit it was
judged from (``Outcome.unit`` — ``units``). A level applies its answer type's
rule (``units.combining.combine`` — each type's formula, nothing added) and judges the result once,
with the type's rule against the criterion's pass block — never a mean of verdicts, never a rounded
score. Its ``detail.unit`` is the rule's result (a point; a label level also the distribution its
rule read); every member's unit goes up unchanged in ``detail.aggregate.units``, nested level by
level (``units.detail.handed_up``), so the result carries what a corrected formula would need. The
rules, per answer type (``vocabulary.ruleset.ANSWER_RULES``; another is refused at submit):

    any          the highest member (the first on a tie): PASS if any member
                 passes — its outcome kept whole. rating: the max score; hits:
                 the max count (a "9 or more" over an exact 9; text: then the
                 higher best ratio); label, judged: the first member that
                 PASSES, unjudged (a levels without ``pass.labels``): the
                 highest level; value: the first member that found it
    worst / all  the lowest member, the same way — every member must pass
                 (``all`` is an alias of ``worst``)
    mean         rating: the mean score, unrounded and judged against the
                 criterion's rating pass block; hits: the mean count (may be
                 fractional), judged against ``answer.pass.min``; label: the
                 members' answers mixed, judged by the mixture's P(pass)
    sum          hits only (text, and an llm hits answer): the counts added,
                 judged against ``answer.pass.min``

The branch is by answer type (``CriterionInput.answer_type``):

    _rating_level   llm rating, text rating, cv, detector — any / worst keep
                    the chosen member whole; mean builds the stable keys,
                    ``value`` the mean of the members' values, its confidence
                    the members' mean
    _hits_level     text hits — any / worst keep the chosen
                    member whole (``units.combining.pick_hits``: the count, then the best
                    ratio); mean / sum build ONE full match record (counts
                    combined, the best ratio the max, snippets tagged ``from``),
                    judged by the text rubric (``units.judging.judge_hits_text`` — a
                    near miss of 4-6 is MARGINAL), its confidence the members'
                    lowest, worded by ``units.rubric.hits_reason``
    _answer_level   an llm hits, label or value answer (``detail.answer``) — any /
                    worst keep the chosen member whole, its own confidence (a
                    value: the first member that found it / that did not — its
                    only rules);
                    mean / sum (mean for a label) are judged from the level's
                    point, the stable keys with ``value`` the score (a label
                    without a verdict: the first member's whole detail, score
                    and verdict null); a hits mean / sum's confidence is the
                    members' lowest (text hits' rule), a label mean's the
                    mixture's (phase 3)

"Judged" here is whether the criterion's answer has a verdict
(``CriterionInput.has_verdict`` — a choice / levels without ``pass.labels`` has
none), never its ``score``: a ``score: false`` criterion aggregates exactly as
a ``score: true`` one (``score`` only leaves the overall, ``analysis.weighting``).

Defaults (``api.criterion_options.default_aggregate``): llm presence and
detector ``any`` / ``all``; llm quality / auto and cv ``worst`` / ``worst``;
text hits and llm hits ``sum`` / ``sum``; text rating and llm value ``any`` / ``any``; a
judged label ``worst`` / ``worst``, a choice / levels without ``pass.labels``
``mean`` / ``mean``.

The rules around the rules:

  * **One member passes straight through.** A level with one member returns
    that member's outcome unchanged — which is why a single single-page
    document reproduces the pre-aggregation result exactly.
  * **Skipped and errored members are excluded.** They have no unit to
    count. Any errored member makes the answer INCOMPLETE (``complete:
    False``), which the weighting turns into an incomplete assessment. No ok
    member at all: an error if any member errored, else skipped — so a
    criterion skipped on every item is itself skipped.
  * **Geometry is always the union.** Every member's regions are kept (each
    already carries its own ``page = item``), whatever the rule picked.
  * **Rebuilt keys are rebuilt, whatever the rule.** A ``detail`` key
    declared with ``rebuild=`` (``results.specification.FieldSpec`` — every type's
    ``unit``, an adaptive llm criterion's ``escalations`` tally and an llm
    hits / label ``answer``) is rebuilt from every counted member by
    ``result_specs.aggregated_detail`` at both levels — from the level's
    ``RebuildContext`` (its result unit, the pass block, the member kept),
    which every path passes — never copied from the chosen or first member.
  * **The LLM loop's record merges.** One member: its ``localization`` as-is.
    Several: every attempt, tagged with its ``item``, the total ``calls``,
    and ``accepted`` listing ``{"item", "attempt"}`` per accepted box
    (``accepted_attempt`` is null — an attempt number means nothing across
    items). A member's record is either ONE unit's (no ``accepted`` key: it
    is tagged here with the member's item) or already merged (a document of
    several pages: its attempts carry their items and its ``accepted`` is
    taken as-is) -- at the documents level a single-page document's member
    carries that page's item, so a job of several single-page documents
    merges exactly like the pages of one. ``references`` (what the loop was
    shown, one entry per unit, already tagged with its ``item``) is the
    members' lists concatenated, at both levels; absent when no member has
    one.

The reasons are ``config.py``'s (``AGGREGATE_PICK_REASON``, ``_NONE_``,
``_MEAN_REASON``, ``HITS_COMBINED_REASON``, ``HITS_AGGREGATE_REASON``,
``LABEL_AGGREGATE_MEAN_REASON``).

    aggregate_level()     — one level, over labelled members.
    pages_outcome()       — one document's pages, for per-item gating of a
                            document-scope dependant (``analysis.scheduler``).
    aggregate_criterion() — both levels; the per-document answers, the final
                            answer, and ``aggregate_used`` (``analysis.pipeline``).

Process flow position: called by ``analysis.pipeline`` after the scheduler,
and by the scheduler itself for a mixed-scope dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Optional

from analysis.result_specs import aggregated_detail, member_value
from analysis import text_eval  # noqa: F401 -- keeps its registrations' order
from api.schemas import CriterionInput
from config import (
    AGGREGATE_ERRORED_TAIL,
    AGGREGATE_MEAN_REASON,
    AGGREGATE_NONE_REASON,
    AGGREGATE_PICK_REASON,
    HITS_AGGREGATE_REASON,
    HITS_COMBINED_REASON,
    LABEL_AGGREGATE_MEAN_REASON,
    TEXT_AGGREGATE_MAX_SNIPPETS,
)
from results.evaluation import Outcome
from results.specification import RebuildContext, with_metric
from scoring import banding
from scoring.settings import SCORE_HI, SCORE_LO
from units import combining as units_combining
from units import detail as units_detail
from units import judging as units_judging
from units import rounding, rubric
from units.settings import DETAIL_FLOAT_DECIMALS
from units.unit import Unit
from units.wording import HITS_CENSORED_MARK


@dataclass
class Member:
    """One input to a level: a label for the reason, the item it is (every
    member of the pages level; at the documents level, a document of one
    page -- else None), and its outcome."""

    label: str
    item: Optional[int]
    outcome: Outcome


def _merged_localization(members: list[Member]) -> Optional[dict]:
    located = [m for m in members if m.outcome.localization is not None]
    if not located:
        return None
    attempts: list[dict] = []
    accepted: list[dict] = []
    references: Optional[list[dict]] = None
    calls = 0
    for m in located:
        loc = m.outcome.localization
        calls += int(loc.get("calls") or 0)
        if "accepted" in loc:
            # Already merged (a document of several pages): its attempts
            # carry their items and its accepted list is complete.
            attempts.extend(loc.get("attempts", []))
            accepted.extend(loc["accepted"])
        else:
            # One unit's record: tag it with the member's item.
            for attempt in loc.get("attempts", []):
                attempts.append(attempt if m.item is None else {"item": m.item, **attempt})
            if loc.get("accepted_attempt") is not None and m.item is not None:
                accepted.append({"item": m.item, "attempt": loc["accepted_attempt"]})
        if "references" in loc:
            # Each entry was tagged with its item when it was made, so both
            # levels just concatenate.
            references = (references or []) + list(loc["references"])
    merged = {"attempts": attempts, "accepted_attempt": None, "accepted": accepted, "calls": calls}
    if references is not None:
        merged["references"] = references
    return merged


def _union(members: list[Member]) -> list:
    return [r for m in members for r in m.outcome.regions]


@dataclass
class _Level:
    """One level's shared state: the criterion, the rule as sent and normalised, the counted
    members, the reason's noun and tail, the merged geometry, and the context every rebuilt
    key is rebuilt with (the level's result unit inside)."""

    c: CriterionInput
    rule: str
    which: str
    ok: list[Member]
    noun: str
    tail: str
    level: str
    method: Optional[str]
    regions: list
    localization: Optional[dict]
    complete: bool
    context: RebuildContext
    how: dict                 # units.detail.reporting: block, labels, options, pass_indexes

    @property
    def members(self) -> list[tuple[str, Any]]:
        return [(m.label, m.outcome.detail) for m in self.ok]

    def detail(self, **kwargs: Any) -> Optional[dict]:
        return aggregated_detail(method=self.method, rule=self.rule, level=self.level,
                                 members=self.members, context=self.context, **kwargs)

    def pick_reason(self, chosen: Member) -> str:
        return AGGREGATE_PICK_REASON.format(rule=self.rule, n=len(self.ok), noun=self.noun,
                                            label=chosen.label, tail=self.tail,
                                            reason=chosen.outcome.reason or "")


def aggregate_level(
    c: CriterionInput, rule: str, members: list[Member], noun: str
) -> Outcome:
    """Collapse one level's members under ``rule``. ``noun`` is "item" or
    "document", for the reason sentence."""
    if len(members) == 1:
        return members[0].outcome

    ok = [m for m in members if m.outcome.status == "ok"]
    errored = [m for m in members if m.outcome.status == "error"]
    complete = not errored and all(m.outcome.complete for m in members)
    regions = _union(members)
    localization = _merged_localization(members)
    first = members[0].outcome

    if not ok:
        if errored:
            e = errored[0]
            return Outcome(
                status="error",
                method=e.outcome.method,
                reason=AGGREGATE_NONE_REASON.format(noun=noun, label=e.label, reason=e.outcome.reason),
                error=e.outcome.error,
                regions=regions,
                localization=localization,
                complete=False,
            )
        return Outcome(status="skipped", method=first.method, reason=first.reason)

    tail = AGGREGATE_ERRORED_TAIL.format(n=len(errored), noun=noun) if errored else ""
    level = "pages" if noun == "item" else "documents"
    which = units_combining._rule(rule)
    resolved = c.resolved_options()
    how = units_detail.reporting(c.type, resolved)
    # Whether the answer has a verdict (a choice / levels without pass.labels has none) —
    # never the criterion's `score`, which only leaves the overall. Every ok member carries its
    # unit (the scheduler's guard).
    judged = how["block"] is not None
    member_units = [m.outcome.unit for m in ok]
    result = units_combining.combine(
        member_units, which, judged=judged, pass_indexes=how["pass_indexes"],
    )
    chosen: Optional[int] = None
    if which in ("any", "worst"):
        chosen = units_combining.pick(member_units, which, judged=judged)
    lv = _Level(
        c=c, rule=rule, which=which, ok=ok, noun=noun, tail=tail, level=level,
        method=ok[0].outcome.method, regions=regions, localization=localization,
        complete=complete, how=how,
        context=RebuildContext(which, level, resolved, judged, unit=result,
                               pass_block=how["block"], chosen=chosen, criterion_type=c.type),
    )
    if c.reports_answer():
        return _answer_level(lv, result, chosen)
    if c.answer_type() == "hits":
        return _hits_level(lv, result, chosen)
    return _rating_level(lv, result, chosen)


def _kept(lv: _Level, chosen: int, result: Unit) -> Outcome:
    """An any / worst level: the chosen member's outcome whole — its score, verdict and
    confidence, its detail whole too but for the rebuilt keys (``unit`` the level's) and the
    aggregate block — with the level's geometry and result unit (the kept member's, tagged with
    the rule)."""
    member = lv.ok[chosen]
    rep = member.outcome
    return replace(
        rep,
        reason=lv.pick_reason(member),
        detail=lv.detail(chosen=(member.label, rep.detail)),
        regions=lv.regions,
        localization=lv.localization,
        text_layer=None,
        complete=lv.complete,
        unit=result,
    )


def _rating_level(lv: _Level, result: Unit, chosen: Optional[int]) -> Outcome:
    """A rating (llm rating, text rating, cv, detector) — always judged: any / worst keep the member
    with the max / min exact point (the first on a tie); mean is judged once from the exact,
    unrounded mean against the criterion's rating pass block — ``score`` stored on its
    verdict's side of each line (``units.rounding.as_number``), ``confidence`` the members' mean,
    ``value`` the mean of the members' values."""
    if lv.which in ("any", "worst"):
        return _kept(lv, chosen, result)
    if lv.which != "mean":
        raise ValueError(f"a rating aggregates by any, worst / all or mean, not {lv.rule!r}")
    block = lv.how["block"]
    lines = banding.rating_lines(block)
    confidences = [m.outcome.confidence for m in lv.ok if m.outcome.confidence is not None]
    # `value` is the mean of the members' headline numbers — their
    # measurement (cv), best box (detector) or score (llm, text rating).
    values = [float(v) for v in (member_value(d) for _, d in lv.members)
              if isinstance(v, (int, float))]
    return Outcome(
        status="ok",
        method=lv.method,
        score=rounding.as_number(result.point, lines),
        verdict=units_judging.judge_rating(result.point, block),
        confidence=round(sum(confidences) / len(confidences)) if confidences else None,
        reason=AGGREGATE_MEAN_REASON.format(n=len(lv.ok), noun=lv.noun,
                                            mean=rounding.score_text(result.point, lines),
                                            tail=lv.tail),
        detail=lv.detail(value=(round(sum(values) / len(values), DETAIL_FLOAT_DECIMALS)
                                if values else None)),
        regions=lv.regions,
        localization=lv.localization,
        complete=lv.complete,
        unit=result,
    )


def _hits_level(lv: _Level, result: Unit, chosen: Optional[int]) -> Outcome:
    """A text hits criterion — always judged. any / worst: the member
    ``units.combining.pick_hits`` keeps (the first max / min by count, then best ratio — the
    monotone rubric makes its score the max / min score), whole. mean / sum: ONE full match
    record — ``count`` the level's count (the members' added, or their mean; stored on its side
    of ``pass.min``), ``best_ratio`` the max, ``searched_chars`` the sum, the first
    ``TEXT_AGGREGATE_MAX_SNIPPETS`` snippets tagged ``from``, ``text_source`` single / ``mixed``
    / ``none`` — judged by ``units.judging.judge_hits_text`` (a near miss of 4-6 is MARGINAL),
    its confidence the members' lowest."""
    if lv.which in ("any", "worst"):
        return _kept(lv, chosen, result)
    opts = lv.how["options"]
    block = lv.how["block"]
    need = rubric.hits_need(opts)
    lines = [block["min"]]
    count = rounding.as_number(result.point, lines)
    best = float(result.best_ratio) if result.best_ratio is not None else 0.0
    details = [m.outcome.detail or {} for m in lv.ok]
    searched = sum(int(d.get("searched_chars") or 0) for d in details)
    snippets: list[dict] = []
    for m in lv.ok:
        for snippet in (m.outcome.detail or {}).get("snippets", []):
            if len(snippets) < TEXT_AGGREGATE_MAX_SNIPPETS:
                snippets.append({"from": m.label, **snippet})
    sources = sorted({d.get("text_source") for d in details} - {None})
    # The full match record, counts combined; the per-member counts are the
    # aggregate block's `values` (result_specs.aggregated_detail).
    record: dict[str, Any] = {
        "found": result.point >= need,
        "count": count,
        "best_ratio": round(best, DETAIL_FLOAT_DECIMALS),
        "mode": opts["match"],
        "pattern": opts["pattern"],
        "snippets": snippets,
        "searched_chars": searched,
        "case_sensitive": opts["case_sensitive"],
        "pass_min": rubric.pass_min(opts),
        "fuzzy_threshold": opts["fuzzy_threshold"] if opts["match"] == "fuzzy" else None,
        "text_source": sources[0] if len(sources) == 1 else ("mixed" if sources else "none"),
    }
    reason = HITS_COMBINED_REASON.format(
        rule=lv.rule, n=len(lv.ok), noun=lv.noun, tail=lv.tail,
        reason=rubric.hits_reason(result.point, best, opts, searched),
    )
    # The text hits rubric on the level's count and best ratio — the evaluator's own.
    score, verdict = units_judging.judge_hits_text(result.point, result.best_ratio, opts)
    confidences = [m.outcome.confidence for m in lv.ok if m.outcome.confidence is not None]
    confidence = min(confidences) if confidences else None
    return Outcome(
        status="ok",
        method="text",
        score=score,
        verdict=verdict,
        confidence=confidence,
        reason=reason,
        detail=lv.detail(base=with_metric(record, "text", count)),
        regions=lv.regions,
        localization=lv.localization,
        complete=lv.complete,
        unit=result,
    )


def _answer_level(lv: _Level, result: Unit, chosen: Optional[int]) -> Outcome:
    """An llm hits, label or value answer (``detail.answer``) — its own branch. any / worst: the
    member the rule keeps (``units.combining.pick``: a hits count's max / min; a judged
    label's first passing / failing member — by the members' VERDICTS; a levels without a
    verdict, its highest / lowest level; a value's first member that found it / that did not),
    whole — its own confidence too (a value takes no other rule). mean / sum (mean for a
    label): judged once from the level's point — ``score`` 10 / 1, the stable keys with
    ``value`` that score; a label without a verdict (a choice / levels without
    ``pass.labels``), the FIRST member's whole detail (``from`` names it), score and verdict
    null. ``detail.answer`` is rebuilt (``llm_eval.combine_answers``). The confidence is the
    formula's: a hits mean / sum the members' lowest (a text hits sum's rule), a label mean
    the mixture's (``units.judging.label_confidence``, phase 3 — without a verdict, P(its
    label))."""
    block = lv.how["block"]
    if lv.which in ("any", "worst"):
        return _kept(lv, chosen, result)
    if result.type == "label":
        labels = lv.how["labels"]
        probs: dict[int, float] = {}
        for b in result.dist:
            probs[int(b.lo)] = probs.get(int(b.lo), 0.0) + b.p
        reason = LABEL_AGGREGATE_MEAN_REASON.format(
            n=len(lv.ok), noun=lv.noun, tail=lv.tail, label=labels[int(result.point)],
            p=probs.get(int(result.point), 0.0), decimals=DETAIL_FLOAT_DECIMALS,
        )
    else:
        reason = HITS_AGGREGATE_REASON.format(
            rule=lv.rule, n=len(lv.ok), noun=lv.noun, tail=lv.tail,
            count=rounding.count_text(result.point, [block["min"]]),
            mark=HITS_CENSORED_MARK if result.censored else "",
            min=block["min"],
        )
    if block is None:
        # A label without a verdict (a choice / levels without pass.labels): the first
        # member's whole detail — its `answer` the level's — score and verdict null, the
        # confidence the mixture's P(its label).
        rep = lv.ok[0].outcome
        return replace(
            rep,
            score=None, verdict=None, confidence=units_judging.label_confidence(result),
            reason=reason,
            detail=lv.detail(chosen=(lv.ok[0].label, rep.detail)),
            regions=lv.regions,
            localization=lv.localization,
            text_layer=None,
            complete=lv.complete,
            unit=result,
        )
    verdict = units_judging.verdict_of(result, block)
    score = SCORE_HI if verdict == "PASS" else SCORE_LO
    if result.type == "label":
        confidence = units_judging.label_confidence(result)
    else:
        confidences = [m.outcome.confidence for m in lv.ok if m.outcome.confidence is not None]
        confidence = min(confidences) if confidences else None
    return Outcome(
        status="ok",
        method=lv.method,
        score=score,
        verdict=verdict,
        confidence=confidence,
        reason=reason,
        # The stable keys, `value` the aggregate's score, `answer` the level's (rebuilt) and
        # every other rebuilt key.
        detail=lv.detail(value=score),
        regions=lv.regions,
        localization=lv.localization,
        complete=lv.complete,
        unit=result,
    )


def pages_outcome(c: CriterionInput, items: list[int], outcomes: list[Outcome]) -> Outcome:
    """One document's pages collapsed under the criterion's ``pages`` rule."""
    members = [Member(f"item {n}", n, o) for n, o in zip(items, outcomes)]
    return aggregate_level(c, c.aggregate_rules()["pages"], members, "item")


@dataclass
class Aggregated:
    """A criterion after both levels."""

    final: Outcome
    per_document: list[Outcome]
    used: dict[str, Any]


def aggregate_criterion(c: CriterionInput, run, groups) -> Aggregated:
    """Both levels for one criterion's ``scheduler.CriterionUnits`` (``run``)."""
    rules = c.aggregate_rules()
    if run.scope == "document":
        per_document = [run.outcomes[g.index] for g in groups]
        used = {
            "pages": None,
            "documents": rules["documents"],
            "note": "options.scope is 'document': each document is searched as one "
                    "text, so there is no pages level and its rule is ignored",
        }
    else:
        per_document = [
            pages_outcome(c, [ctx.item for ctx in g.items],
                          [run.outcomes[ctx.item] for ctx in g.items])
            for g in groups
        ]
        used = {"pages": rules["pages"], "documents": rules["documents"]}

    def only_item(g) -> Optional[int]:
        # A single-page document's answer is that page's own record (one
        # member passes straight through), so the documents level tags it
        # with the page's item; a document-scope unit has no item.
        return g.items[0].item if run.scope != "document" and len(g.items) == 1 else None

    members = [Member(f"document {g.index}", only_item(g), o) for g, o in zip(groups, per_document)]
    final = aggregate_level(c, rules["documents"], members, "document")
    return Aggregated(final=final, per_document=per_document, used=used)
