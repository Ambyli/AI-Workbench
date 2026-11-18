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
rule (``units.combine`` — the formula each type had before 3b, nothing
added) and judges the result once, with the type's rule against the
criterion's pass block — never a mean of verdicts, never a rounded
score. Its ``detail.unit`` is the rule's result (a point; a label level also
the distribution its rule read); every member's unit goes up unchanged in
``detail.aggregate.units``, nested level by level (``units.handed_up``), so
the result carries what a corrected formula would need. The rules, per
answer type (``config.ANSWER_RULES``; another is refused at submit):

    any          the highest member (the first on a tie): PASS if any member
                 passes — its outcome kept whole. rating: the max score; hits:
                 the max count (a "9 or more" over an exact 9; text: then the
                 higher best ratio); label, judged: the first member that
                 PASSES, unjudged: the highest level (yes over no)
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
    _hits_level     text hits, judged or not — any / worst keep the chosen
                    member whole (``units.pick_hits``: the count, then the best
                    ratio); mean / sum build ONE full match record (counts
                    combined, the best ratio the max, snippets tagged ``from``),
                    judged by the text rubric (``units.judge_hits_text`` — a
                    near miss of 4-6 is MARGINAL), its confidence the members'
                    lowest, worded by ``text_eval.hits_reason``
    _answer_level   an llm hits or label answer (``detail.answer``), judged or
                    not — any / worst keep the chosen member whole, its own
                    confidence; mean / sum (mean for a label) are judged from
                    the level's point, the stable keys with ``value`` the score
                    (unjudged: the first member's whole detail); a hits mean /
                    sum's confidence is the members' lowest (text hits' rule), a
                    label mean's the mixture's (phase 3)
    _located_level  a RATING under ``score: false`` — geometry only, never a
                    judgement: its units were withheld, so its
                    ``detail.unit`` is null at every level

Defaults (``api.criterion_options.default_aggregate``): llm presence and
detector ``any`` / ``all``; llm quality / auto and cv ``worst`` / ``worst``;
text hits and llm hits ``sum`` / ``sum``; text rating ``any`` / ``any``; a
judged label ``worst`` / ``worst``, an unjudged one ``mean`` / ``mean``.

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
    already carries its own ``page = item``), whatever the rule picked, and
    whether or not the criterion is scored.
  * **Rebuilt keys are rebuilt, whatever the rule.** A ``detail`` key
    declared with ``rebuild=`` (``result_specs.FieldSpec`` — every type's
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
``_LOCATED_``, ``_MEAN_REASON``, ``HITS_COMBINED_REASON``,
``HITS_AGGREGATE_REASON(_JUDGED)``, ``LABEL_AGGREGATE_MEAN_REASON``).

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

from analysis.outcome import Outcome
from analysis.result_specs import RebuildContext, aggregated_detail, member_value, with_metric
from analysis import text_eval
from api.schemas import CriterionInput
from config import (
    AGGREGATE_ERRORED_TAIL,
    AGGREGATE_LOCATED_REASON,
    AGGREGATE_MEAN_REASON,
    AGGREGATE_NONE_REASON,
    AGGREGATE_PICK_REASON,
    DETAIL_FLOAT_DECIMALS,
    HITS_AGGREGATE_REASON,
    HITS_AGGREGATE_REASON_JUDGED,
    HITS_CENSORED_MARK,
    HITS_COMBINED_REASON,
    LABEL_AGGREGATE_MEAN_REASON,
    SCORE_HI,
    SCORE_LO,
    TEXT_AGGREGATE_MAX_SNIPPETS,
)
import units


@dataclass
class Member:
    """One input to a level: a label for the reason, the item it is (every
    member of the pages level; at the documents level, a document of one
    page -- else None), and its outcome."""

    label: str
    item: Optional[int]
    outcome: Outcome


def _rule(rule: str) -> str:
    return "worst" if rule == "all" else rule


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
    how: dict                 # units.reporting: block, labels, options, pass_indexes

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
    which = _rule(rule)
    resolved = c.resolved_options()
    how = units.reporting(c.type, resolved, c.score)
    answer_type = c.answer_type()
    # A rating under score: false withheld its units with the judgement: no rule to
    # apply, geometry only. Every other ok member carries its unit (the scheduler's guard).
    withheld = answer_type == "rating" and not c.score
    result: Optional[units.Unit] = None
    chosen: Optional[int] = None
    if not withheld:
        member_units = [m.outcome.unit for m in ok]
        result = units.combine(member_units, which, judged=c.score, pass_indexes=how["pass_indexes"])
        if which in ("any", "worst"):
            chosen = units.pick(member_units, which, judged=c.score)
    lv = _Level(
        c=c, rule=rule, which=which, ok=ok, noun=noun, tail=tail, level=level,
        method=ok[0].outcome.method, regions=regions, localization=localization,
        complete=complete, how=how,
        context=RebuildContext(which, level, resolved, c.score, unit=result,
                               pass_block=how["block"], chosen=chosen, criterion_type=c.type),
    )
    if c.reports_answer():
        return _answer_level(lv, result, chosen)
    if answer_type == "hits":
        return _hits_level(lv, result, chosen)
    if withheld:
        return _located_level(lv)
    return _rating_level(lv, result, chosen)


def _kept(lv: _Level, chosen: int, result: units.Unit) -> Outcome:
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


def _located_level(lv: _Level) -> Outcome:
    """A rating under ``score: false``: geometry only, never a judgement. The detail keeps its
    shape (the first member's) with the members' values; ``detail.unit`` null."""
    rep = lv.ok[0].outcome
    return replace(
        rep,
        score=None, verdict=None, confidence=None,
        reason=AGGREGATE_LOCATED_REASON.format(
            located=sum(1 for m in lv.ok if m.outcome.regions), n=len(lv.ok), noun=lv.noun,
            tail=lv.tail, label=lv.ok[0].label, reason=rep.reason or "",
        ).strip(),
        detail=lv.detail(chosen=(lv.ok[0].label, rep.detail)),
        regions=lv.regions,
        localization=lv.localization,
        text_layer=None,
        complete=lv.complete,
        unit=None,
    )


def _rating_level(lv: _Level, result: units.Unit, chosen: Optional[int]) -> Outcome:
    """A rating (llm rating, text rating, cv, detector), judged: any / worst keep the member
    with the max / min exact point (the first on a tie); mean is judged once from the exact,
    unrounded mean against the criterion's rating pass block — ``score`` stored on its
    verdict's side of each line (``units.as_number``), ``confidence`` the members' mean,
    ``value`` the mean of the members' values."""
    if lv.which in ("any", "worst"):
        return _kept(lv, chosen, result)
    if lv.which != "mean":
        raise ValueError(f"a rating aggregates by any, worst / all or mean, not {lv.rule!r}")
    block = lv.how["block"]
    lines = units.rating_lines(block)
    confidences = [m.outcome.confidence for m in lv.ok if m.outcome.confidence is not None]
    # `value` is the mean of the members' headline numbers — their
    # measurement (cv), best box (detector) or score (llm, text rating).
    values = [float(v) for v in (member_value(d) for _, d in lv.members)
              if isinstance(v, (int, float))]
    return Outcome(
        status="ok",
        method=lv.method,
        score=units.as_number(result.point, lines),
        verdict=units.judge_rating(result.point, block),
        confidence=round(sum(confidences) / len(confidences)) if confidences else None,
        reason=AGGREGATE_MEAN_REASON.format(n=len(lv.ok), noun=lv.noun,
                                            mean=units.score_text(result.point, lines), tail=lv.tail),
        detail=lv.detail(value=(round(sum(values) / len(values), DETAIL_FLOAT_DECIMALS)
                                if values else None)),
        regions=lv.regions,
        localization=lv.localization,
        complete=lv.complete,
        unit=result,
    )


def _hits_level(lv: _Level, result: units.Unit, chosen: Optional[int]) -> Outcome:
    """A text hits criterion, judged or not. any / worst: the member ``units.pick_hits`` keeps
    (the first max / min by count, then best ratio — the monotone rubric makes its score the max
    / min score), whole. mean / sum: ONE full match record — ``count`` the level's count (the
    members' added, or their mean; stored on its side of ``pass.min``), ``best_ratio`` the max,
    ``searched_chars`` the sum, the first ``TEXT_AGGREGATE_MAX_SNIPPETS`` snippets tagged
    ``from``, ``text_source`` single / ``mixed`` / ``none`` — judged by ``units.judge_hits_text``
    (a near miss of 4-6 is MARGINAL), its confidence the members' lowest; unjudged, no
    judgement."""
    if lv.which in ("any", "worst"):
        return _kept(lv, chosen, result)
    c = lv.c
    opts = lv.how["options"]
    block = lv.how["block"]
    need = text_eval.hits_need(opts, c.score)
    lines = [block["min"]] if block is not None else []
    count = units.as_number(result.point, lines)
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
        "pass_min": text_eval.pass_min(opts, c.score),
        "fuzzy_threshold": opts["fuzzy_threshold"] if opts["match"] == "fuzzy" else None,
        "text_source": sources[0] if len(sources) == 1 else ("mixed" if sources else "none"),
    }
    reason = HITS_COMBINED_REASON.format(
        rule=lv.rule, n=len(lv.ok), noun=lv.noun, tail=lv.tail,
        reason=text_eval.hits_reason(result.point, best, opts, searched, judged=c.score),
    )
    if c.score:
        # The text hits rubric on the level's count and best ratio — the evaluator's own.
        score, verdict = units.judge_hits_text(result.point, result.best_ratio, opts)
        confidences = [m.outcome.confidence for m in lv.ok if m.outcome.confidence is not None]
        confidence = min(confidences) if confidences else None
    else:
        score = verdict = confidence = None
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


def _answer_level(lv: _Level, result: units.Unit, chosen: Optional[int]) -> Outcome:
    """An llm hits or label answer (``detail.answer``), judged or not — its own branch, run
    before the geometry-only one (an unjudged answer still reports). any / worst: the member
    the rule keeps (``units.pick``: a hits count's max / min; a judged label's first passing /
    failing member — by the members' VERDICTS; an unjudged label's highest / lowest level),
    whole — its own confidence too. mean / sum (mean for a label): judged once from the level's
    point — ``score`` 10 / 1, the stable keys with ``value`` that score; unjudged, the FIRST
    member's whole detail (``from`` names it). ``detail.answer`` is rebuilt
    (``llm_eval.combine_answers``). The confidence is the formula's: a hits mean / sum
    the members' lowest (a text hits sum's rule), a label mean the mixture's
    (``units.label_confidence``, phase 3) — null under ``score: false`` at the top level."""
    c = lv.c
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
        wording = HITS_AGGREGATE_REASON_JUDGED if block is not None else HITS_AGGREGATE_REASON
        lines = [block["min"]] if block is not None else []
        reason = wording.format(
            rule=lv.rule, n=len(lv.ok), noun=lv.noun, tail=lv.tail,
            count=units.count_text(result.point, lines),
            mark=HITS_CENSORED_MARK if result.censored else "",
            min=block["min"] if block is not None else None,
        )
    if not c.score:
        # Unjudged: the first member's whole detail, as every score: false aggregate keeps —
        # its `answer` the level's.
        rep = lv.ok[0].outcome
        return replace(
            rep,
            score=None, verdict=None, confidence=None,
            reason=reason,
            detail=lv.detail(chosen=(lv.ok[0].label, rep.detail)),
            regions=lv.regions,
            localization=lv.localization,
            text_layer=None,
            complete=lv.complete,
            unit=result,
        )
    verdict = units.verdict_of(result, block)
    score = SCORE_HI if verdict == "PASS" else SCORE_LO
    if result.type == "label":
        confidence = units.label_confidence(result)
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
