"""POST /assess/validate — /assess's dry run: its checks without documents, no job.

The route (``api.assess.validate``) takes /assess's JSON body without its documents and runs
every submit check that needs none through the SAME code as /assess — ``_json_object``,
``_validate`` (the request model's rules are ``api.schemas.CriteriaRequest``'s, the base of
``AssessRequest`` and ``AssessValidateRequest``), ``_resolve`` (the reference store) and
``_check_detector`` — then answers what /assess would run. Pinned here:

  * **Parity** — every /assess refusal the existing tables list
    (``test_label_answers.REQUEST_400``, ``test_references_assess.STATIC_REFUSALS``) and this
    file's own (``PARITY_400``: the request, the model rules on each effective model, the
    readout and hits schemes, the escalation model, the detector rule; the reference store's —
    unknown, not ready, an unfit ``options.reference.criterion``, the per-criterion cap, an
    inheritance conflict, an inherited criterion or rebuilt request today's rules refuse — the
    latter pinned whole —, auto without criteria) is answered by the dry run with the SAME
    status and the SAME bytes; and the two request models share every validator and field
    (``test_both_request_models_share_every_rule``), so a rule added later is shared too.
  * **Its own refusals** — a ``documents`` / ``document`` key is pydantic's unknown-key 400;
    JSON only (415); a body that is not an object (its own sentence); /assess still checks its
    documents first, as before.
  * **The 200** — per answer type × mode the readout the run would use, from the real scheme
    functions (a rating's digits; a label's letters, digits after a single-letter label, codes
    above label_cap; a hits count's digit and number; a value written; reasoned null), each
    criterion's effective model (null when no model answers it) and ``options_used`` equal to
    what the job echoes (the payload's round trip); omitted criteria = the defaults; the
    references plan (explicit ids with examples and skipped ones, inherited criteria, auto's
    pool) equal to ``JobReferences.summary`` of the plan /assess would queue.
  * **No job** — no queue check, no admit, no registration, no model call, no document fetch;
    and with Postgres, a FULL queue (CLASSIFIER_QUEUE_LIMIT) refuses /assess and not the dry
    run, which writes no row and counts nothing; the real reference store; and a real job's
    ``options_used``, ``request.model`` and ``references`` equal to the dry run's.

Run with (the Postgres tests skip without ``TEST_POSTGRES_DSN`` — conftest.py)::

    TEST_POSTGRES_DSN=postgresql://postgres@localhost:5432/postgres \\
    UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \\
        python -m pytest unit-tests/classifier/test_assess_validate.py -q -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import inspect
import json

import pytest

import config
from analysis.references import JobReferences
from api import assess as assess_api
from api.schemas import AssessRequest, AssessValidateRequest, CriteriaRequest, CriterionInput
from documents import intake
from inference import transport
from jobs import queue as queue_module
from llm import answers as llm_answers
from models import registry as models_registry
from references import resolve as resolve_module
from references.model import Reference
from references.resolve import resolve_references
from scoring import settings as scoring_settings
from vocabulary import settings as vocabulary_settings

from test_adaptive_mode import REGISTRY as ADAPTIVE_REGISTRY
from test_adaptive_mode import _registry as adaptive_registry
from test_label_answers import REQUEST_400
from test_references_assess import INHERITED_ONE_IMAGE_400, STATIC_REFUSALS

TXT = {"type": "text", "data": "Total due $5"}
VALIDATE = "/assess/validate"
HOUSE = "has a house"
METER = "has a meter"
YESNO = {"type": "label", "kind": "yesno"}
FAST = {"model": "qwen3.8-solo", "mode": "fast"}
# The keys of the job result's `references` the submit decides (the dry run reports them).
PLAN_KEYS = ("mode", "requested", "pool", "pool_truncated", "inherited", "criteria")


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    import main

    return TestClient(main.app)          # no `with`: no lifespan, no database


@pytest.fixture
def checked_in():
    previous = models_registry.use_registry(models_registry.load_registry())
    yield models_registry.get_registry()
    models_registry.use_registry(previous)


@pytest.fixture
def no_queue_limit(monkeypatch):
    """/assess's pre-check reads nothing (CLASSIFIER_QUEUE_LIMIT 0), so its refusals need no
    database; the dry run never asks the queue at all."""
    monkeypatch.setattr(queue_module.queue, "queue_limit", 0)


class _Store:
    """The reference store, stubbed — ``get`` by id, ``list`` for the auto pool — in
    ``api.assess``'s namespace, where /assess and the dry run both look it up."""

    def __init__(self, *refs: Reference):
        self.refs = {r.id: r for r in refs}

    async def get(self, ref_id):
        return self.refs.get(ref_id)

    async def list(self, **_):
        return list(self.refs.values()), len(self.refs)


def _entry(name: str, answer: dict, options: dict | None = None, *, verdict="PASS", score=9,
           key: str | None = None) -> dict:
    """A usable record entry: ``name`` recorded with ``options`` (a rating when unset) and the
    stored ``answer``."""
    criterion = {"name": name, "type": "llm", "options": dict(options or {})}
    if key is not None:
        criterion["key"] = key
    return {"usable": True, "guides": True, "region_source": "whole_page", "regions": [],
            "composite": "c.x.jpg", "input": criterion,
            "expected": {"answer": answer, "verdict": verdict, "score": score, "reason": None,
                         "reason_source": None, "source": "pipeline"}}


def _record(**entries) -> dict:
    return {"page": {}, "criteria": entries}


def _reference(rid: str, status: str = "ready", **entries) -> Reference:
    return Reference(id=rid, status=status, source_kind="document", created_at="",
                     updated_at="", title="t", record=_record(**entries) if entries else None)


RATING_9 = {"type": "rating", "score": 9}
YES = {"type": "label", "kind": "yesno", "label": "yes"}
R_A, R_B, R_C = "r0000000000a1", "r0000000000b2", "r0000000000c3"


def _references():
    """Two ready references and a pending one: A holds a rating and a yes / no example, B a
    second rating example of the same name, C is still being built."""
    return (
        _reference(R_A, **{HOUSE: _entry(HOUSE, RATING_9, {"hint": "presence"}),
                           METER: _entry(METER, YES, {"answer": YESNO})}),
        _reference(R_B, **{HOUSE: _entry(HOUSE, RATING_9, {"hint": "presence"})}),
        _reference(R_C, status="pending"),
    )


@pytest.fixture
def store(monkeypatch):
    stub = _Store(*_references())
    monkeypatch.setattr(assess_api, "reference_registry", stub)
    return stub


def _validate(client, body):
    return client.post(VALIDATE, json=body)


def _ok(client, body) -> dict:
    r = _validate(client, body)
    assert r.status_code == 200, r.text
    return r.json()


def _same_refusal(client, body, *, status=400) -> str:
    """/assess (with a document) and the dry run (without) refuse ``body`` alike: the same
    status, the same bytes. Returns the detail."""
    assessed = client.post("/assess", json={"documents": [TXT], **body})
    checked = _validate(client, body)
    assert assessed.status_code == status, assessed.text
    assert (checked.status_code, checked.content) == (assessed.status_code, assessed.content)
    return checked.json()["detail"]


def _as_the_job_echoes(body: dict) -> list:
    """``options_used`` per criterion as a job's result echoes it: the /assess request's
    criteria dumped into the payload, through JSON, re-validated by the worker."""
    request = AssessRequest.model_validate({"documents": [TXT], **body})
    return [json.loads(json.dumps(CriterionInput.model_validate(json.loads(json.dumps(
        c.model_dump()))).resolved_options())) for c in request.criteria]


def _plan_as_the_job_reports(body: dict, store: _Store) -> dict:
    """The submit-time keys of the job result's ``references`` for ``body`` on /assess: its
    request, resolved against ``store``, its plan summarised by ``JobReferences``."""
    request = AssessRequest.model_validate({"documents": [TXT], **body})
    resolved = asyncio.run(resolve_references(request, store))
    summary = JobReferences(plan=json.loads(json.dumps(resolved.plan))).summary()
    return json.loads(json.dumps({key: summary[key] for key in PLAN_KEYS}))


# ---------------------------------------------------------------------------
# Parity: every /assess refusal, byte for byte
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("criterion, fragment", REQUEST_400)
def test_every_answer_400_is_the_same_on_the_dry_run(client, checked_in, no_queue_limit,
                                                    criterion, fragment):
    detail = _same_refusal(client, {"criteria": [criterion]})
    assert detail.startswith("Invalid request: ") and fragment in detail, detail


@pytest.mark.parametrize("body, needle", STATIC_REFUSALS)
def test_every_static_reference_refusal_is_the_same_on_the_dry_run(client, checked_in,
                                                                   no_queue_limit, body, needle):
    assert needle in _same_refusal(client, body)


def _labels(*labels) -> dict:
    """A judged choice of ``labels`` (the first passes)."""
    return {"type": "label", "kind": "choice", "labels": list(labels),
            "pass": {"labels": [labels[0]]}}


PARITY_400 = [
    # The request: a request-level mode, the job model, the criteria list and its rules.
    ({"mode": "fast", "criteria": [{"name": "q"}]}, config.MODE_NOT_REQUEST_LEVEL),
    ({"model": "nope", "criteria": [{"name": "q"}]}, "model: unknown model 'nope'"),
    ({"criteria": []}, "criteria: List should have at least 1 item"),
    ({"criteria": "q"}, "criteria: Input should be a valid list"),
    ({"criteria": [{"name": "q", "mode": "fast"}]}, config.MODE_IN_OPTIONS),
    (
        {"criteria": [{"name": "x" * (vocabulary_settings.CRITERION_NAME_MAX_CHARS + 1)}]},
        "criteria.0.name"),
    ({"criteria": [{"name": "q", "colour": "red"}]}, "criteria.0.colour: Extra inputs"),
    ({"criteria": [{"name": "q"}, {"name": "q"}]}, "duplicate criterion name 'q'"),
    ({"criteria": [{"name": "q", "depends_on": "q"}]}, "depends on itself"),
    ({"criteria": [{"name": "q", "depends_on": "r"}]}, "which is not a criterion in this request"),
    ({"criteria": [{"name": "a", "depends_on": "b"}, {"name": "b", "depends_on": "a"}]},
     "dependency cycle"),
    ({"criteria": [{"name": "q", "type": "text", "options": {"match": "regex", "pattern": "("}}]},
     "options.pattern"),
    ({"criteria": [{"name": "q", "type": "text", "options": {"mode": "fast"}}]},
     config.MODE_REFUSED_BY_TYPE["text"]),
    ({"criteria": [{"name": "q", "options": {**FAST, "escalate_below": 70}}]},
     config.ESCALATE_BELOW_NEEDS_ADAPTIVE),
    # The model rules, on each criterion's effective model.
    ({"criteria": [{"name": "q", "options": {"mode": "fast"}}]},
     "and its model 'muse-glimmer' (the registry default) has no `fast` block"),
    ({"model": "muse-glimmer", "criteria": [{"name": "q", "options": {"mode": "adaptive"}}]},
     "and its model 'muse-glimmer' (the request's `model`) has no `fast` block"),
    ({"criteria": [{"name": "q", "options": {"boxes": {"mode": "fast"}}}]},
     "has options.boxes.mode 'fast', and its model 'muse-glimmer'"),
    ({"criteria": [{"name": "q", "options": {"model": "qwen3.5-4b", "boxes": True}}]},
     "which is text-only, so it cannot locate"),
    ({"model": "qwen3.5-4b", "criteria": [{"name": "has a roof", "type": "cv",
                                           "options": {"fallback": "llm"}}]},
     "(its llm fallback), which is text-only"),
    ({"model": "qwen3.5-4b", "references": "auto", "criteria": [
        {"name": "q", "options": {"reference": {}}}]}, "references \"auto\" selects examples"),
    ({"references": ["r000000000000"], "criteria": [
        {"name": "q", "options": {"model": "qwen2.5-vl", "reference": {}}}]},
     "takes 1 image per prompt"),
    # The readout schemes (llm.answers.readout_scheme / hits_scheme) on the effective model.
    ({"criteria": [{"name": "q", "options": {**FAST, "answer": _labels(
        "A", *[f"label {i}" for i in range(10)])}}]},
     "label 'A' is itself a readout letter on model 'qwen3.8-solo'"),
    ({"criteria": [{"name": "q", "options": {**FAST, "answer": _labels("A", "1", "two")}}]},
     "label '1' is itself a digit"),
    ({"criteria": [{"name": "q", "options": {**FAST, "answer": _labels(
        *[f"u{i}" for i in range(59)], "15")}}]}, "label '15' is a number the readout could take"),
    ({"criteria": [{"name": "q", "options": {"model": "qwen3.5-4b", "mode": "fast",
                                             "answer": {"type": "hits"}}}]},
     "which needs a model with fast.prefill"),
    # A guided hits count with an up_to combines by any / all only (HITS_UP_TO_REFERENCE_MEAN).
    ({"references": ["r000000000000"], "criteria": [{"name": "q", "options": {
        **FAST, "answer": {"type": "hits", "pass": {"min": 3}, "up_to": 3},
        "reference": {"combine": "mean"}}}]},
     "options.reference.combine: criterion 'q': up_to reads every count at up_to or more"),
    # The detector rule (DETECTOR_URL is empty here): /assess's step 3, which reads no document.
    ({"criteria": [{"name": "has bicycle", "type": "detector"}]},
     "need the open-vocabulary detector"),
    ({"criteria": [{"name": "has a roof", "type": "cv", "options": {"fallback": "detector"}}]},
     "need the open-vocabulary detector"),
]


@pytest.mark.parametrize("body, needle", PARITY_400)
def test_the_request_and_model_rules_are_the_same_on_the_dry_run(client, checked_in,
                                                                 no_queue_limit, body, needle):
    assert needle in _same_refusal(client, body)


def test_the_readout_refusals_are_the_scheme_functions(client, checked_in, no_queue_limit):
    """Each readout 400 above is the scheme function's own refusal, named by its reason."""
    spec = models_registry.get_registry().get("qwen3.8-solo")
    for answer, reason in [
        (_labels("A", *[f"label {i}" for i in range(10)]), "letter_collides"),
        (_labels("A", "1", "two"), "digit_collides"),
        (_labels(*[f"u{i}" for i in range(59)], "15"), "code_collides"),
    ]:
        resolved = CriterionInput.model_validate(
            {"name": "q", "options": {"answer": answer}}).resolved_options()["answer"]
        with pytest.raises(llm_answers.AnswerSchemeError) as info:
            llm_answers.readout_scheme(resolved, spec.fast)
        assert info.value.reason == reason
        detail = _same_refusal(client, {"criteria": [{"name": "q", "options": {**FAST,
                                                                                "answer": answer}}]})
        assert info.value.message("q", "qwen3.8-solo") in detail
    small = models_registry.get_registry().get("qwen3.5-4b")
    hits = CriterionInput.model_validate(
        {"name": "q", "options": {"answer": {"type": "hits"}}}).resolved_options()["answer"]
    with pytest.raises(llm_answers.HitsSchemeError) as info:
        llm_answers.hits_scheme(hits, small.fast)
    detail = _same_refusal(client, {"criteria": [{"name": "q", "options": {
        "model": "qwen3.5-4b", "mode": "fast", "answer": {"type": "hits"}}}]})
    assert (
        info.value.message("q", "qwen3.5-4b", models_registry.get_registry().prefill_ids())
        in detail)


@pytest.mark.parametrize("escalation, body, needle", [
    # The escalation model unavailable (its key unset): adaptive is refused, fast is not.
    ("keyed", {"criteria": [{"name": "x", "options": {"model": "quick", "mode": "adaptive"}}]},
     config.ADAPTIVE_ESCALATION_UNAVAILABLE.split("{")[0]),
    # A guided adaptive criterion's escalation model must carry an example too.
    ("reasonertext", {"references": ["r0123456789ab"], "criteria": [
        {"name": "x", "options": {"model": "quick", "mode": "adaptive", "reference": {}}}]},
     config.REFERENCE_ESCALATES_TO.format(name="x", model="reasonertext")),
    # A rating with its own pass block under adaptive needs its own threshold.
    ("reasoner", {"criteria": [{"name": "x", "options": {
        "model": "quick", "mode": "adaptive",
        "answer": {"type": "rating", "pass": {"min": 8}}}}]},
     "criterion 'x': mode 'adaptive' escalates when the readout's confidence is under a threshold"),
])
def test_the_escalation_rules_are_the_same_on_the_dry_run(client, no_queue_limit, escalation,
                                                         body, needle):
    previous = models_registry.use_registry(adaptive_registry(escalation, ADAPTIVE_REGISTRY))
    try:
        assert needle in _same_refusal(client, body)
        if escalation == "keyed":
            fast = {"criteria": [{"name": "x", "options": {"model": "quick", "mode": "fast"}}]}
            assert _ok(client, fast)["criteria"][0]["readout"]["kind"] == "digits"
    finally:
        models_registry.use_registry(previous)


def test_the_store_checked_refusals_are_the_same_on_the_dry_run(client, checked_in,
                                                                no_queue_limit, store,
                                                                monkeypatch):
    guided = {"name": HOUSE, "options": {"reference": {}}}
    detail = _same_refusal(client, {"criteria": [guided], "references": [R_A, "r00000000000f"]})
    assert detail == "unknown reference id(s): ['r00000000000f']"
    detail = _same_refusal(client, {"criteria": [guided], "references": [R_C]}, status=409)
    assert detail.startswith(f"reference(s) not ready: {R_C} is pending")
    # An explicit options.reference.criterion naming an example that does not fit (a yes / no
    # stored, a rating asked), and one that no listed reference has.
    detail = _same_refusal(client, {"criteria": [{"name": "q", "options": {
        "reference": {"criterion": METER}}}], "references": [R_A]})
    assert detail == config.REFERENCE_CRITERION_UNFIT.format(
        name="q", value=METER, reference_id=R_A, criterion=METER,
        why=config.REFERENCE_UNFIT_TYPE.format(theirs="a label yesno", ours="a rating"))
    assert "is not a usable criterion" in _same_refusal(client, {"criteria": [
        {"name": "q", "options": {"reference": {"criterion": "a chimney"}}}], "references": [R_A]})
    assert "needs `criteria`" in _same_refusal(client, {"references": "auto"})
    # The per-criterion cap, and an inheritance conflict (one name, two different criteria).
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(resolve_module, "REFERENCE_MAX_PER_CRITERION", 1)
        assert "CLASSIFIER_REFERENCE_MAX_PER_CRITERION" in _same_refusal(
            client, {"criteria": [guided], "references": [R_A, R_B]})
    conflict = _reference("r0000000000d4", **{HOUSE: _entry(HOUSE, RATING_9, {"hint": "quality"})})
    monkeypatch.setattr(assess_api, "reference_registry", _Store(*_references(), conflict))
    detail = _same_refusal(client, {"references": [R_A, "r0000000000d4"]})
    assert R_A in detail and "r0000000000d4" in detail and HOUSE in detail
    # An inherited criterion today's rules refuse — its options.model since removed from the
    # registry: the 400 naming the reference and the criterion on both routes, never a 500.
    retired = _reference("r0000000000e5", **{HOUSE: _entry(
        HOUSE, RATING_9, {"hint": "presence", "model": "qwen2.5-vl-retired"})})
    monkeypatch.setattr(assess_api, "reference_registry", _Store(*_references(), retired))
    detail = _same_refusal(client, {"references": ["r0000000000e5"]})
    assert detail.startswith(config.REFERENCE_INHERITED_INVALID.split("{error}")[0].format(
        reference_id="r0000000000e5", criterion=HOUSE))
    assert "unknown model 'qwen2.5-vl-retired'" in detail
    # With `criteria` sent, the same reference still guides: its stored answer is what fits.
    out = _ok(client, {"references": ["r0000000000e5"], "criteria": [guided]})
    assert [e["reference_id"] for e in out["references"]["criteria"][HOUSE]["examples"]] == [
        "r0000000000e5"]
    # A typed criterion stored on a one-image model (qwen2.5-vl) is valid alone; the rebuilt
    # request that gives it options.reference is not: the whole inherited-request 400
    # (config.REFERENCE_INHERITED_REQUEST_INVALID), the same bytes on both routes and as
    # test_references_assess pins it on /assess.
    one_image = _reference("r0000000000f6", **{METER: _entry(
        METER, YES, {"answer": YESNO, "model": "qwen2.5-vl"}, score=10)})
    monkeypatch.setattr(assess_api, "reference_registry", _Store(*_references(), one_image))
    assert _same_refusal(client, {"references": ["r0000000000f6"]}) == INHERITED_ONE_IMAGE_400


def test_both_request_models_share_every_rule():
    """Every validator is ``CriteriaRequest``'s (the same functions, in the same order) and the
    three shared fields are the same declarations — so a rule added to either request is on
    both. AssessRequest adds only its documents (``_documents_rule``, and ``inherited_fields``:
    what an inheriting rebuild keeps)."""
    base = CriteriaRequest.__pydantic_decorators__
    for model in (AssessRequest, AssessValidateRequest):
        decorators = model.__pydantic_decorators__
        for kind in ("model_validators", "field_validators"):
            ours, theirs = getattr(decorators, kind), getattr(base, kind)
            assert list(ours) == list(theirs), (model.__name__, kind)
            for name in ours:
                assert getattr(ours[name].func, "__func__", ours[name].func) is getattr(
                    theirs[name].func, "__func__", theirs[name].func), (model.__name__, name)
    assert list(AssessValidateRequest.model_fields) == ["criteria", "references", "model"]
    assert list(AssessRequest.model_fields) == ["documents", "document", "criteria",
                                                "references", "model"]
    for name in AssessValidateRequest.model_fields:
        ours = AssessValidateRequest.model_fields[name]
        theirs = AssessRequest.model_fields[name]
        assert repr(ours) == repr(theirs) and ours.default_factory is theirs.default_factory, name

    def own(model) -> list:
        return [n for n, v in vars(model).items()
                if inspect.isfunction(v) or isinstance(v, (classmethod, staticmethod, property))]

    assert own(AssessRequest) == ["_documents_rule", "inherited_fields"]
    assert own(AssessValidateRequest) == []
    assert AssessRequest.model_config == AssessValidateRequest.model_config


# ---------------------------------------------------------------------------
# The dry run's own refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key, value", [("documents", [TXT]), ("document", TXT),
                                        ("documents", None)])
def test_documents_are_an_unknown_key(client, checked_in, key, value):
    r = _validate(client, {key: value, "criteria": [{"name": "q"}]})
    assert r.status_code == 400
    assert r.json() == {"detail": f"Invalid request: {key}: Extra inputs are not permitted"}


def test_json_only(client, checked_in):
    r = client.post(VALIDATE, files={"file": ("a.txt", b"hello", "text/plain")},
                    data={"criteria": json.dumps([{"name": "q"}])})
    assert r.status_code == 415
    content_type = r.request.headers["content-type"].lower()
    assert r.json() == {"detail": config.VALIDATE_JSON_ONLY.format(content_type=content_type)}
    r = client.post(VALIDATE, content=b'{"criteria": [{"name": "q"}]}',
                    headers={"content-type": "text/plain"})
    assert r.status_code == 415
    # No Content-Type is read as JSON, as on /assess.
    r = client.post(VALIDATE, content=b'{"criteria": [{"name": "q"}]}', headers={"content-type": ""})
    assert r.status_code == 200, r.text


def test_a_body_that_is_not_an_object(client, checked_in, no_queue_limit):
    for body in ([], "q", 1):
        r = _validate(client, body)
        assert r.status_code == 400
        assert r.json() == {"detail": config.VALIDATE_BODY_NOT_OBJECT}
    # Not JSON at all: /assess's own sentence, from the same function.
    assessed = client.post("/assess", content=b"{", headers={"content-type": "application/json"})
    checked = client.post(VALIDATE, content=b"{", headers={"content-type": "application/json"})
    assert checked.status_code == assessed.status_code == 400
    assert checked.content == assessed.content
    assert checked.json()["detail"].startswith("Request body is not valid JSON: ")


def test_assess_still_checks_its_documents_first(client, checked_in, no_queue_limit):
    """The documents rule (AssessRequest's ``_documents_rule``) runs where it always ran — the
    first after-validator — so a request with no document and a duplicate name is still the
    "no document" 400 on /assess; the dry run has no documents and names the duplicate."""
    body = {"criteria": [{"name": "q"}, {"name": "q"}]}
    r = client.post("/assess", json=body)
    assert r.status_code == 400
    assert r.json()["detail"] == ("Invalid request: no document: send 'documents' (a list of "
                                  "{type, data}) or 'document'")
    r = client.post("/assess", json={"documents": [TXT], "document": TXT, **body})
    assert "not both" in r.json()["detail"]
    r = _validate(client, body)
    assert r.json() == {"detail": "Invalid request: duplicate criterion name 'q'; names must "
                                  "be unique"}


# ---------------------------------------------------------------------------
# The 200: what /assess would run
# ---------------------------------------------------------------------------


def _choice(labels, pass_=None) -> dict:
    out = {"type": "label", "kind": "choice", "labels": labels}
    if pass_ is not None:
        out["pass"] = {"labels": pass_}
    return out


MANY = [f"utility {i}" for i in range(60)]
TWENTY = [f"level {i}" for i in range(20)]
# (criterion, its effective model, the readout it reads).
SHAPES = [
    ({"name": "reasoned rating"}, "muse-glimmer", None),
    ({"name": "fast rating", "options": FAST},
     "qwen3.8-solo", {"kind": "digits", "symbols": list("0123456789")}),
    ({"name": "adaptive rating", "options": {**FAST, "mode": "adaptive"}},
     "qwen3.8-solo", {"kind": "digits", "symbols": list("0123456789")}),
    ({"name": "fast yesno", "options": {**FAST, "answer": YESNO}},
     "qwen3.8-solo", {"kind": "letters", "symbols": ["A", "B"]}),
    ({"name": "adaptive debiased yesno", "options": {**FAST, "mode": "adaptive",
                                                     "answer": {**YESNO, "debias": True}}},
     "qwen3.8-solo", {"kind": "letters", "symbols": ["A", "B"]}),
    ({"name": "fast choice", "options": {**FAST, "answer": _choice(
        ["PG&E", "SCE", "SDG&E", "other"], ["PG&E"])}},
     "qwen3.8-solo", {"kind": "letters", "symbols": ["A", "B", "C", "D"]}),
    ({"name": "a label is a readout letter", "score": False,
      "options": {**FAST, "answer": _choice(["A", "B", "C"])}},
     "qwen3.8-solo", {"kind": "digits", "symbols": ["0", "1", "2"]}),
    ({"name": "codes above label_cap", "options": {**FAST, "answer": _choice(MANY, ["utility 0"])}},
     "qwen3.8-solo", {"kind": "codes", "symbols": [str(10 + i) for i in range(60)],
                      "code_lo": 10, "code_hi": 69}),
    ({"name": "codes on a small top_logprobs", "options": {
        "model": "qwen3.5-4b", "mode": "fast",
        "answer": {"type": "label", "kind": "levels", "levels": TWENTY,
                   "pass": {"labels": ["level 19"]}}}},
     "qwen3.5-4b", {"kind": "codes", "symbols": [str(10 + i) for i in range(20)],
                    "code_lo": 10, "code_hi": 29}),
    ({"name": "fast hits", "options": {**FAST, "answer": {"type": "hits"}}},
     "qwen3.8-solo", {"kind": "number", "cap": None, "need": None}),
    ({"name": "adaptive hits up_to", "options": {**FAST, "mode": "adaptive",
                                                 "answer": {"type": "hits", "up_to": 5}}},
     "qwen3.8-solo", {"kind": "number", "cap": 5, "need": 5}),
    ({"name": "hits one digit", "options": {"model": "qwen3.5-4b", "mode": "fast",
                                            "answer": {"type": "hits", "up_to": 9}}},
     "qwen3.5-4b", {"kind": "digit", "cap": 9, "need": 9}),
    ({"name": "fast value", "options": {**FAST, "answer": {"type": "value", "format": "number"}}},
     "qwen3.8-solo", {"kind": "written", "max_tokens": config.VALUE_FAST_MAX_TOKENS}),
    ({"name": "adaptive value", "options": {**FAST, "mode": "adaptive",
                                            "answer": {"type": "value", "format": "date"}}},
     "qwen3.8-solo", {"kind": "written", "max_tokens": config.VALUE_FAST_MAX_TOKENS}),
    ({"name": "reasoned hits", "options": {"answer": {"type": "hits"}}}, "muse-glimmer", None),
    ({"name": "reasoned label", "options": {"answer": YESNO}}, "muse-glimmer", None),
    ({"name": "reasoned value", "options": {"answer": {"type": "value"}}}, "muse-glimmer", None),
    # The fast BOX loop is not the scoring's readout: the criterion is scored reasoned.
    ({"name": "a fast box loop", "options": {"model": "qwen3.8-solo", "hint": "presence",
                                             "boxes": {"mode": "fast"}}}, "qwen3.8-solo", None),
    # No model answers these.
    ({"name": "Net 30", "type": "text"}, None, None),
    ({"name": "sharpness", "type": "cv"}, None, None),
    # A cv name with no OpenCV detector: its llm fallback, reasoned.
    ({"name": "has a roof", "type": "cv", "options": {"fallback": "llm"}}, "muse-glimmer", None),
]


def test_each_answer_type_and_mode(client, checked_in):
    body = {"criteria": [c for c, _, _ in SHAPES]}
    out = _ok(client, body)
    assert out["model"] == "muse-glimmer" and out["references"] is None
    assert [c["name"] for c in out["criteria"]] == [c["name"] for c, _, _ in SHAPES]
    for (criterion, model, readout), got in zip(SHAPES, out["criteria"]):
        assert set(got) == {"name", "model", "options_used", "readout"}
        assert (got["model"], got["readout"]) == (model, readout), criterion["name"]
    # options_used is exactly what the job's result echoes.
    assert [c["options_used"] for c in out["criteria"]] == _as_the_job_echoes(body)


def test_the_readouts_are_the_runs_scheme_functions(client, checked_in):
    """Every readout comes from the function the run calls on the same entry."""
    out = _ok(client, {"criteria": [c for c, _, _ in SHAPES]})
    registry = models_registry.get_registry()
    for criterion, got in zip((CriterionInput.model_validate(c) for c, _, _ in SHAPES),
                              out["criteria"]):
        if got["readout"] is None:
            assert not criterion.reads_out() or not criterion.answered_by_model()
            continue
        fast = registry.get(got["model"]).fast
        answer = criterion.resolved_options()["answer"]
        if answer["type"] == "label":
            scheme = llm_answers.readout_scheme(answer, fast)
            assert got["readout"]["kind"] == scheme.kind
            assert got["readout"]["symbols"] == list(scheme.symbols)
            assert got["readout"].get("code_lo") == scheme.code_lo
        elif answer["type"] == "hits":
            scheme = llm_answers.hits_scheme(answer, fast)
            assert got["readout"] == {"kind": scheme.kind, "cap": scheme.cap, "need": scheme.need}
        elif answer["type"] == "rating":
            assert got["readout"]["symbols"] == list(scoring_settings.FAST_DIGITS)


def test_the_request_model_and_omitted_criteria(client, checked_in):
    out = _ok(client, {"model": "qwen3.8-solo", "criteria": [
        {"name": "q"}, {"name": "r", "options": {"model": "muse-glimmer"}}]})
    assert out["model"] == "qwen3.8-solo"
    assert [c["model"] for c in out["criteria"]] == ["qwen3.8-solo", "muse-glimmer"]
    # Omitted, as on /assess: the four default quality criteria.
    out = _ok(client, {})
    assert [c["name"] for c in out["criteria"]] == [c["name"] for c in config.DEFAULT_CRITERIA]
    assert [c["options_used"] for c in out["criteria"]] == _as_the_job_echoes({})


def test_explicit_references(client, checked_in, store):
    body = {"references": [R_A, R_B], "criteria": [
        {"name": HOUSE, "options": {"reference": {}}},
        # A rating guided by name: A's stored yes / no does not fit — skipped, with why.
        {"name": METER, "options": {"reference": {"combine": "all"}}},
        {"name": "unguided", "options": {"hint": "presence"}},
    ]}
    out = _ok(client, body)
    references = out["references"]
    assert references == _plan_as_the_job_reports(body, store)
    assert references["mode"] == "explicit" and references["requested"] == [R_A, R_B]
    assert references["pool"] is None and references["inherited"] is False
    house, meter = references["criteria"][HOUSE], references["criteria"][METER]
    assert list(references["criteria"]) == [HOUSE, METER]
    assert (house["matched"], house["matched_by"], house["combine"]) == (HOUSE, "name", "any")
    assert [(e["reference_id"], e["criterion"], e["polarity"]) for e in house["examples"]] == [
        (R_A, HOUSE, "pass"), (R_B, HOUSE, "pass")]
    assert house["examples"][0]["expected"]["answer"] == RATING_9 and house["skipped"] == []
    assert meter["combine"] == "all" and meter["examples"] == []
    assert meter["skipped"] == [{"reference_id": R_A, "criterion": METER, "why":
                                 config.REFERENCE_UNFIT_TYPE.format(theirs="a label yesno",
                                                                    ours="a rating")}]
    # Guided criteria carry options_used.reference; the unguided one none.
    assert [("reference" in c["options_used"]) for c in out["criteria"]] == [True, True, False]
    assert [c["options_used"] for c in out["criteria"]] == _as_the_job_echoes(body)
    # Asked as a yes / no, the stored yes / no fits.
    body["criteria"][1]["options"]["answer"] = YESNO
    meter = _ok(client, body)["references"]["criteria"][METER]
    assert [e["criterion"] for e in meter["examples"]] == [METER] and meter["skipped"] == []


def test_each_example_is_reported_as_its_criterion_is_shown_it(client, checked_in, store):
    """The plan's examples are re-judged at submit under the REQUEST criterion's pass block
    (``references.resolve._examples_for``) — the dry run and the job's ``references`` report the
    side and verdict the worker's guide shows (decision 4), never the stored ones: a stored 9
    under a stricter band is MARGINAL; a stored "yes" under pass ["no"] is FAIL, its score with
    it (a typed answer's score follows its verdict)."""
    body = {"references": [R_A], "criteria": [
        {"name": HOUSE, "options": {"answer": {"type": "rating", "pass": {
            "min": 10, "marginal_min": 4}}, "reference": {}}},
        {"name": METER, "options": {"answer": {**YESNO, "pass": {"labels": ["no"]}},
                                    "reference": {}}},
    ]}
    references = _ok(client, body)["references"]
    assert references == _plan_as_the_job_reports(body, store)
    shown = {name: [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
                    for e in entry["examples"]]
             for name, entry in references["criteria"].items()}
    assert shown == {HOUSE: [("marginal", "MARGINAL", 9)], METER: [("fail", "FAIL", 1)]}
    # What the worker's guide shows each criterion, example for example.
    request = AssessRequest.model_validate({"documents": [TXT], **body})
    plan = asyncio.run(resolve_references(request, store)).plan
    job = JobReferences(plan=json.loads(json.dumps(plan)))
    for c in request.criteria:
        guided = [(e["polarity"], e["expected"]) for e in job.guide(c).examples]
        assert guided == [(e["polarity"], e["expected"])
                          for e in references["criteria"][c.name]["examples"]], c.name


def test_inherited_criteria(client, checked_in, store):
    """``criteria`` omitted with explicit ids: the references' criteria, merged by name, each
    the model answers guided — what /assess would run."""
    out = _ok(client, {"references": [R_A]})
    assert [c["name"] for c in out["criteria"]] == [HOUSE, METER]
    assert out["references"]["inherited"] is True
    assert out["references"] == _plan_as_the_job_reports({"references": [R_A]}, store)
    house, meter = out["criteria"]
    assert house["options_used"]["reference"]["combine"] == "any"
    assert meter["options_used"]["answer"]["kind"] == "yesno"
    # The inherited request's options_used are the job's: the same inheritance, the same echo.
    request = asyncio.run(resolve_references(AssessRequest.model_validate(
        {"documents": [TXT], "references": [R_A]}), store)).request
    assert [c["options_used"] for c in out["criteria"]] == [
        json.loads(json.dumps(c.resolved_options())) for c in request.criteria]


def test_auto_references(client, checked_in, store):
    body = {"references": {"auto": True}, "criteria": [
        {"name": HOUSE, "options": {"reference": {}}},
        {"name": METER, "options": {"reference": {}}},
    ]}
    out = _ok(client, body)
    references = out["references"]
    assert references == _plan_as_the_job_reports(body, store)
    assert references["mode"] == "auto"
    assert references["requested"] == {"auto": True, "tags": [], "tags_match": "any"}
    assert references["pool"] == [R_A, R_B] and references["pool_truncated"] is False
    # Examples are picked per page at run time; the unfit pool example is skipped already.
    assert references["criteria"][HOUSE]["examples"] == []
    assert [s["reference_id"] for s in references["criteria"][METER]["skipped"]] == [R_A]


# ---------------------------------------------------------------------------
# No job, no queue slot, no model call, no fetch
# ---------------------------------------------------------------------------


def test_no_job_no_queue_no_model_call(client, checked_in, store, monkeypatch):
    def refuse(what):
        async def call(*args, **kwargs):
            raise AssertionError(f"the dry run called {what}")
        return call

    monkeypatch.setattr(queue_module.queue, "check_room", refuse("queue.check_room"))
    monkeypatch.setattr(queue_module.queue, "admit", refuse("queue.admit"))
    monkeypatch.setattr(queue_module.queue, "enqueue", refuse("queue.enqueue"))
    monkeypatch.setattr(queue_module.jobs_registry, "register", refuse("jobs_registry.register"))
    monkeypatch.setattr(transport, "_send", refuse("the model"))
    monkeypatch.setattr(intake, "load_input_bytes", refuse("a document fetch"))
    body = {"references": [R_A], "criteria": [
        {"name": HOUSE, "options": {"reference": {}}},
        *[c for c, _, _ in SHAPES],
    ]}
    assert len(_ok(client, body)["criteria"]) == len(SHAPES) + 1
    assert _ok(client, {"references": {"auto": True}, "criteria": [
        {"name": HOUSE, "options": {"reference": {}}}]})["references"]["mode"] == "auto"
    # /assess, for contrast, asks the queue first.
    with pytest.raises(AssertionError, match="queue.check_room"):
        client.post("/assess", json={"documents": [TXT], "criteria": [{"name": "q"}]})


# ---------------------------------------------------------------------------
# With Postgres: the real store, a full queue, a real job
# ---------------------------------------------------------------------------


def _store_reference(rid: str, record: dict | None) -> None:
    """A reference in the real store: pending, or — with ``record`` — ready."""
    from references.store import reference_registry

    async def write():
        await reference_registry.init()
        await reference_registry.create(rid, source_kind="document", job_id=None)
        if record is not None:
            assert await reference_registry.finish(rid, record)

    asyncio.run(write())


def _drop_reference(rid: str) -> None:
    from references.store import reference_registry

    asyncio.run(reference_registry.delete(rid))


@pytest.mark.postgres
def test_the_real_reference_store(client, checked_in, no_queue_limit):
    from references.model import new_reference_id
    from references.store import reference_registry

    ready, pending = new_reference_id(), new_reference_id()
    _store_reference(ready, _record(**{HOUSE: _entry(HOUSE, RATING_9, {"hint": "presence"}),
                                       METER: _entry(METER, YES, {"answer": YESNO})}))
    _store_reference(pending, None)
    try:
        guided = {"name": HOUSE, "options": {"reference": {}}}
        assert _same_refusal(client, {"criteria": [guided], "references": [
            ready, "r00000000000f"]}) == "unknown reference id(s): ['r00000000000f']"
        assert f"{pending} is pending" in _same_refusal(
            client, {"criteria": [guided], "references": [pending]}, status=409)
        assert _same_refusal(client, {"criteria": [{"name": "q", "options": {
            "reference": {"criterion": METER}}}], "references": [ready]}).startswith(
            "criterion 'q': options.reference.criterion")
        body = {"references": [ready], "criteria": [guided, {"name": METER, "options": {
            "reference": {}}}]}
        out = _ok(client, body)
        assert out["references"] == _plan_as_the_job_reports(body, reference_registry)
        assert [e["reference_id"] for e in out["references"]["criteria"][HOUSE]["examples"]] == [
            ready]
        assert [s["reference_id"] for s in out["references"]["criteria"][METER]["skipped"]] == [
            ready]
    finally:
        _drop_reference(ready)
        _drop_reference(pending)


@pytest.mark.postgres
def test_a_full_queue_does_not_refuse_the_dry_run(need_postgres, monkeypatch):
    """CLASSIFIER_QUEUE_LIMIT reached: /assess is a 429, the dry run a 200 — no row written,
    the open count and the refusal counter unchanged by it."""
    from test_queue_limit import _accepted_id, _open, _rejected, _rows, _running_app, _submit

    with _running_app(monkeypatch, limit=1) as (app_client, gate):
        _accepted_id(_submit(app_client))
        gate.wait_started(1)
        assert _submit(app_client).status_code == 429
        rows, rejected = _rows(), _rejected("assess")
        for body in ({"criteria": [{"name": "q", "options": FAST}]}, {},
                     {"criteria": [{"name": "Notice to Owner", "type": "text"}]}):
            r = app_client.post(VALIDATE, json=body)
            assert r.status_code == 200, r.text
        assert app_client.post(VALIDATE, json={"criteria": []}).status_code == 400
        assert (_rows(), _rejected("assess"), _open()) == (rows, rejected, 1)


@pytest.mark.postgres
def test_a_real_job_echoes_what_the_dry_run_said(need_postgres, monkeypatch):
    """End to end on the real queue and store: a reference built by its creation job, then the
    same body through the dry run and through /assess — the job's ``request.model``, every
    criterion's ``options_used`` and the ``references`` keys the submit decides are the dry
    run's; the same for inherited criteria."""
    from fastapi.testclient import TestClient

    import main
    from test_references_assess import FakeModel, _assess, _guided, _reference

    with TestClient(main.app) as app_client:
        rid = _reference(app_client)
        monkeypatch.setattr(transport, "_send", FakeModel())
        try:
            for body in (
                {"references": [rid], "criteria": [
                    _guided(), {"name": "is a dwelling", "options": {"reference": {
                        "criterion": HOUSE}}},
                    {"name": "sharpness", "type": "cv"},
                    {"name": "unguided", "options": {"hint": "presence"}}]},
                {"references": [rid]},
            ):
                checked = app_client.post(VALIDATE, json=body)
                assert checked.status_code == 200, checked.text
                checked = checked.json()
                result = _assess(app_client, body)["result"]
                entries = result["assessment"]["per_criterion_scores"]
                assert checked["model"] == result["request"]["model"]
                assert [c["name"] for c in checked["criteria"]] == list(entries)
                assert [c["options_used"] for c in checked["criteria"]] == [
                    e["options_used"] for e in entries.values()]
                assert checked["references"] == {k: result["references"][k] for k in PLAN_KEYS}
        finally:
            monkeypatch.undo()
            assert app_client.delete(f"/references/{rid}").status_code == 204
