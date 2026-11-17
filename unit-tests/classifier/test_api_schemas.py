"""``classifier.schemas.json`` against the code (root ``CLAUDE.md`` § Postman
collections; the file-wide checks -- coverage, valid schemas, every
collection body, the rendered copies -- are ``unit-tests/apidocs``).

(a) **The generated schemas are current**: the JSON request models
    (``api.schemas.AssessRequest``, ``api.reference_schemas.ReferenceRequest``
    / ``ReferencePatch``), ``CriterionInput`` (the result's
    ``request.criteria``), the jobs models (``common.jobs.model``), each
    criterion type's ``detail`` from its ``ResultSpec`` -- the full shape, the
    stable-keys shape a ``mean`` aggregate keeps, and the selector between
    them, which tells them apart by the keys only a whole detail carries
    (:func:`detail_selectors`; ``result_shape.whole_only_keys``, which
    ``test_result_specs.py``'s own check shares) -- and each OpenCV
    detector's ``measurements`` from its ``DetectorSpec`` (with
    ``cv_measurements``, which checks a cv ``detail``'s measurements against
    its own ``detector``). ``API_SCHEMAS_UPDATE=1`` rewrites them and
    re-renders the copies::

        API_SCHEMAS_UPDATE=1 UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \\
            python -m pytest unit-tests/classifier/test_api_schemas.py -q -p no:cacheprovider

(b) **Real output validates**, with no Postgres, no model and no detector:

    * the introspection routes (``main.app``, its lifespan -- the database --
      never run): /health, /models, /criterion-types, /hints, /answer-types,
      /cv-detectors, /document-kinds;
    * ``analysis.analyze_document`` with a job id (so the artifact
      directory is written, as every API job's is) and a scripted model,
      against ``assess_result`` -- every type, scored / unscored, an
      aggregate under every rule, ``mean`` across documents, document-scope
      text, dependencies, the box loop (one and several items), a guided
      (references) run, measured confidence, a fast readout (``options.mode:
      "fast"``, alone and under ``mean``), an adaptive one (stood, escalated,
      under ``mean``), a failed model, a cv criterion on a text document;
    * every aggregate rule pairing (pages x documents, and a document-scope
      text criterion's documents rule), scored and ``score: false``, for
      every type, over two documents of two pages each -- the detail shape
      depends on both levels' rules and on ``score``, not on the top-level
      rule alone -- and, per type, real details changed into a shape the
      producer never emits there (a key added or dropped, the wrong rule,
      the wrong entry), each of which must fail;
    * the four artifact routes (``api.artifacts.build_artifacts_router`` over
      a registry stub that returns the job): the manifest, scoped and not,
      every file kind, the zip, the DELETE and its 404 / 410 afterwards.

    A status with no entry must be the generic ``{"detail": "<str>"}``. The
    routes behind Postgres (``/assess``, ``/jobs``, ``/references``,
    ``/usage``, progress) are hand-written from the code and checked by
    ``unit-tests/apidocs`` only; the last test checks that everything else
    declared was produced here.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import pathlib
import types
import uuid
from dataclasses import replace
from typing import Any, Dict

import cv2
import numpy as np
import pytest

from common.apidocs import generate, postman, render, schemas

from result_shape import ENTRY_KEYS, whole_only_keys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVICE_DIR = ROOT / "ai" / "classifier"
SCHEMAS_PATH = SERVICE_DIR / "classifier.schemas.json"
DOCS = pathlib.Path(__file__).resolve().parent / "documents"
PREFIX = "/v1/classifier"           # the LiteLLM pass-through the collection calls through

GENERIC_ERROR = {"type": "object", "additionalProperties": False, "required": ["detail"],
                 "properties": {"detail": {"type": "string"}}}

SEEN: set = set()
RAN: set = set()
PRODUCERS = {"introspection", "results", "artifacts"}
# Declared but only answerable with the database behind them (checked by
# unit-tests/apidocs against the collection, not by a real response here).
NEEDS_POSTGRES = {
    ("POST /v1/classifier/assess", "202"),
    ("GET /v1/classifier/jobs", "200"),
    ("GET /v1/classifier/jobs/:jobId", "200"),
    ("GET /v1/classifier/jobs/:jobId/progress", "200"),
    ("POST /v1/classifier/jobs/:jobId/cancel", "200"),
    ("DELETE /v1/classifier/jobs/:jobId", "204"),
    ("POST /v1/classifier/references", "202"),
    ("GET /v1/classifier/references", "200"),
    ("GET /v1/classifier/references/:referenceId", "200"),
    ("GET /v1/classifier/references/:referenceId/files/:referenceFile", "200"),
    ("PATCH /v1/classifier/references/:referenceId", "200"),
    ("DELETE /v1/classifier/references/:referenceId", "204"),
    ("GET /v1/classifier/jobs/:jobId/usage", "200"),
    ("GET /v1/classifier/usage", "200"),
}


@pytest.fixture(scope="module")
def schema_file():
    return schemas.load_schemas(SCHEMAS_PATH)


# -- (a) the generated schemas ---------------------------------------------------------------


# A type whose `detail` carries more than its ResultSpec types: cv's
# `measurements` are its own detector's (`cv_measurements`, generated below).
DETAIL_CHECKS = {"cv": [{"$ref": "#/$defs/cv_measurements"}]}


def detail_selectors(type_: str, spec, source: str) -> Dict[tuple, Any]:
    """``<type>_whole_detail`` (the full shape, or null) and ``<type>_detail``
    (the selector the criterion entry applies). The shape is told from the
    detail's OWN keys, not from its rule -- an unjudged (``score: false``)
    aggregate keeps a member's whole detail under every rule, ``mean``
    included, and a documents-level any / worst / all keeps the chosen
    document's answer whole, a pages-level ``mean`` in the stable-keys shape
    (analysis.aggregate.aggregate_level). Each shape's ``aggregate`` block is
    checked against the rules that can make it (the hand-written
    ``whole_detail_aggregate`` / ``mean_detail_aggregate``); what needs the
    entry's ``scored`` / ``aggregate_used`` is in ``criterion_entry``
    (``whole_detail_entry``, ``scored_mean_entry``)."""
    whole_only = whole_only_keys(spec)
    assert whole_only, (f"{type_}: every required detail key is kept by `mean`, so its two "
                        "detail shapes cannot be told apart by their keys")
    checks = {"allOf": DETAIL_CHECKS[type_]} if type_ in DETAIL_CHECKS else {}
    named = " or ".join(f"`{key}`" for key in whole_only)
    whole = {
        "$comment": generate.generated_comment(source),
        "description": (f"The `detail` of a criterion answered by `{type_}`, in the full shape "
                        f"(`detail_{type_}`) -- a unit's own, a member's kept whole by an aggregate "
                        "(any / worst / all; every rule under `score: false`) or a scored text `sum`'s "
                        "record -- or null (skipped, errored)"),
        "anyOf": [
            {"type": "null"},
            {"$ref": f"#/$defs/detail_{type_}",
             "properties": {"aggregate": {"$ref": "#/$defs/whole_detail_aggregate"}}, **checks},
        ],
    }
    selector = {
        "$comment": generate.generated_comment(source),
        "description": (f"The `detail` of a criterion answered by `{type_}`, or null, in the shape its "
                        f"own keys show: with an `aggregate` block and without {named} (which only a "
                        f"whole detail carries), the stable-keys shape (`detail_{type_}_mean`); "
                        f"otherwise the full shape (`{type_}_whole_detail`, null included)"),
        "if": {"required": ["aggregate"],
               "not": {"anyOf": [{"required": [key]} for key in whole_only]}},
        "then": {"$ref": f"#/$defs/detail_{type_}_mean",
                 "properties": {"aggregate": {"$ref": "#/$defs/mean_detail_aggregate"}}, **checks},
        "else": {"$ref": f"#/$defs/{type_}_whole_detail"},
    }
    return {("$defs", f"{type_}_detail"): selector, ("$defs", f"{type_}_whole_detail"): whole}


def generated_schemas() -> Dict[tuple, Any]:
    from analysis.result_specs import AGGREGATE_FIELD, specs
    from api.reference_schemas import ReferencePatch, ReferenceRequest
    from api.schemas import AssessRequest, CriterionInput
    from common.jobs.model import JobBase, JobsListResponse
    from cv import REGISTRY
    from cv.result import spec_of

    out: Dict[tuple, Any] = {
        # The JSON spelling of the two endpoints that also take multipart (their
        # request is a list; the JSON item references these).
        ("$defs", "assess_request"): generate.from_pydantic(AssessRequest),
        ("$defs", "reference_request"): generate.from_pydantic(ReferenceRequest),
        ("endpoints", f"PATCH {PREFIX}/references/:referenceId", "request", "schema"):
            generate.from_pydantic(ReferencePatch),
        ("$defs", "criterion_input"): generate.from_pydantic(CriterionInput, mode="serialization"),
        ("$defs", "job_base"): generate.from_pydantic(JobBase, mode="serialization"),
        ("$defs", "jobs_list_response"): generate.from_pydantic(JobsListResponse, mode="serialization"),
    }
    for type_, spec in sorted(specs().items()):
        source = f"analysis.result_specs.specs()[{type_!r}]"
        out[("$defs", f"detail_{type_}")] = generate.from_result_spec(spec, source=source)
        # What a `mean` aggregate keeps: the stable keys, metric, value and the
        # aggregate block (then always there), and the rebuilt keys (rebuilt from
        # every member under every rule) -- analysis.result_specs.aggregated_detail.
        kept = {key: (replace(f, when=None) if f is AGGREGATE_FIELD else f)
                for key, f in spec.fields.items()
                if f.stable or f.rebuild is not None or key in ("metric", "value", "aggregate")}
        mean = generate.from_result_spec(types.SimpleNamespace(type=spec.type, fields=kept),
                                         source=f"{source}, the stable keys a `mean` keeps")
        rebuilt = ", the rebuilt keys (from every member)" if spec.rebuilt() else ""
        mean["description"] = (f"`detail` of a `{type_}` criterion aggregated by a scored `mean` (and kept "
                               "whole by a documents-level any / worst / all that chose a document whose "
                               f"pages it aggregated): only the stable keys{rebuilt}, `metric`, `value` "
                               "(the members' mean) and `aggregate`")
        out[("$defs", f"detail_{type_}_mean")] = mean
        out.update(detail_selectors(type_, spec, source))
    # detail.answer (a typed options.answer), which the llm detail's `answer`
    # references (FieldSpec.ref): declared field by field beside its producers
    # (llm.answers.ANSWER_DETAIL), wrapped as FieldSpecs in analysis.llm_eval.
    from analysis.llm_eval import ANSWER_DETAIL_FIELDS
    out[("$defs", "answer_detail")] = {
        "$comment": generate.generated_comment("analysis.llm_eval.ANSWER_DETAIL_FIELDS"),
        **generate.fields_object(
            ANSWER_DETAIL_FIELDS,
            description=("`detail.answer` -- a typed answer (options.answer yesno / choice / levels): "
                         "the label, its probabilities and how it was read (a readout) or stated "
                         "(a reasoned call); an aggregate's is rebuilt from all its members"),
        ),
    }
    functions = {fn.__name__: fn for fn in REGISTRY.values()}
    cases = {}
    for name, fn in sorted(functions.items()):
        spec = spec_of(fn)
        if spec is None:
            continue
        out[("$defs", f"measurements_{name}")] = generate.from_detector_spec(
            spec, source=f"{fn.__module__}.{name}")
        cases[name] = f"#/$defs/measurements_{name}"
    out[("$defs", "cv_measurements")] = generate.by_discriminator(
        "detector", "measurements", cases, source="cv.REGISTRY",
        description="A cv `detail`'s `measurements` are its own detector's (GET /cv-detectors).")
    return out


def test_generated_schemas_are_current():
    data = json.loads(postman.read_text(SCHEMAS_PATH))
    changed = generate.apply_generated(data, generated_schemas())
    if changed and os.environ.get("API_SCHEMAS_UPDATE") == "1":
        schemas.dump_schemas(data, SCHEMAS_PATH)
        render.render_service(SCHEMAS_PATH)
        changed = []
    assert changed == [], (f"{SCHEMAS_PATH.name} is stale at {changed}: rerun this test with "
                           "API_SCHEMAS_UPDATE=1 (it rewrites them and re-renders the copies)")


def test_the_entry_schema_declares_exactly_the_entry_keys(schema_file):
    entry = schema_file.defs["criterion_entry"]
    assert set(entry["properties"]) == ENTRY_KEYS
    assert set(entry["required"]) == ENTRY_KEYS


# -- checking -------------------------------------------------------------------------------------


def check(schema_file, method: str, path: str, response) -> Any:
    key = f"{method} {PREFIX}{path}"
    endpoint = schema_file.endpoints[key]
    status = str(response.status_code)
    spec = endpoint.responses().get(status)
    if spec is None:
        assert response.status_code >= 400, f"{key}: {status} has no entry in {SCHEMAS_PATH.name}"
        errors = schemas.validate(GENERIC_ERROR, response.json())
        assert errors == [], f"{key}: {status} is not the generic error body: {errors}"
        return response.json()
    SEEN.add((key, status))
    if spec.content_type is None:
        assert response.content == b"", key
        return None
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if spec.content_type != "*/*":
        assert media == spec.content_type, (key, status, media)
    if spec.schema is None:
        return response.content
    body = response.json()
    errors = schemas.validate(endpoint.standalone(spec.schema), body)
    assert errors == [], f"{key} {status}: {errors}"
    return body


def check_result(schema_file, result: dict) -> dict:
    schema = schemas.standalone({"$ref": "#/$defs/assess_result"}, schema_file.defs)
    errors = schemas.validate(schema, result)
    assert errors == [], errors
    return result


# -- (b) introspection ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def app_client():
    from fastapi.testclient import TestClient

    import main

    return TestClient(main.app)          # no `with`: the lifespan opens the database


def test_introspection(schema_file, app_client, monkeypatch):
    from detector import client as detector_client

    check(schema_file, "GET", "/health", app_client.get("/health"))
    models = check(schema_file, "GET", "/models", app_client.get("/models"))
    assert models["default"] in {m["id"] for m in models["models"]}
    types_ = check(schema_file, "GET", "/criterion-types", app_client.get("/criterion-types"))
    assert types_["types"]["llm"]["result"]["fields"]["value"]["nullable"] is True
    check(schema_file, "GET", "/hints", app_client.get("/hints"))
    # GET /answer-types: every @answer_spec, and detail.answer's declared keys.
    from llm.answers import ANSWER_DETAIL, answer_specs
    answer_types = check(schema_file, "GET", "/answer-types", app_client.get("/answer-types"))
    assert answer_types["types"] == {t: json.loads(json.dumps(s.as_dict()))
                                     for t, s in answer_specs().items()}
    assert answer_types["result"]["fields"] == {k: f.as_dict() for k, f in ANSWER_DETAIL.items()}
    assert types_["answer"]["catalog"] == "GET /answer-types"
    check(schema_file, "GET", "/cv-detectors", app_client.get("/cv-detectors"))
    check(schema_file, "GET", "/document-kinds", app_client.get("/document-kinds"))
    monkeypatch.setattr(detector_client, "DETECTOR_URL", "http://detector:8000")   # the configured answers
    check(schema_file, "GET", "/criterion-types", app_client.get("/criterion-types"))
    kinds = check(schema_file, "GET", "/document-kinds", app_client.get("/document-kinds"))
    assert kinds["regions"]["detector"]["url_host"] == "detector:8000"
    RAN.add("introspection")


# -- (b) the assessment ---------------------------------------------------------------------------


def _png(value=128, w=400, h=300) -> bytes:
    return cv2.imencode(".png", np.full((h, w, 3), value, dtype=np.uint8))[1].tobytes()


def _doc(raw: bytes, name: str):
    import analysis

    return analysis.load_document_bytes(raw, name, None, keep_source=True)


def _job_id() -> str:
    return uuid.uuid4().hex[:12]


def _run(docs, criteria, **kw) -> dict:
    import analysis

    return asyncio.run(analysis.analyze_document(docs, criteria, job_id=kw.pop("job_id", None) or _job_id(), **kw))


def _entries(result) -> dict:
    return result["assessment"]["per_criterion_scores"]


def _prompt_text(prompt: dict) -> str:
    """Every text part of a chat prompt, joined."""
    parts = []
    for message in prompt.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        else:
            parts.extend(p.get("text", "") for p in content or [] if isinstance(p, dict))
    return "\n".join(parts)


def _first_label(prompt: dict):
    """A reasoned typed prompt's first listed label (`  - "label"` lines,
    config.TYPED_LABEL_LINE), or None for any other prompt."""
    import re

    import config

    text = _prompt_text(prompt)
    if config.TYPED_INSTRUCTION not in text:
        return None
    return json.loads(re.search(r'^  - (".*?")(?: — .*)?$', text, re.M).group(1))


@pytest.fixture
def model(monkeypatch):
    """A model that answers 8 / PASS — and a typed answer's first label."""
    from llm import client as llm_client

    async def send(prompt):
        label = _first_label(prompt)
        body = ({"answer": label, "confidence": 80, "reason": "I see it."} if label is not None
                else {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "I see it."})
        return {"choices": [{"message": {"content": json.dumps(body)}}]}

    monkeypatch.setattr(llm_client, "_send", send)


@pytest.fixture
def detector(monkeypatch):
    from common.vision import Region
    from detector import client as detector_client

    monkeypatch.setattr(detector_client, "DETECTOR_URL", "http://stub")

    async def detect_page(image, labels, geometry, *, min_score, stats):
        stats.calls += 1
        return {label: ([Region(page=geometry.page if geometry else 0, kind="box", points=[(1, 1), (50, 50)],
                                label=label, score=0.8, source="detector")] if label == "has bicycle" else [])
                for label in labels}

    monkeypatch.setattr(detector_client, "detect_page", detect_page)


class Scripted:
    """``call_model_json`` answering from a list (the box loop's ask / verify)."""

    def __init__(self, answers):
        self.answers = list(answers)

    async def __call__(self, prompt, *, label="", model=None):
        return self.answers.pop(0) if self.answers else None


def _boxes(monkeypatch, answers):
    from llm import boxes as llm_boxes
    from llm import client as llm_client

    async def scoring(prompt, *, label="", validator=None, model=None):
        raw = {"score": 10, "verdict": "PASS", "confidence": 80, "reason": "I observe panels."}
        return validator(raw) if validator else raw

    monkeypatch.setattr(llm_client, "call_model", scoring)
    monkeypatch.setattr(llm_client, "call_model_json", Scripted(answers))
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)


GOOD_BOX = [100, 200, 300, 400]


def test_assess_results(schema_file, model, detector, monkeypatch):
    from api.schemas import CriterionInput as C
    from llm import client as llm_client

    pdf = (DOCS / "invoice_two_page.pdf").read_bytes()
    two_texts = [_doc(b"Net 30 here\n", "a.txt"), _doc(b"no terms\n", "b.txt")]
    results = {
        "every type": _run([_doc(_png(), "p.png")], [
            C(name="has a meter", type="llm"),
            C(name="the meter", type="llm", score=False, options={"hint": "presence", "boxes": True}),
            C(name="has bicycle", type="detector"), C(name="has kite", type="detector"),
            C(name="sharpness", type="cv"), C(name="exposure", type="cv"),
            C(name="Net 30", type="text", options={"ocr": "never"}),
            C(name="has a house", type="cv"),            # no OpenCV detector: the detector fallback
        ]),
        "text": _run([_doc(b"Payment Terms: Net 30\nNotice to Owner\n", "t.txt")], [
            C(name="Net 30", type="text"), C(name="Lien waiver", type="text"),
            C(name="fuzzy", type="text", options={"match": "fuzzy", "pattern": "Net 3O"}),
            C(name="regex", type="text", options={"match": "regex", "pattern": r"Net \d+"}),
            C(name="exposure", type="cv"), C(name="mentions terms", type="llm", options={"hint": "presence"}),
        ]),
        "document scope": _run([_doc(pdf, "inv.pdf")], [
            C(name="Net 30", type="text", options={"scope": "document"}),
            C(name="per page", type="text", options={"pattern": "Net 30"}),
        ]),
        "mixed documents": _run([_doc(pdf, "inv.pdf"), _doc(_png(), "p.png"), _doc(b"Net 30\n", "c.txt")], [
            C(name="Net 30", type="text"), C(name="has logo", type="llm", options={"hint": "presence"}),
            C(name="sharpness", type="cv"),
        ]),
        "cv mean": _run([_doc(_png(60), "d.png"), _doc(_png(180), "l.png")],
                        [C(name="exposure", type="cv", options={"aggregate": "mean"})]),
        "llm across documents": _run([_doc(_png(), "a.png"), _doc(_png(), "b.png")], [
            C(name="has a meter", type="llm", options={"hint": "presence"}),
            C(name="mean quality", type="llm", options={"aggregate": "mean"})]),
        "dependencies": _run([_doc(_png(0), "black.png")], [
            C(name="exposure", type="cv"),
            C(name="has a meter", type="llm", depends_on="exposure"),
            C(name="weightless", type="llm", weight=2.5, depends_on="has a meter")]),
    }
    for rule in ("any", "worst", "all", "mean", "sum"):
        results[f"text {rule}"] = _run(two_texts, [C(name="Net 30", type="text", options={"aggregate": rule})])
    results["detector mean"] = _run([_doc(_png(), "a.png"), _doc(_png(), "b.png")],
                                    [C(name="has bicycle", type="detector", options={"aggregate": "mean"})])
    for name, result in results.items():
        check_result(schema_file, result)
    assert {e["method"] for e in _entries(results["every type"]).values()} == {"llm", "detector", "cv", "text"}
    assert _entries(results["dependencies"])["has a meter"]["status"] == "skipped"
    assert _entries(results["cv mean"])["exposure"]["detail"]["aggregate"]["rule"] == "mean"
    assert results["mixed documents"]["artifacts"]["files"]

    # A failed model: the criterion errors alone, the assessment is incomplete.
    async def failing(prompt):
        raise RuntimeError("model down")

    monkeypatch.setattr(llm_client, "_send", failing)
    failed = check_result(schema_file, _run([_doc(_png(), "p.png")],
                                            [C(name="has a meter", type="llm"), C(name="exposure", type="cv")]))
    assert failed["assessment"]["complete"] is False and _entries(failed)["has a meter"]["status"] == "error"
    # cv on a text document: skipped, not applicable.
    skipped = check_result(schema_file, _run([_doc(b"hello\n", "a.txt")], [C(name="sharpness", type="cv")]))
    assert _entries(skipped)["sharpness"]["status"] == "skipped"
    RAN.add("results")


def test_the_box_loop(schema_file, monkeypatch):
    from api.schemas import CriterionInput as C

    criterion = C(name="has solar panels", type="llm", options={"hint": "presence", "boxes": True})
    _boxes(monkeypatch, [{"bbox": [0, 0, 1000, 1000]}, {"bbox": GOOD_BOX, "confidence": 90, "reason": "x"},
                         {"score": 9, "reason": "panels"}])
    one = check_result(schema_file, _run([_doc(_png(), "page.png")], [criterion]))
    loc = _entries(one)["has solar panels"]["localization"]
    assert loc["accepted_attempt"] == 2 and _entries(one)["has solar panels"]["artifacts"]["items"][0]["attempts"]
    _boxes(monkeypatch, [{"bbox": GOOD_BOX}, {"score": 9, "reason": "a"}, {"bbox": GOOD_BOX}, {"score": 2, "reason": "b"},
                         {"bbox": [400, 200, 600, 400]}, {"score": 9, "reason": "c"}])
    pdf = (DOCS / "invoice_two_page.pdf").read_bytes()
    several = check_result(schema_file, _run([_doc(pdf, "inv.pdf")], [criterion]))
    assert "accepted" in _entries(several)["has solar panels"]["localization"]
    # Several single-page DOCUMENTS merge like the pages of one: every attempt
    # tagged with its item, `accepted` naming each accepted box (the schema's
    # merged branch requires both, so the old untagged / empty shape fails).
    _boxes(monkeypatch, [{"bbox": GOOD_BOX}, {"score": 9, "reason": "a"},
                         {"bbox": [400, 200, 600, 400]}, {"score": 9, "reason": "b"}])
    documents = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [criterion]))
    loc = _entries(documents)["has solar panels"]["localization"]
    assert sorted({a["item"] for a in loc["attempts"]}) == [0, 1], loc["attempts"]
    assert loc["accepted"] == [{"item": 0, "attempt": 1}, {"item": 1, "attempt": 1}], loc["accepted"]
    assert loc["accepted_attempt"] is None
    old_shape = {**loc, "attempts": [{k: v for k, v in a.items() if k != "item"} for a in loc["attempts"]]}
    assert schemas.validate(schemas.standalone({"$ref": "#/$defs/localization"}, schema_file.defs), old_shape), \
        "an untagged merged record must fail the schema"


def _guided_plan(name: str) -> dict:
    """A one-example plan whose composite is in the reference store (as
    test_result_specs builds it)."""
    from references.model import composite_name
    from references.store import reference_files

    rid = "rfeedfacecafe"
    reference_files.write(rid, composite_name(name), _png(90))
    example = {
        "reference_id": rid, "title": None, "criterion": name,
        "expected": {"score": 10, "verdict": "PASS", "reason": "it", "source": "caller"},
        "polarity": "pass", "region_source": "whole_page", "regions": [],
        "composite": composite_name(name), "geometry": None,
    }
    return {
        "mode": "explicit", "requested": [rid], "pool": None, "pool_truncated": False,
        "resolved": [rid], "inherited": False,
        "criteria": {name: {"matched": name, "examples": [example], "options": {
            "use": True, "criterion": name, "position": "off", "min_iou": 0.3, "combine": "any"}}},
    }


def test_guided_and_measured_confidence(schema_file, monkeypatch):
    from api.schemas import CriterionInput as C
    from llm import client as llm_client

    def e(token, top=None):
        top = top or [(token, 1.0)]
        return {"token": token, "logprob": math.log(dict(top).get(token, 1.0)),
                "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}

    async def send(prompt):
        tokens = [e('{"'), e("score"), e('":'), e(" "), e("8", [("8", 0.7), ("7", 0.2), (" eight", 0.1)]), e(","),
                  e(' "verdict":'), e(' "PASS",'), e(' "confidence":'), e(" 90,"), e(' "reason":'), e(' "ok"}')]
        return {"choices": [{"message": {"content": "".join(t["token"] for t in tokens)},
                             "logprobs": {"content": tokens}}]}

    monkeypatch.setattr(llm_client, "_send", send)
    guided = check_result(schema_file, _run([_doc(_png(), "p.png")],
                                            [C(name="has a meter", type="llm", options={"hint": "presence"})],
                                            references_plan=_guided_plan("has a meter")))
    entry = _entries(guided)["has a meter"]
    assert entry["detail"]["reference"]["applied"] is True and guided["references"]["mode"] == "explicit"
    assert entry["detail"]["confidence"]["source"] == "logprobs"


def test_a_fast_readout(schema_file, monkeypatch):
    """options.mode "fast" (one token, read from its probabilities): the
    result, ``detail.mode`` and the readout's ``detail.confidence``, alone and
    beside an explicit ``reasoned`` criterion, under ``mean`` across two
    documents too (``detail_llm_mean`` keeps ``mode``)."""
    from api.schemas import CriterionInput as C
    from llm import client as llm_client
    from llm.models import get_registry

    fast_model = next(mid for mid in get_registry().fast_ids() if get_registry().get(mid).vision)
    top = {"9": 0.90, "8": 0.05, "[9": 0.02, "5": 0.02, "1": 0.01}

    async def send(prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            row = {"token": "9", "logprob": math.log(0.9),
                   "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
            return {"choices": [{"message": {"content": "9"}, "finish_reason": "length",
                                 "logprobs": {"content": [row]}}]}
        return {"choices": [{"message": {"content": json.dumps(
            {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "I see it."})}}]}

    monkeypatch.setattr(llm_client, "_send", send)
    one = check_result(schema_file, _run([_doc(_png(), "p.png")], [
        C(name="has a meter", type="llm", options={"hint": "presence", "model": fast_model, "mode": "fast"}),
        C(name="has a roof", type="llm", options={"model": fast_model, "mode": "reasoned"})]))
    fast, reasoned = _entries(one)["has a meter"], _entries(one)["has a roof"]
    assert fast["detail"]["mode"] == "fast" and fast["detail"]["confidence"]["source"] == "readout"
    assert fast["reason"].startswith("Fast readout (no reasoning): PASS ")
    assert reasoned["detail"]["mode"] == "reasoned" and reasoned["reason"] == "I see it."
    mean = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [
        C(name="mean quality", type="llm", options={"model": fast_model, "mode": "fast", "aggregate": "mean"})]))
    assert _entries(mean)["mean quality"]["detail"]["mode"] == "fast"


def test_an_adaptive_readout(schema_file, monkeypatch):
    """options.mode "adaptive" (the readout, escalated to the registry's
    escalation model's reasoned call when unsure): a readout that stood, one
    that escalated (``detail.escalation``, the escalation model's
    ``detail.model`` / ``mode``), and the two under ``mean`` across two
    documents."""
    from api.schemas import CriterionInput as C
    from llm import client as llm_client
    from llm.models import get_registry

    registry = get_registry()
    fast_model = next(mid for mid in registry.fast_ids() if registry.get(mid).vision)
    top = {"9": 0.90, "8": 0.05, "[9": 0.02, "5": 0.02, "1": 0.01}

    async def send(prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            row = {"token": "9", "logprob": math.log(0.9),
                   "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
            return {"choices": [{"message": {"content": "9"}, "finish_reason": "length",
                                 "logprobs": {"content": [row]}}]}
        return {"choices": [{"message": {"content": json.dumps(
            {"score": 3, "verdict": "FAIL", "confidence": 70, "reason": "No meter here."})}}]}

    monkeypatch.setattr(llm_client, "_send", send)
    one = check_result(schema_file, _run([_doc(_png(), "p.png")], [
        C(name="has a meter", type="llm",
          options={"hint": "presence", "model": fast_model, "mode": "adaptive", "escalate_below": 50}),
        C(name="has a roof", type="llm",
          options={"hint": "presence", "model": fast_model, "mode": "adaptive", "escalate_below": 99})]))
    stood, escalated = _entries(one)["has a meter"], _entries(one)["has a roof"]
    assert stood["detail"]["mode"] == "fast" and stood["detail"]["escalation"]["escalated"] is False
    assert stood["detail"]["model"] == fast_model
    assert escalated["detail"]["mode"] == "reasoned" and escalated["reason"] == "No meter here."
    assert escalated["detail"]["model"] == registry.escalation_id
    assert escalated["detail"]["escalation"]["escalated"] is True
    assert escalated["detail"]["escalation"]["fast"]["model"] == fast_model
    mean = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [
        C(name="mean quality", type="llm",
          options={"model": fast_model, "mode": "adaptive", "aggregate": "mean"})]))
    assert "escalation" not in _entries(mean)["mean quality"]["detail"]          # not a stable key
    assert all("escalation" in unit["detail"] for unit in _entries(mean)["mean quality"]["items"])

    # Mixed members: one page's readout stands, the other's escalates. The
    # mean keeps the FIRST member's stable keys (as declared); each unit's
    # model / mode / escalation is in items[].
    confident = top
    readouts = iter([top, {"9": 0.6, "1": 0.4}])

    async def mixed_send(prompt):
        nonlocal top
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            top = next(readouts)
        return await send(prompt)

    monkeypatch.setattr(llm_client, "_send", mixed_send)
    mixed = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [
        C(name="mean quality", type="llm",
          options={"model": fast_model, "mode": "adaptive", "aggregate": "mean",
                   "escalate_below": 80})]))
    entry = _entries(mixed)["mean quality"]
    units = [unit["detail"] for unit in entry["items"]]
    assert sorted((u["mode"], u["model"], u["escalation"]["escalated"]) for u in units) == sorted([
        ("fast", fast_model, False), ("reasoned", registry.escalation_id, True)])
    assert (entry["detail"]["model"], entry["detail"]["mode"]) == (units[0]["model"],
                                                                   units[0]["mode"])
    assert "escalation" not in entry["detail"]
    # ... and the rebuilt tally counts both (detail_llm_mean declares it).
    tally = entry["detail"]["escalations"]
    assert (tally["units"], tally["escalated"], tally["summary"]) == (
        2, 1, "escalated on 1 of 2 pages")
    assert sorted(u["escalations"]["escalated"] for u in units) == [0, 1]

    # The other rules over the same two documents: the chosen member's detail
    # (detail_llm), with the tally rebuilt; and score: false.
    for rule in ("any", "worst", "all"):
        readouts = iter([confident, {"9": 0.6, "1": 0.4}])
        result = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [
            C(name="q", type="llm", options={"model": fast_model, "mode": "adaptive",
                                              "escalate_below": 80, "aggregate": rule})]))
        detail = _entries(result)["q"]["detail"]
        assert detail["aggregate"]["rule"] == rule and "escalation" in detail
        assert detail["escalations"]["units"] == 2 and detail["escalations"]["escalated"] == 1
    readouts = iter([confident, {"9": 0.6, "1": 0.4}])
    unjudged = check_result(schema_file, _run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], [
        C(name="q", type="llm", score=False,
          options={"model": fast_model, "mode": "adaptive", "escalate_below": 80})]))
    assert _entries(unjudged)["q"]["detail"]["escalations"]["escalated"] == 1


# -- (b) every aggregate rule at both levels -----------------------------------------------------
#
# A criterion entry's `detail` shape depends on BOTH levels' rules and on `score`, not on the
# top-level rule alone: the documents level keeps its chosen member's detail whole under any /
# worst / all -- a pages-level `mean` detail when the pages rule was `mean` -- and an unscored
# (`score: false`) aggregate keeps its first member's whole detail under every rule, `mean`
# included (analysis.aggregate.aggregate_level). So every pairing runs, scored and not, over
# two documents of two pages each (both levels combine two members), through the real
# producer, and each completed result is checked against the published schema.

_RULES = ("any", "worst", "all", "mean")
# key -> (criterion name, its options, the rules it takes). `score: false` needs geometry
# (CriterionInput.can_locate): the llm loop's boxes, a cv feature detector -- so the scored
# runs use the same criteria, and only `score` differs. A typed llm answer (options.answer,
# `llm-<answer type>`: its own aggregate branch, analysis.aggregate._typed_level) reports
# its label under `score: false` (it needs no geometry; the yesno locates where the answer
# is yes); unjudged it sends no `pass` (_options), and an unjudged choice takes `mean` only.
_AGGREGATE_TYPES = {
    "llm": ("has a meter", {"hint": "presence", "boxes": True}, _RULES),
    "text": ("Net 30", {}, _RULES + ("sum",)),
    "detector": ("has bicycle", {}, _RULES),
    "cv": ("has text", {}, _RULES),
    "llm-yesno": ("has a meter", {"boxes": True, "answer": {"type": "yesno"}}, _RULES),
    "llm-choice": ("which document", {"answer": {
        "type": "choice", "labels": ["utility bill", "permit", {"label": "other", "means": "anything else"}],
        "pass": ["utility bill"]}}, _RULES),
    "llm-levels": ("how legible", {"answer": {
        "type": "levels", "levels": ["unreadable", "readable", "crisp"], "pass": ["readable", "crisp"]}},
        _RULES),
}
_UNJUDGED_MEAN_ONLY = {"llm-choice"}       # config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY


def _ctype(key: str) -> str:
    """The criterion type (and result method) of an _AGGREGATE_TYPES key."""
    return key.split("-")[0]


def _options(key: str, scored: bool) -> dict:
    """The key's options, a typed answer's `pass` dropped when unjudged
    (exactly one of `pass` and `score: false`)."""
    options = _AGGREGATE_TYPES[key][1]
    if not scored and "answer" in options:
        options = {**options, "answer": {k: v for k, v in options["answer"].items() if k != "pass"}}
    return options


def _rules(key: str, scored: bool) -> tuple:
    return ("mean",) if not scored and key in _UNJUDGED_MEAN_ONLY else _AGGREGATE_TYPES[key][2]


def _rule_matrix():
    for type_ in _AGGREGATE_TYPES:
        for scored in (True, False):
            rules = _rules(type_, scored)
            for pages in rules:
                for documents in rules:
                    if type_ == "text" and (pages, documents) == ("mean", "sum"):
                        continue  # refused at submit (config.AGGREGATE_MEAN_THEN_SUM)
                    yield pytest.param(
                        type_, pages, documents, scored,
                        id=f"{type_}-pages_{pages}-documents_{documents}-{'scored' if scored else 'unscored'}")
    # A document-scope text criterion: one unit per document, so only the documents level.
    for documents in _AGGREGATE_TYPES["text"][2]:
        for scored in (True, False):
            yield pytest.param("text", None, documents, scored,
                               id=f"text_document_scope-documents_{documents}-{'scored' if scored else 'unscored'}")


def _pairing(type_: str, pages, documents: str, scored: bool) -> dict:
    """The result of one pairing: the `type_` criterion of _AGGREGATE_TYPES
    over two copies of a two-page invoice (`pages` None: document scope)."""
    from api.schemas import CriterionInput as C

    name = _AGGREGATE_TYPES[type_][0]
    options = _options(type_, scored)
    if pages is None:
        options = {**options, "scope": "document", "aggregate": {"documents": documents}}
    else:
        options = {**options, "aggregate": {"pages": pages, "documents": documents}}
    pdf = (DOCS / "invoice_two_page.pdf").read_bytes()
    return _run([_doc(pdf, "a.pdf"), _doc(pdf, "b.pdf")],
                [C(name=name, type=_ctype(type_), score=scored, options=options)])


def _result_errors(schema_file, result) -> list:
    return schemas.validate(schemas.standalone({"$ref": "#/$defs/assess_result"}, schema_file.defs), result)


@pytest.mark.parametrize("type_, pages, documents, scored", list(_rule_matrix()))
def test_every_aggregate_rule_pairing(schema_file, model, detector, type_, pages, documents, scored):
    name = _AGGREGATE_TYPES[type_][0]
    result = _pairing(type_, pages, documents, scored)
    entry = _entries(result)[name]
    # Both levels really ran: ok, every unit answered, two documents combined last.
    assert entry["status"] == "ok", (entry["status"], entry["reason"])
    assert entry["method"] == _ctype(type_) and entry["scored"] is scored
    if "answer" in _AGGREGATE_TYPES[type_][1]:
        # A typed answer kept its own shape: `answer`, rebuilt at both levels, no rating keys.
        assert "answer" in entry["detail"] and "confidence" not in entry["detail"], sorted(entry["detail"])
        assert (entry["score"] in (1, 10)) if scored else entry["score"] is None
        assert entry["verdict"] != "MARGINAL"
    assert entry["aggregate_used"]["pages"] == pages and entry["aggregate_used"]["documents"] == documents
    assert len(entry["items"]) == (2 if pages is None else 4)
    assert all(unit["status"] == "ok" for unit in entry["items"]), [u["reason"] for u in entry["items"]]
    block = entry["detail"]["aggregate"]
    assert (block["rule"], block["level"]) == (documents, "documents")
    assert sorted(block["values"]) == ["document 0", "document 1"]
    errors = _result_errors(schema_file, result)
    if errors:
        # Say which declared shape the detail is (the anyOf's own message names only the null
        # branch): its errors against the full shape and against the stable-keys `mean` one.
        shapes = {shape: schemas.validate(schemas.standalone({"$ref": f"#/$defs/{shape}"}, schema_file.defs),
                                          entry["detail"])
                  for shape in (f"detail_{_ctype(type_)}", f"detail_{_ctype(type_)}_mean")}
        pytest.fail(f"{type_} pages={pages} documents={documents} score={scored}: the result fails "
                    f"{SCHEMAS_PATH.name}; detail.aggregate.rule={block['rule']!r}, detail keys "
                    f"{sorted(entry['detail'])}; against each shape: {shapes}; whole result: {errors}")


def _wrong_details(schema_file, type_: str) -> Dict[str, dict]:
    """Four real pairings of a `type_` criterion, checked valid -- the two
    shapes under the rule that makes each, and the two the old rule-based
    choice refused -- then changed into what the producer never emits: why
    -> the changed result."""
    from analysis.result_specs import specs

    name = _AGGREGATE_TYPES[type_][0]
    ctype = _ctype(type_)
    whole_only = whole_only_keys(specs()[ctype])
    # An unjudged choice takes `mean` only: its unscored run is mean / mean.
    unscored_pages = _rules(type_, False)[0]
    runs = {
        "mean": _pairing(type_, "any", "mean", True),       # a scored mean: stable keys, `from` null
        "kept": _pairing(type_, "mean", "any", True),       # a documents `any` of pages means: kept whole
        "whole": _pairing(type_, "any", "any", True),       # the full shape, `from` the chosen document
        "unscored": _pairing(type_, unscored_pages, "mean", False),  # the full shape under `mean`, `from` set
    }
    for label, result in runs.items():
        assert _result_errors(schema_file, result) == [], label
    detail = {label: _entries(result)[name]["detail"] for label, result in runs.items()}
    # The two shapes the old choice (by the top-level rule alone) refused.
    assert detail["kept"]["aggregate"]["rule"] == "any" and not set(whole_only) & set(detail["kept"])
    assert detail["unscored"]["aggregate"]["rule"] == "mean" and set(whole_only) <= set(detail["unscored"])
    assert detail["mean"]["aggregate"]["from"] is None and detail["unscored"]["aggregate"]["from"]

    mean_keys = set(schema_file.defs[f"detail_{ctype}_mean"]["properties"])
    typed = "answer" in _AGGREGATE_TYPES[type_][1]
    # A key only the full shape declares that does not decide the shape (a
    # `when` key) -- and that this criterion may carry -- else one nothing declares.
    foreign = {"hint", "confidence"} if typed else {"answer"}
    stray = next((key for key in specs()[ctype].fields
                  if key not in mean_keys and key not in whole_only and key not in foreign),
                 "undeclared")

    def changed(label: str, *, item_detail=None, **entry) -> dict:
        result = copy.deepcopy(runs[label])
        target = _entries(result)[name]
        target.update(copy.deepcopy(entry))
        if item_detail is not None:
            target["items"][0]["detail"] = item_detail
        return result

    def block(label: str, **changes) -> dict:
        return {**detail[label]["aggregate"], **changes}

    first_item = _entries(runs["whole"])[name]["items"][0]["detail"]
    # A typed answer's keys against the rating's (llm_answer_entry): each shape
    # carries one or the other, decided by options_used.answer, never both.
    if typed:
        rating_block = {"method": "stated", "source": "stated", "headline": "stated"}
        answer_keys = {
            "a typed detail carrying the rating's `confidence`":
                changed("whole", detail={**detail["whole"], "confidence": None}),
            "a typed detail carrying the rating's `hint`":
                changed("whole", detail={**detail["whole"], "hint": "auto"}),
            "a typed detail without its `answer`":
                changed("whole", detail={k: v for k, v in detail["whole"].items() if k != "answer"}),
            "a typed stable-keys detail without its `answer`":
                changed("mean", detail={k: v for k, v in detail["mean"].items() if k != "answer"}),
            "a typed unit's detail in the rating's shape":
                changed("whole", item_detail={**{k: v for k, v in first_item.items() if k != "answer"},
                                              "hint": "auto", "confidence": rating_block}),
        }
        # Its `answer`'s values (answer_detail_values) and type (llm_answer_entry).
        whole_answer = detail["whole"]["answer"]
        other = next(t for t in ("yesno", "choice", "levels") if t != whole_answer["type"])
        for why, change in {
            "a typed `answer` of another answer type": {"type": other},
            "a typed `answer` from an unknown source": {"source": "guess"},
            "a typed `answer` read out some other way": {"readout": "hex"},
            "a typed `answer` confidence over 100": {"confidence": 250},
        }.items():
            answer_keys[why] = changed("whole", detail={**detail["whole"], "answer": {**whole_answer, **change}})
        answer_keys["a typed unit's `answer` of another answer type"] = changed(
            "whole", item_detail={**first_item, "answer": {**first_item["answer"], "type": other}})
    elif ctype == "llm":
        answer_keys = {
            "a rating detail carrying an `answer`":
                changed("whole", detail={**detail["whole"], "answer": {}}),
            "a rating detail without its `hint`":
                changed("mean", detail={k: v for k, v in detail["mean"].items() if k != "hint"}),
            "a whole rating detail without its `confidence`":
                changed("whole", detail={k: v for k, v in detail["whole"].items() if k != "confidence"}),
            "a rating unit's detail without its `confidence`":
                changed("whole", item_detail={k: v for k, v in first_item.items() if k != "confidence"}),
        }
    else:
        answer_keys = {}
    return {
        **answer_keys,
        # Its keys.
        "the full shape without one of its whole-only keys":
            changed("whole", detail={k: v for k, v in detail["whole"].items() if k != whole_only[0]}),
        "a whole-only key added to the stable-keys shape":
            changed("mean", detail={**detail["mean"], whole_only[0]: detail["whole"][whole_only[0]]}),
        f"`{stray}` added to the stable-keys shape":
            changed("mean", detail={**detail["mean"], stray: {}}),
        # Its own aggregate block.
        "a scored `mean` (`from` null) in the full shape":
            changed("mean", detail={**detail["whole"], "aggregate": detail["mean"]["aggregate"]}),
        "the stable-keys shape under `sum`":
            changed("mean", detail={**detail["mean"], "aggregate": block("mean", rule="sum")}),
        "the stable-keys shape chosen by any at the pages level":
            changed("kept", detail={**detail["kept"], "aggregate": block("kept", level="pages")}),
        # The entry it is in.
        "the stable-keys shape under `score: false`":
            changed("unscored", detail=detail["mean"]),
        "a stable-keys document chosen when the pages rule was not `mean`":
            changed("whole", detail={**detail["kept"], "aggregate": detail["whole"]["aggregate"]}),
        "a scored `mean` keeping one member's whole detail (`from` set)":
            changed("mean", detail={**detail["whole"], "aggregate": block("mean", **{"from": "document 0"})}),
        "the full shape chosen by any without naming the member (`from` null)":
            changed("whole", detail={**detail["whole"], "aggregate": block("whole", **{"from": None})}),
        "a stable-keys document chosen by any without naming it (`from` null)":
            changed("kept", detail={**detail["kept"], "aggregate": block("kept", **{"from": None})}),
        "an aggregate block on a unit's own detail":
            changed("whole", item_detail={**first_item, "aggregate": detail["whole"]["aggregate"]}),
    }


@pytest.mark.parametrize("type_", list(_AGGREGATE_TYPES))
def test_a_detail_in_the_wrong_shape_still_fails(schema_file, model, detector, type_):
    """The schema tells a detail's shape from its own keys (the selector,
    ``detail_selectors``) and still admits each shape only where the producer
    emits it: each real detail changed into what the producer never emits
    there fails (``_wrong_details``)."""
    wrong = _wrong_details(schema_file, type_)
    accepted = [why for why, result in wrong.items() if not _result_errors(schema_file, result)]
    assert accepted == [], f"{type_}: {SCHEMAS_PATH.name} accepts {accepted}"


def _mixed_pairing(type_: str, documents: str, first: str, second: str) -> dict:
    """A scored pages `mean` under documents `documents` (any / worst /
    all) over two documents of different lengths, `first` then `second`."""
    from api.schemas import CriterionInput as C

    name = _AGGREGATE_TYPES[type_][0]
    options = {**_options(type_, True), "aggregate": {"pages": "mean", "documents": documents}}
    return _run([_doc((DOCS / first).read_bytes(), "a.pdf"), _doc((DOCS / second).read_bytes(), "b.pdf")],
                [C(name=name, type=_ctype(type_), score=True, options=options)])


@pytest.mark.parametrize("type_", list(_AGGREGATE_TYPES))
def test_a_one_page_document_is_kept_whole_under_a_pages_mean(schema_file, model, detector, type_):
    """The one pairing where both shapes are real: under a scored pages
    `mean`, a documents-level any / worst / all keeps the chosen document's
    answer whole -- a pages-level `mean` (stable keys) for a two-page
    document, but its page's own full detail for a one-page document, which
    `mean` passes straight through. Each rule and order is checked against
    the schema, and the shape against the document `from` names; which
    document a rule chooses depends on the scores, so the full shape is
    required somewhere across the three rules, not under each."""
    from analysis.result_specs import specs

    name = _AGGREGATE_TYPES[type_][0]
    whole_only = set(whole_only_keys(specs()[_ctype(type_)]))
    shapes = set()
    for documents in ("any", "worst", "all"):
        for first, second in (("invoice_native.pdf", "invoice_two_page.pdf"),
                              ("invoice_two_page.pdf", "invoice_native.pdf")):
            result = _mixed_pairing(type_, documents, first, second)
            entry = _entries(result)[name]
            where = (documents, first, second)
            assert entry["status"] == "ok", (where, entry["status"], entry["reason"])
            assert _result_errors(schema_file, result) == [], where
            detail = entry["detail"]
            one_page = "document 0" if first == "invoice_native.pdf" else "document 1"
            whole = whole_only <= set(detail)
            assert whole == (detail["aggregate"]["from"] == one_page), (where, detail["aggregate"])
            shapes.add("whole" if whole else "mean")
    # Both shapes really ran: the one-page document was chosen at least once.
    assert shapes == {"whole", "mean"}, f"{type_}: only {shapes}"


# -- (b) the artifact routes ---------------------------------------------------------------------


class _Registry:
    """``registry.get`` for the artifact routes: the job, its result as stored."""

    def __init__(self):
        self.jobs: Dict[str, Any] = {}

    async def get(self, job_id):
        return self.jobs.get(job_id)


def test_artifact_routes(schema_file, model):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.artifacts import build_artifacts_router
    from api.schemas import CriterionInput as C
    from common.jobs.model import JobBase

    job_id = _job_id()
    result = check_result(schema_file, _run([_doc((DOCS / "invoice_two_page.pdf").read_bytes(), "inv.pdf")], [
        C(name="Net 30", type="text"), C(name="has logo", type="llm", options={"hint": "presence"})], job_id=job_id))
    registry = _Registry()
    registry.jobs[job_id] = JobBase(job_id=job_id, phase="completed", created_at="x", updated_at="x",
                                    elapsed_seconds=1.0, metadata={"type": "assess"}, result=result)
    app = FastAPI()
    app.include_router(build_artifacts_router(registry))
    client = TestClient(app)
    base = f"/jobs/{job_id}/artifacts"
    manifest = check(schema_file, "GET", "/jobs/:jobId/artifacts", client.get(base))
    slug = _entries(result)["Net 30"]["artifacts"]["slug"]
    scoped = check(schema_file, "GET", "/jobs/:jobId/artifacts", client.get(base, params={"criterion": slug}))
    assert scoped["filter"]["criterion"] == [slug]
    name_path = "/jobs/:jobId/artifacts/:artifactName"
    kinds = {}
    for name in ("regions.json", "manifest.json", "p0.svg", "p0.layer.png", "p0.preview.jpg",
                 f"p1.{slug}.svg", "text.p0.auto.json", "text.p0.auto.txt"):
        response = client.get(f"{base}/{name}")
        assert response.status_code == 200, (name, response.text[:300])
        check(schema_file, "GET", name_path, response)
        kinds[name] = response.headers["content-type"].split(";")[0]
    assert kinds["regions.json"] == "application/json" and kinds["p0.svg"] == "image/svg+xml"
    filtered = check(schema_file, "GET", name_path, client.get(f"{base}/regions.json", params={"criterion": slug}))
    assert filtered is not None
    for response in (client.get(f"{base}/nope.json"), client.get(f"{base}/regions.json", params={"criterion": "x"}),
                     client.get(f"{base}/manifest.json", params={"source": "llm"})):
        assert response.status_code in (400, 404), response.text
        check(schema_file, "GET", name_path, response)
    zipped = client.get(f"/jobs/{job_id}/artifacts.zip")
    check(schema_file, "GET", "/jobs/:jobId/artifacts.zip", zipped)
    assert zipped.content[:2] == b"PK"
    check(schema_file, "GET", "/jobs/:jobId/artifacts.zip", client.get(f"/jobs/{job_id}/artifacts.zip",
                                                                       params={"criterion": slug}))
    check(schema_file, "DELETE", "/jobs/:jobId/artifacts", client.delete(base))
    for method, path, response in (
        ("GET", "/jobs/:jobId/artifacts", client.get(base)),                  # 410: swept
        ("DELETE", "/jobs/:jobId/artifacts", client.delete(base)),            # 404: no directory
        ("GET", "/jobs/:jobId/artifacts", client.get("/jobs/000000000000/artifacts")),
        ("GET", "/jobs/:jobId/artifacts.zip", client.get("/jobs/000000000000/artifacts.zip")),
    ):
        assert response.status_code in (404, 410), (path, response.status_code)
        check(schema_file, method, path, response)
    RAN.add("artifacts")


# -- last: everything declared that can be produced here was ------------------------------------


def test_every_declared_response_was_produced(schema_file):
    if RAN != PRODUCERS:
        pytest.skip(f"needs the whole module (ran: {sorted(RAN)})")
    declared = {(key, status) for key, e in schema_file.endpoints.items() for status in e.responses()}
    assert NEEDS_POSTGRES <= declared, sorted(NEEDS_POSTGRES - declared)
    assert declared - NEEDS_POSTGRES - SEEN == set(), "declared but never produced by a real response"
