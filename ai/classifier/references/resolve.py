"""Submit-time resolution of an /assess request's ``references``.

Everything that needs the reference STORE is decided here, at submit, so the
worker never looks a reference up by id and a request that cannot be served
is refused on the POST:

    resolve_references()  the request → ``Resolved``: the criteria to run
                          (the caller's, or the listed references' merged by
                          name) and the PLAN the worker follows — which
                          examples guide which criterion. The plan rides in
                          the job payload as its optional ``references`` key.
    match_target()        how ONE criterion finds its examples — the matching
                          order below, as ``(matched_by, value)``.
    auto_pool()           ``references: "auto"``: the ready references with a
                          usable criterion that one of the request's criteria
                          that use references (``options.reference``) matches
                          (the same order) AND that fits it
                          (``references.model.fit``),
                          filtered by tags, newest first, capped at
                          CLASSIFIER_REFERENCE_AUTO_POOL_MAX. The plan then
                          carries, for the worker's per-item selection call,
                          each pool reference's catalogue entry
                          (``references.render.catalogue_entry``) and its
                          usable examples by reference id — ``examples`` by
                          folded criterion name and ``examples_by_key`` by
                          folded key — and, per criterion, the pool examples it
                          matches that do NOT fit it (``skipped``), so the
                          worker picks from these and never reads the store's
                          rows.
    ReferenceResolutionError  carries the HTTP status (400 / 409) and the
                          message; ``api.assess`` turns it into the response.

The store-checked rules (the static ones are on ``api.schemas.CriteriaRequest``, the base of
both request models):

  * an unknown id — 400, naming every unknown id at once;
  * a reference that is not ``ready`` — 409;
  * ``criteria`` omitted: the references' criteria are inherited, merged by
    name in list order; a stored criterion today's rules refuse (its
    ``options.model`` since removed or made unavailable) is a 400 naming it
    (``config.REFERENCE_INHERITED_INVALID``); one name with a different type /
    options / weight / score / depends_on / key in two references is a 400
    naming both, and the merged list goes back through the request's own model
    — ``AssessRequest``, or ``AssessValidateRequest`` on POST /assess/validate
    (every request rule re-runs; a refusal there is the 400
    ``config.REFERENCE_INHERITED_REQUEST_INVALID`` — e.g. a typed criterion stored
    on a one-image model, now given ``options.reference``);
  * ``auto`` with ``criteria`` omitted — 400 (there is nothing to match on);
  * an explicit ``options.reference.criterion`` that no listed reference has —
    400 (an unmatched ``key`` or name is NOT an error: that criterion scores
    unguided, with a note) — and one that names a usable criterion that does
    not FIT the criterion (``config.REFERENCE_CRITERION_UNFIT``);
  * more examples for one criterion than CLASSIFIER_REFERENCE_MAX_PER_CRITERION
    — 400.

The matching order (``match_target``; API.md § How a criterion finds its
examples), the first that is set deciding, every comparison case-folded:

  1. ``options.reference.criterion`` → the reference criterion with that NAME
     (``matched_by: "criterion"``);
  2. the criterion's ``key`` → the reference criteria with that KEY
     (``"key"``) — a keyed criterion never falls back to its name;
  3. its own ``name`` → the reference criteria with that NAME (``"name"``).

Only ``usable`` reference criteria are examples (the model answers them and
they have an expected answer), and only for a criterion they FIT
(``references.model.fit``, ZT-603 phase 7b): the same answer type and kind, a
choice / levels the same label set, a value the same format. A matched usable
criterion that does not fit is SKIPPED — listed in the plan entry's
``skipped`` (``{reference_id, criterion, why}``), which the worker names in
``detail.reference.note`` — or a 400 when ``options.reference.criterion``
names it. A criterion is guided only when it asks:
``CriterionInput.uses_references`` — it has ``options.reference`` (ZT-603
phase 4, B21) and references CAN guide it (``guided_by_llm``: the model
answers it — every mode and answer type). Every other criterion gets no plan
entry, no ``auto`` pool target and no selection. One with no matching example
simply scores without one (``detail.reference.applied: false`` says why). The
plan records the rule and the value per criterion (``matched_by``,
``matched`` — both always written), and the worker reads them.

Inheriting (``criteria`` omitted, explicit ids) adds ``options.reference: {}``
to each copied criterion references can guide (``_inherit``): a stored
reference criterion never holds the block (POST refuses it, and
``api.references._as_reference_criterion`` drops a job's), so without it the
inherited request would guide nothing — and when none can be guided, the
rebuilt request is ``config.REFERENCES_UNUSED``. A stored criterion is
inherited as it was sent — a fast or adaptive one, or a typed answer, runs so,
guided by the references' examples that fit it.

Process flow position: called by ``api.assess`` between validating the
request and checking its documents — and by its dry run, POST /assess/validate,
on the same request without documents (``api.schemas.CriteriaRequest``, the
base of both request models). Imports the store and the request models; never
``analysis`` or ``llm``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, Optional, TypeVar

from pydantic import ValidationError

from common import validation

from api.criterion_options import identity, rejudged_expected
from api.schemas import CriterionInput
from config import (
    REFERENCE_AUTO_POOL_MAX,
    REFERENCE_CRITERION_UNFIT,
    REFERENCE_INHERITED_INVALID,
    REFERENCE_INHERITED_REQUEST_INVALID,
    REFERENCE_MAX_PER_CRITERION,
)
from references.model import Reference, fit
from references.render import catalogue_entry
from references.store import ReferenceRegistry

if TYPE_CHECKING:  # a type only: RequestT's bound and the annotations below
    from api.schemas import CriteriaRequest

# Either request model, kept by what takes one and gives it back (references.resolve._inherit,
# resolve_references' Resolved, api.assess._resolve): an AssessRequest in, an AssessRequest out.
RequestT = TypeVar("RequestT", bound="CriteriaRequest")


class ReferenceResolutionError(Exception):
    """A request whose references cannot be served; ``status`` is 400 or 409."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class Resolved(Generic[RequestT]):
    """What the submit decided: the request to run (the caller's own model — an /assess
    request, or the dry run's), and the worker's plan."""

    request: RequestT
    plan: Optional[dict[str, Any]]
    reference_ids: list[str]


def _fold(name: str) -> str:
    return name.casefold().strip()


def polarity_of(verdict: Any) -> str:
    """An example's polarity from its verdict: ``pass`` / ``fail`` / ``marginal``, and
    ``unjudged`` for none (a label example guiding a choice / levels without ``pass.labels``; a
    censored hits count below the request's ``pass.min`` — paired on neither side) — what the
    contrastive pairing (``analysis.references.plan_calls``) and the box loop's selection
    read."""
    if verdict is None:
        return "unjudged"
    return {"PASS": "pass", "FAIL": "fail"}.get(verdict, "marginal")


def _targets(request: CriteriaRequest) -> list[tuple[CriterionInput, str, str, dict[str, Any]]]:
    """``(criterion, matched_by, value, its resolved answer)`` for every request criterion that
    uses references — what a reference criterion is matched (``match_target``) and fitted
    (``references.model.fit``) against."""
    return [(c, *match_target(c), c.resolved_answer())
            for c in request.criteria if c.uses_references()]


def _expected_for(request: CriteriaRequest):
    """``(reference criterion name, its record entry) -> the expected answer its catalogue entry
    shows``: re-judged under the first request criterion that matches it (``match_target`` /
    ``_matches``: by key, else name) AND that it fits (``api.criterion_options.
    rejudged_expected`` — its verdict, and a typed answer's score with it) — else as stored."""
    targets = _targets(request)

    def expected_for(name: str, entry: dict[str, Any]) -> dict[str, Any]:
        expected = entry.get("expected") or {}
        for _, by, value, answer in targets:
            if _matches(by, value, name, entry) and fit(entry, answer) is None:
                return rejudged_expected(answer, expected)
        return expected

    return expected_for


def _fold_key(key: Optional[str]) -> Optional[str]:
    return None if key is None else _fold(key)


def match_target(c: CriterionInput) -> tuple[str, str]:
    """How ``c`` finds its examples: ``(matched_by, value)``, the first rule
    that is set — ``("criterion", options.reference.criterion)``, else
    ``("key", c.key)``, else ``("name", c.name)``.

    Reads the RAW ``options.reference.criterion``: the resolved option always
    defaults to the name, which would hide the key."""
    reference = getattr(c.options, "reference", None)
    if reference is not None and reference.criterion is not None:
        return "criterion", reference.criterion
    if c.key is not None:
        return "key", c.key
    return "name", c.name


def _matches(by: str, value: str, ref_name: str, entry: dict[str, Any]) -> bool:
    """Whether the reference criterion ``ref_name`` (its record ``entry``) is
    what ``(by, value)`` asks for: its KEY for ``key``, its NAME otherwise.
    ``key`` is optional: a reference criterion without one is matched by name only."""
    if by == "key":
        return _fold_key((entry.get("input") or {}).get("key")) == _fold(value)
    return _fold(ref_name) == _fold(value)


def _same(a: CriterionInput, b: CriterionInput) -> bool:
    """Whether two references hold the SAME criterion. ``options.model`` /
    ``options.mode`` are not part of a criterion's identity (``identity``):
    the same question answered on two models is one criterion — the first
    reference's options (model included) are the ones inherited. The ``key`` is part of it
    (compared case-folded): one name keyed two ways would be found two ways.

    The box loop's settings ARE compared, as resolved: ``options.boxes`` — every
    setting, ``boxes.mode`` included (unset = ``"reasoned"``), ``boxes.refine``,
    ``boxes.verify_partial``, ``boxes.verify_min_span``, ``boxes.max_attempts`` —
    and ``options.reference.boxes.*`` when ``options.reference`` is there (a
    stored input never holds it). A stored ``input`` holds what its creator sent
    (``null`` when unset), and both sides resolve an unset one to THIS
    container's service default. So "unset" and "set to the current default" are
    the same criterion (the first reference's input is inherited, unset staying
    unset), while two references that would run the loop differently today — a
    fast loop and a reasoned one included — are a conflict."""
    return (
        a.type == b.type
        and identity(a.resolved_options(), a.type) == identity(b.resolved_options(), b.type)
        and a.weight == b.weight
        and a.score == b.score
        and a.depends_on == b.depends_on
        and _fold_key(a.key) == _fold_key(b.key)
    )


def _inherit(request: RequestT, refs: list[Reference]) -> RequestT:
    """The request with the references' criteria, merged by name — each one
    references can guide (``guided_by_llm``) with ``options.reference: {}`` added,
    since a criterion is guided only with the block and a stored reference
    criterion never holds one — every mode and answer type the model answers. The
    rest (text, detector, an OpenCV-answered cv) stay unguided; when none can be
    guided the rebuilt request fails as ``config.REFERENCES_UNUSED``. The rebuilt request is
    the caller's own model (``type(request)``) and keeps what that model says a rebuild keeps
    (``inherited_fields``: an /assess request its documents, the dry run nothing); a rebuilt
    request its rules refuse is ``config.REFERENCE_INHERITED_REQUEST_INVALID`` wrapping their
    message — the same bytes on both routes."""
    merged: dict[str, tuple[CriterionInput, str]] = {}
    for ref in refs:
        for name, entry in ((ref.record or {}).get("criteria") or {}).items():
            try:
                c = CriterionInput.model_validate(entry["input"])
            except ValidationError as exc:
                # A stored criterion today's rules refuse (its options.model gone from the
                # registry or unavailable, a rule tightened since): a 400 naming it, never a 500.
                raise ReferenceResolutionError(400, REFERENCE_INHERITED_INVALID.format(
                    reference_id=ref.id, criterion=name, error=validation.validation_message(exc)))
            if name in merged:
                prior, owner = merged[name]
                if not _same(prior, c):
                    raise ReferenceResolutionError(
                        400,
                        f"criterion {name!r} differs between references {owner} and "
                        f"{ref.id} (type, options, weight, score, depends_on or key); "
                        "send `criteria` explicitly to choose",
                    )
                continue
            merged[name] = (c, ref.id)
    criteria = []
    for c, _ in merged.values():
        dump = c.model_dump()
        if c.guided_by_llm() and dump["options"].get("reference") is None:
            dump["options"]["reference"] = {}
        criteria.append(dump)
    body: dict[str, Any] = request.inherited_fields()
    body.update(criteria=criteria, references=request.reference_ids())
    # The job's model rides through the rebuild (only when sent, so an
    # inherited request without one stays "default").
    if request.model is not None:
        body["model"] = request.model
    try:
        return type(request).model_validate(body)
    except ValidationError as exc:
        raise ReferenceResolutionError(400, REFERENCE_INHERITED_REQUEST_INVALID.format(
            error=validation.validation_message(exc)))


def _example(ref: Reference, name: str, entry: dict[str, Any]) -> dict[str, Any]:
    """One example as the worker needs it — plain data, no store handle.

    ``hint`` is the REFERENCE criterion's own ``options.hint``, always written
    (None when its input has none): the box loop shows a FAIL example only
    when it is ``presence``, where FAIL means "not there"
    (``analysis.references.box_selection``)."""
    expected = entry["expected"]
    verdict = expected["verdict"]
    page = (ref.record or {}).get("page") or {}
    return {
        "reference_id": ref.id,
        "title": ref.title,
        "criterion": name,
        "expected": dict(expected),
        "polarity": polarity_of(verdict),
        "region_source": entry.get("region_source"),
        "regions": list(entry.get("regions") or []),
        "composite": entry.get("composite"),
        "geometry": page.get("geometry"),
        "hint": ((entry.get("input") or {}).get("options") or {}).get("hint"),
    }


def _skip(ref: Reference, name: str, why: str) -> dict[str, Any]:
    """A matched usable example that does not fit, as the plan's ``skipped`` lists it."""
    return {"reference_id": ref.id, "criterion": name, "why": why}


def _rejudged(example: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    """``example`` (``_example``) as ``c`` is shown it: its expected verdict (and a typed
    answer's score) re-judged under ``c``'s RESOLVED ``answer`` — its own pass block —
    (``api.criterion_options.rejudged_expected``) and its polarity with it, so the plan, the
    job result's ``references`` and the dry run report what the worker's guide shows (it
    re-judges again: the same result)."""
    expected = rejudged_expected(answer, example["expected"])
    return {**example, "expected": expected, "polarity": polarity_of(expected["verdict"])}


def _examples_for(
    c: CriterionInput, refs: list[Reference]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str]:
    """Every example for ``c`` across ``refs``, in list order — each usable reference criterion
    it matches (``match_target``) that FITS it (``references.model.fit``), re-judged under
    ``c``'s pass block (``_rejudged``) — the matched usable ones that do not (``_skip``: why
    not), and the rule and value it matched by."""
    by, value = match_target(c)
    answer = c.resolved_answer()
    found, skipped = [], []
    for ref in refs:
        for name, entry in ((ref.record or {}).get("criteria") or {}).items():
            if not entry.get("usable") or not _matches(by, value, name, entry):
                continue
            why = fit(entry, answer)
            if why is None:
                found.append(_rejudged(_example(ref, name, entry), answer))
            else:
                skipped.append(_skip(ref, name, why))
    return found, skipped, by, value


async def auto_pool(
    request: CriteriaRequest, registry: ReferenceRegistry
) -> tuple[list[Reference], bool]:
    """The ``auto`` pool, fixed at submit: ``(references, truncated)``. A
    reference joins when one of its usable criteria is what some criterion that
    uses references (``uses_references``) asks for (``match_target`` — by name,
    or by key) AND fits it (``references.model.fit``)."""
    auto = request.auto_references()
    assert auto is not None
    targets = _targets(request)
    ready, _ = await registry.list(status="ready", limit=100_000)
    pool: list[Reference] = []
    for ref in ready:  # newest first
        tags = set(ref.tags)
        if auto.tags:
            if auto.tags_match == "all" and not set(auto.tags) <= tags:
                continue
            if auto.tags_match == "any" and not set(auto.tags) & tags:
                continue
        if any(
            entry.get("usable") and _matches(by, value, name, entry)
            and fit(entry, answer) is None
            for name, entry in ((ref.record or {}).get("criteria") or {}).items()
            for _, by, value, answer in targets
        ):
            pool.append(ref)
    return pool[:REFERENCE_AUTO_POOL_MAX], len(pool) > REFERENCE_AUTO_POOL_MAX


async def resolve_references(
    request: RequestT, registry: ReferenceRegistry
) -> Resolved[RequestT]:
    """Validate ``request.references`` against the store and build the plan.

    Raises:
        ReferenceResolutionError: A store-checked rule failed (module docstring).
    """
    if request.references is None:
        return Resolved(request=request, plan=None, reference_ids=[])

    if request.auto_references() is not None:
        if not request.criteria_given():
            raise ReferenceResolutionError(
                400,
                "references \"auto\" picks examples for the request's criteria, so it "
                "needs `criteria`; to inherit a reference's criteria, list its id",
            )
        pool, truncated = await auto_pool(request, registry)
        criteria_plan = {}
        for c in request.criteria:
            if not c.uses_references():
                continue
            # The pool examples this criterion matches that do not fit it: the worker skips
            # each one an item's selection picks, naming it (a pool reference may have joined
            # for another criterion).
            _, skipped, by, value = _examples_for(c, pool)
            criteria_plan[c.name] = {
                "matched": value, "matched_by": by, "options": c.reference_options(),
                "skipped": skipped,
            }
        examples = {
            ref.id: {
                _fold(name): _example(ref, name, entry)
                for name, entry in ((ref.record or {}).get("criteria") or {}).items()
                if entry.get("usable")
            }
            for ref in pool
        }
        # The same examples by folded key, for criteria matched by key — one
        # example per key, since keys are unique within a reference. Only
        # references that have a keyed usable criterion appear.
        examples_by_key: dict[str, dict[str, dict[str, Any]]] = {}
        for ref in pool:
            for name, entry in ((ref.record or {}).get("criteria") or {}).items():
                key = (entry.get("input") or {}).get("key")
                if entry.get("usable") and key is not None:
                    examples_by_key.setdefault(ref.id, {})[_fold(key)] = _example(
                        ref, name, entry
                    )
        return Resolved(
            request=request,
            plan={
                "mode": "auto",
                "requested": request.auto_references().model_dump(),
                "pool": [r.id for r in pool],
                "pool_truncated": truncated,
                "resolved": [],
                "inherited": False,
                "criteria": criteria_plan,
                # The selection prompt's lines (config.CATALOGUE_LINES), each re-judged
                # under the request criterion it matches and fits.
                "catalogue": [catalogue_entry(ref, _expected_for(request)) for ref in pool],
                "examples": examples,
                "examples_by_key": examples_by_key,
            },
            reference_ids=[r.id for r in pool],
        )

    ids = request.reference_ids()
    found = {i: await registry.get(i) for i in ids}
    unknown = [i for i, r in found.items() if r is None]
    if unknown:
        raise ReferenceResolutionError(400, f"unknown reference id(s): {unknown}")
    not_ready = {i: r.status for i, r in found.items() if r.status != "ready"}
    if not_ready:
        raise ReferenceResolutionError(
            409,
            "reference(s) not ready: "
            + ", ".join(f"{i} is {status}" for i, status in not_ready.items())
            + " — poll GET /references/{id} until ready",
        )
    refs = [found[i] for i in ids]
    inherited = not request.criteria_given()
    if inherited:
        request = _inherit(request, refs)

    criteria_plan: dict[str, Any] = {}
    for c in request.criteria:
        if not c.uses_references():
            continue
        opts = c.reference_options()
        examples, skipped, by, value = _examples_for(c, refs)
        # Only an explicit options.reference.criterion is a promise that the
        # example exists — and fits; an unmatched key or name scores unguided, noted, and a
        # matched one that does not fit is skipped, noted.
        if by == "criterion" and skipped:
            unfit = skipped[0]
            raise ReferenceResolutionError(400, REFERENCE_CRITERION_UNFIT.format(
                name=c.name, value=value, reference_id=unfit["reference_id"],
                criterion=unfit["criterion"], why=unfit["why"]))
        if by == "criterion" and not examples:
            raise ReferenceResolutionError(
                400,
                f"criterion {c.name!r}: options.reference.criterion {value!r} is not a "
                f"usable criterion of any listed reference ({ids})",
            )
        if len(examples) > REFERENCE_MAX_PER_CRITERION:
            raise ReferenceResolutionError(
                400,
                f"criterion {c.name!r} matches {len(examples)} examples across the listed "
                f"references; CLASSIFIER_REFERENCE_MAX_PER_CRITERION is "
                f"{REFERENCE_MAX_PER_CRITERION} — list fewer references",
            )
        criteria_plan[c.name] = {
            "matched": value,
            "matched_by": by,
            "options": opts,
            "examples": examples,
            "skipped": skipped,
        }
    return Resolved(
        request=request,
        plan={
            "mode": "explicit",
            "requested": ids,
            "pool": None,
            "pool_truncated": False,
            "resolved": ids,
            "inherited": inherited,
            "criteria": criteria_plan,
        },
        reference_ids=ids,
    )
