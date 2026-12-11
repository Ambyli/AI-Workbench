"""``classifier.schemas.json`` against the code (root ``CLAUDE.md`` § Postman
collections; the file-wide checks -- coverage, valid schemas, every
collection body, the rendered copies -- are ``unit-tests/apidocs``).

(a) **The generated schemas are current**: the JSON request models
    (``api.schemas.AssessRequest`` and its dry run's ``AssessValidateRequest``,
    ``api.reference_schemas.ReferenceRequest`` / ``ReferencePatch``),
    ``CriterionInput`` (the result's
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
    * ``analysis.pipeline.analyze_document`` with a job id (so the artifact
      directory is written, as every API job's is) and a scripted model,
      against ``assess_result`` -- every type, ``score`` true / false, an
      aggregate under every rule, ``mean`` across documents, document-scope
      text, dependencies, the box loop (one and several items, and an
      ``options.boxes.mode`` fast loop — plus a fast attempt carrying every
      fast key, and its near misses, against ``box_attempt``), a guided
      (references) run and guided hits, label and value answers (their calls
      combined, each item's unit tagged with the rule; an adaptive value that
      escalates), measured confidence, a fast readout (``options.mode:
      "fast"``, alone and under ``mean``), an adaptive one (stood, escalated,
      under ``mean``), a failed model, a cv criterion on a text document;
    * every aggregate rule pairing (pages x documents, and a document-scope
      text criterion's documents rule), ``score`` true and false (a choice /
      levels without ``pass.labels`` -- no verdict -- under false), for
      every type, over two documents of two pages each -- the detail shape
      depends on both levels' rules and on whether the answer has a verdict
      (never on ``score``), not on the top-level rule alone -- and, per
      type, real details changed into a shape the
      producer never emits there (a key added or dropped, the wrong rule,
      the wrong entry), each of which must fail;
    * the four artifact routes (``api.artifacts.build_artifacts_router`` over
      a registry stub that returns the job): the manifest, scoped and not,
      every file kind, the zip, the DELETE and its 404 / 410 afterwards;
    * POST /assess/validate (``main.app``, no lifespan; the references over a
      store stub): every readout shape, the references plan (explicit, auto,
      inherited), every Postman item's body, a 400 and a 415.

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
from test_confidence import muse_logprobs  # noqa: F401 -- the fixture

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVICE_DIR = ROOT / "ai" / "classifier"
SCHEMAS_PATH = SERVICE_DIR / "classifier.schemas.json"
DOCS = pathlib.Path(__file__).resolve().parent / "documents"
PREFIX = "/v1/classifier"           # the LiteLLM pass-through the collection calls through

GENERIC_ERROR = {"type": "object", "additionalProperties": False, "required": ["detail"],
                 "properties": {"detail": {"type": "string"}}}

SEEN: set = set()
RAN: set = set()
PRODUCERS = {"introspection", "results", "artifacts", "validate"}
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
# The aggregate blocks each shape admits, per type (every other type keeps
# `whole_detail_aggregate` / `mean_detail_aggregate`, so its generated schemas do not change):
# a text hits mean / sum builds a whole match record with `from` null
# (`text_whole_detail_aggregate`); an llm hits judged `sum` keeps the stable keys with `from`
# null (`llm_mean_detail_aggregate`). The shared `mean_detail_aggregate` is NOT widened: no rule
# ties `detail.aggregate.rule` to `aggregate_used`, so widening it would admit every type's
# stable-keys detail under `sum`.
WHOLE_AGGREGATE = {"text": "text_whole_detail_aggregate"}
MEAN_AGGREGATE = {"llm": "llm_mean_detail_aggregate"}


def detail_selectors(type_: str, spec, source: str) -> Dict[tuple, Any]:
    """``<type>_whole_detail`` (the full shape, or null) and ``<type>_detail``
    (the selector the criterion entry applies). The shape is told from the
    detail's OWN keys, not from its rule -- a label without a verdict (a
    choice / levels without ``pass.labels``) keeps its first member's whole
    detail under ``mean`` too, and a documents-level any / worst / all keeps
    the chosen document's answer whole, a pages-level ``mean`` in the
    stable-keys shape (analysis.aggregate.aggregate_level). Each shape's
    ``aggregate`` block is checked against the rules that can make it (the
    hand-written ``whole_detail_aggregate`` / ``mean_detail_aggregate``);
    what needs the entry's ``options_used.answer`` / ``aggregate_used`` is in
    ``criterion_entry`` (``whole_detail_entry``, ``judged_mean_entry``,
    ``no_verdict_entry``) -- never its ``scored``."""
    whole_only = whole_only_keys(spec)
    assert whole_only, (f"{type_}: every required detail key is kept by `mean`, so its two "
                        "detail shapes cannot be told apart by their keys")
    checks = {"allOf": DETAIL_CHECKS[type_]} if type_ in DETAIL_CHECKS else {}
    whole_aggregate = WHOLE_AGGREGATE.get(type_, "whole_detail_aggregate")
    mean_aggregate = MEAN_AGGREGATE.get(type_, "mean_detail_aggregate")
    named = " or ".join(f"`{key}`" for key in whole_only)
    # Only a text hits mean / sum builds a NEW whole detail (one match record, `from` null).
    record = " or a hits `mean` / `sum`'s whole match record" if type_ in WHOLE_AGGREGATE else ""
    whole = {
        "$comment": generate.generated_comment(source),
        "description": (f"The `detail` of a criterion answered by `{type_}`, in the full shape "
                        f"(`detail_{type_}`) -- a unit's own, a member's kept whole by an aggregate "
                        f"(any / worst / all; `mean` too for a label without a verdict){record} -- or "
                        "null (skipped, errored)"),
        "anyOf": [
            {"type": "null"},
            {"$ref": f"#/$defs/detail_{type_}",
             "properties": {"aggregate": {"$ref": f"#/$defs/{whole_aggregate}"}}, **checks},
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
                 "properties": {"aggregate": {"$ref": f"#/$defs/{mean_aggregate}"}}, **checks},
        "else": {"$ref": f"#/$defs/{type_}_whole_detail"},
    }
    return {("$defs", f"{type_}_detail"): selector, ("$defs", f"{type_}_whole_detail"): whole}


def generated_schemas() -> Dict[tuple, Any]:
    from api.criterion_specs import specs
    from api.reference_schemas import ReferencePatch, ReferenceRequest
    from api.schemas import AssessRequest, AssessValidateRequest, CriterionInput
    from common.jobs.model import JobBase, JobsListResponse
    from opencv.measurement import spec_of
    from opencv.registry import REGISTRY
    from results.specification import AGGREGATE_FIELD

    out: Dict[tuple, Any] = {
        # The JSON spelling of the two endpoints that also take multipart (their
        # request is a list; the JSON item references these).
        ("$defs", "assess_request"): generate.from_pydantic(AssessRequest),
        ("$defs", "reference_request"): generate.from_pydantic(ReferenceRequest),
        ("endpoints", f"PATCH {PREFIX}/references/:referenceId", "request", "schema"):
            generate.from_pydantic(ReferencePatch),
        # POST /assess/validate: /assess's JSON body without its documents (JSON only).
        ("endpoints", f"POST {PREFIX}/assess/validate", "request", "schema"):
            generate.from_pydantic(AssessValidateRequest),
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
        mean["description"] = (f"`detail` of a `{type_}` criterion aggregated by a judged `mean` (and kept "
                               "whole by a documents-level any / worst / all that chose a document whose "
                               f"pages it aggregated): only the stable keys{rebuilt}, `metric`, `value` "
                               "(the members' mean) and `aggregate`")
        out[("$defs", f"detail_{type_}_mean")] = mean
        out.update(detail_selectors(type_, spec, source))
    # detail.answer (an llm hits or label options.answer), which the llm detail's `answer`
    # references (FieldSpec.ref): the union on `type` (common.apidocs.generate.union_on) of the
    # two shapes, each declared field by field beside its producers (llm.answers.HITS_DETAIL /
    # LABEL_DETAIL), wrapped as FieldSpecs in analysis.llm_eval.
    from analysis.llm_eval import HITS_DETAIL_FIELDS, LABEL_DETAIL_FIELDS
    out[("$defs", "label_answer_detail")] = {
        "$comment": generate.generated_comment("analysis.llm_eval.LABEL_DETAIL_FIELDS"),
        **generate.fields_object(
            LABEL_DETAIL_FIELDS,
            description=("`detail.answer` of a label answer (options.answer {type: label, kind: yesno / "
                         "choice / levels}): the label and how it was read (a readout) or stated (a "
                         "reasoned call) — its distribution and P(pass) are `detail.unit`'s; an "
                         "aggregate's is rebuilt by its rule (any / worst the kept member's, a mean the "
                         "mixture's)"),
        ),
    }
    out[("$defs", "hits_answer_detail")] = {
        "$comment": generate.generated_comment("analysis.llm_eval.HITS_DETAIL_FIELDS"),
        **generate.fields_object(
            HITS_DETAIL_FIELDS,
            description=("`detail.answer` of an llm hits answer (options.answer {type: hits}): the count "
                         "and how it was read (one digit, or the number with its digit branches "
                         "resolved) or stated — its distribution and P(pass) are `detail.unit`'s; an "
                         "aggregate's is rebuilt by its rule (any / worst the kept member's, a mean / sum "
                         "the level's count)"),
        ),
    }
    from analysis.llm_eval import VALUE_DETAIL_FIELDS
    out[("$defs", "value_answer_detail")] = {
        "$comment": generate.generated_comment("analysis.llm_eval.VALUE_DETAIL_FIELDS"),
        **generate.fields_object(
            VALUE_DETAIL_FIELDS,
            description=("`detail.answer` of an llm value answer (options.answer {type: value, format}): the "
                         "value read off the page — text, a JSON number or an ISO date, null when not "
                         "found — what the model wrote and how (a written readout's tokens, or stated); "
                         "an aggregate's is the kept member's (any / worst / all)"),
        ),
    }
    out[("$defs", "answer_detail")] = generate.union_on(
        "type", {"hits": "#/$defs/hits_answer_detail", "label": "#/$defs/label_answer_detail",
                 "value": "#/$defs/value_answer_detail"},
        source="analysis.llm_eval.HITS_DETAIL_FIELDS / LABEL_DETAIL_FIELDS / VALUE_DETAIL_FIELDS",
        description="`detail.answer` — an llm hits, label or value answer, its shape picked by its `type`")
    # detail.unit (every type) and each member's in aggregate.units: the union on `type` of the
    # three shapes declared in units.detail.UNIT_DETAIL (rating / hits / label). Their values
    # beyond the JSON kinds (bounds, band keys, bucket items) are the hand-written
    # `unit_detail_values`.
    from units.detail import UNIT_DETAIL
    for unit_type, fields in UNIT_DETAIL.items():
        out[("$defs", f"{unit_type}_unit_detail")] = {
            "$comment": generate.generated_comment(f"units.detail.UNIT_DETAIL[{unit_type!r}]"),
            **generate.fields_object(fields, description=f"`detail.unit` of a {unit_type} unit or level"),
        }
    out[("$defs", "unit_detail")] = generate.union_on(
        "type", {t: f"#/$defs/{t}_unit_detail" for t in UNIT_DETAIL},
        source="units.detail.UNIT_DETAIL",
        description=("`detail.unit` — the unit the verdict was judged from: a unit's point, its own "
                     "distribution and bands; an aggregate level's rule and its result (handed up, its "
                     "members' units under `units`) — its shape picked by its `type` (rating / hits / "
                     "label / value)"))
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
        "detector", "measurements", cases, source="opencv.registry.REGISTRY",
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
    from detector import settings as detector_settings

    check(schema_file, "GET", "/health", app_client.get("/health"))
    models = check(schema_file, "GET", "/models", app_client.get("/models"))
    assert models["default"] in {m["id"] for m in models["models"]}
    types_ = check(schema_file, "GET", "/criterion-types", app_client.get("/criterion-types"))
    assert types_["types"]["llm"]["result"]["fields"]["value"]["nullable"] is True
    check(schema_file, "GET", "/hints", app_client.get("/hints"))
    # GET /answer-types: every @answer_spec, and detail.answer's declared keys per type.
    from llm.answers import HITS_DETAIL, LABEL_DETAIL, answer_specs
    answer_types = check(schema_file, "GET", "/answer-types", app_client.get("/answer-types"))
    assert answer_types["types"] == {t: json.loads(json.dumps(s.as_dict()))
                                     for t, s in answer_specs().items()}
    from llm.answers import VALUE_DETAIL
    assert answer_types["result"]["answer"] == {
        "hits": {k: f.as_dict() for k, f in HITS_DETAIL.items()},
        "label": {k: f.as_dict() for k, f in LABEL_DETAIL.items()},
        "value": {k: f.as_dict() for k, f in VALUE_DETAIL.items()}}
    assert types_["answer"]["catalog"] == "GET /answer-types"
    check(schema_file, "GET", "/cv-detectors", app_client.get("/cv-detectors"))
    check(schema_file, "GET", "/document-kinds", app_client.get("/document-kinds"))
    monkeypatch.setattr(detector_settings, "DETECTOR_URL",
                        "http://detector:8000")   # the configured answers
    check(schema_file, "GET", "/criterion-types", app_client.get("/criterion-types"))
    kinds = check(schema_file, "GET", "/document-kinds", app_client.get("/document-kinds"))
    assert kinds["regions"]["detector"]["url_host"] == "detector:8000"
    RAN.add("introspection")


# -- (b) the assessment ---------------------------------------------------------------------------


def _png(value=128, w=400, h=300) -> bytes:
    return cv2.imencode(".png", np.full((h, w, 3), value, dtype=np.uint8))[1].tobytes()


def _doc(raw: bytes, name: str):
    from documents import loading

    return loading.load_document_bytes(raw, name, None, keep_source=True)


def _job_id() -> str:
    return uuid.uuid4().hex[:12]


def _run(docs, criteria, **kw) -> dict:
    from analysis import pipeline as analysis_pipeline

    return asyncio.run(analysis_pipeline.analyze_document(
        docs, criteria, job_id=kw.pop("job_id", None) or _job_id(), **kw))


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
    config.LABEL_LINE), or None for any other prompt."""
    import re

    import config

    text = _prompt_text(prompt)
    if config.LABEL_INSTRUCTION not in text:
        return None
    return json.loads(re.search(r'^  - (".*?")(?: — .*)?$', text, re.M).group(1))


# What the `model` fixture reads off the page for a value answer, by format — the second
# document's every page finds nothing (null), so a value's aggregate keeps a found and a
# not-found member.
_VALUES = {"text": "12345678", "number": "1,200", "date": "2024-02-29"}


@pytest.fixture
def model(monkeypatch):
    """A model that answers 8 / PASS — a label answer's first label, a hits answer's reasoned
    prompt (config.HITS_INSTRUCTION) a count of 2, and a value answer's (config.VALUE_INSTRUCTION)
    its format's value on the first document's pages (items 0-1), null on the rest."""
    import config
    from inference import transport
    from usage import attribution

    async def send(prompt):
        label = _first_label(prompt)
        text = _prompt_text(prompt)
        if label is not None:
            body = {"answer": label, "confidence": 80, "reason": "I see it."}
        elif config.HITS_INSTRUCTION in text:
            body = {"count": 2, "confidence": 80, "reason": "I count two of them."}
        elif config.VALUE_INSTRUCTION in text:
            fmt = next(f for f, line in config.VALUE_FORMAT_LINES.items() if line in text)
            item = (attribution.unit_var.get() or {}).get("item") or 0
            body = {"value": _VALUES[fmt] if item < 2 else None, "confidence": 80 + item,
                    "reason": f"Page {item}: read off the page."}
        else:
            body = {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "I see it."}
        return {"choices": [{"message": {"content": json.dumps(body)}}]}

    monkeypatch.setattr(transport, "_send", send)


@pytest.fixture
def detector(monkeypatch):
    from common.vision import Region
    from detector import client as detector_client
    from detector import settings as detector_settings

    monkeypatch.setattr(detector_settings, "DETECTOR_URL", "http://stub")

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
    from inference import calling
    from llm import boxes as llm_boxes

    async def scoring(prompt, *, label="", validator=None, model=None):
        raw = {"score": 10, "verdict": "PASS", "confidence": 80, "reason": "I observe panels."}
        return validator(raw) if validator else raw

    monkeypatch.setattr(calling, "call_model", scoring)
    monkeypatch.setattr(calling, "call_model_json", Scripted(answers))
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)


GOOD_BOX = [100, 200, 300, 400]


def test_assess_results(schema_file, model, detector, monkeypatch):
    from api.schemas import CriterionInput as C
    from inference import transport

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

    monkeypatch.setattr(transport, "_send", failing)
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


def _readout_body(top: dict) -> dict:
    token = max(top, key=top.get)
    row = {"token": token, "logprob": math.log(top[token]),
           "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
    return {"choices": [{"message": {"content": token}, "finish_reason": "length",
                         "logprobs": {"content": [row]}}]}


def test_a_fast_box_loop(schema_file, monkeypatch):
    """``options.boxes.mode: "fast"`` through the real pipeline: the attempt's
    fast keys (``mode``, the verify and partial readouts) validate as part of
    ``assess_result``, and ``options_used.boxes`` reads ``mode: "fast"``."""
    from api.schemas import CriterionInput as C
    from inference import transport

    async def send(prompt):                        # the readouts (the ask is scripted below)
        text = _prompt_text(prompt)
        return _readout_body({"9": 0.95, "8": 0.05} if "Score 0-9" in text else
                             {"A": 0.1, "B": 0.9})

    _boxes(monkeypatch, [{"bbox": GOOD_BOX, "confidence": 90, "reason": "x"}])
    monkeypatch.setattr(transport, "_send", send)
    criterion = C(name="has solar panels", type="llm", options={
        "hint": "presence", "model": "qwen3.8-solo",
        "boxes": {"mode": "fast", "verify_partial": True}})
    entry = _entries(check_result(schema_file, _run([_doc(_png(), "page.png")], [criterion])))[
        "has solar panels"]
    (attempt,) = entry["localization"]["attempts"]
    assert attempt["mode"] == "fast" and attempt["accepted"] and attempt["verify_score"] == 10
    assert attempt["verify_partial"] is False and "verify_reason" not in attempt
    assert set(attempt["verify_readout"]["distribution"]) == {str(s) for s in range(1, 11)}
    assert attempt["verify_partial_readout"]["distribution"] == {"yes": 0.1, "no": 0.9}
    assert entry["options_used"]["boxes"]["mode"] == "fast"


def test_every_fast_attempt_key_and_its_near_misses(schema_file):
    """A fast attempt carrying every new key (``llm.boxes.BoxAttempt.as_dict``,
    the producer) — a marks fallback with its tokens, an unreadable verify's
    error, a refused partial's error — validates against ``box_attempt``;
    one changed out of shape fails."""
    from config import FAST_MARKS_NOT_NUMBERS
    from llm.boxes import BoxAttempt

    readout = {"distribution": {str(s): (0.6 if s == 7 else 0.4 if s == 1 else 0.0)
                                for s in range(1, 11)}, "coverage": 0.98, "unseen_bound": 0.01}
    attempt = BoxAttempt(
        attempt=2, bbox_grid=[100.0, 200.0, 300.0, 400.0], bbox_px=[40.0, 60.0, 120.0, 120.0],
        valid=True, accepted=False, verify_score=None, mode="fast",
        reject="the crop of your previous box did not show it (verify score unreadable); "
               "look elsewhere",
        verify_readout=readout, verify_calibration="unguided",
        verify_error="the readout covered too little",
        verify_partial_readout={"distribution": {"yes": 0.55, "no": 0.45}, "coverage": 1.0,
                                "unseen_bound": 0.0},
        verify_partial_error="the server refused top_logprobs 64",
        coarse_bbox_grid=[90.0, 190.0, 310.0, 410.0], refine_window_grid=[0.0, 0.0, 500.0, 600.0],
        refined=True, refine_mode="grid",
        marks_shown=12, marks_lines="ocr",
        marks_fallback=FAST_MARKS_NOT_NUMBERS.format(chars=9, pieces=1),
        marks_tokens=[{"token": "Amount", "p": 0.41}, {"token": " 12", "p": 0.9},
                      {"token": "<|im_end|>", "p": 0.99}],
    ).as_dict()
    fast_keys = {"mode", "verify_readout", "verify_calibration", "verify_error",
                 "verify_partial_readout", "verify_partial_error", "marks_tokens"}
    assert fast_keys <= set(attempt)
    box_attempt = schemas.standalone({"$ref": "#/$defs/box_attempt"}, schema_file.defs)
    assert schemas.validate(box_attempt, attempt) == []

    def near(change):
        wrong = copy.deepcopy(attempt)
        change(wrong)
        return schemas.validate(box_attempt, wrong)

    assert near(lambda a: a.update(mode="reasoned"))
    assert near(lambda a: a.update(verify_calibration="guided"))
    assert near(lambda a: a["verify_readout"]["distribution"].pop("10"))
    assert near(lambda a: a["verify_partial_readout"]["distribution"].pop("no"))
    assert near(lambda a: a["verify_readout"]["distribution"].update({"11": 0.0}))
    assert near(lambda a: a["verify_readout"].update(coverage=1.2))
    assert near(lambda a: a["marks_tokens"][0].update(p=1.5))
    assert near(lambda a: a["marks_tokens"][1].pop("token"))
    assert near(lambda a: a["verify_partial_readout"].update(entropy=0.3))
    assert near(lambda a: a.update(marks_p=0.37))


def _guided_plan(name: str) -> dict:
    """A one-example plan whose composite is in the reference store (as
    test_result_specs builds it)."""
    from references.model import composite_name
    from references.store import reference_files

    rid = "rfeedfacecafe"
    reference_files.write(rid, composite_name(name), _png(90))
    example = {
        "reference_id": rid, "title": None, "criterion": name,
        # A stored expected answer (record schema 2), as the plan carries it.
        "expected": {"answer": {"type": "rating", "score": 10}, "verdict": "PASS", "score": 10,
                     "reason": "it", "reason_source": "caller", "source": "caller"},
        "polarity": "pass", "region_source": "whole_page", "regions": [],
        "composite": composite_name(name), "geometry": None,
    }
    return {
        "mode": "explicit", "requested": [rid], "pool": None, "pool_truncated": False,
        "resolved": [rid], "inherited": False,
        # The plan entry's options: the criterion's resolved options.reference (no loop).
        "criteria": {name: {"matched": name, "matched_by": "name", "examples": [example],
                            "skipped": [], "options": {
            "criterion": name, "combine": "any", "boxes": None}}},
    }


def test_guided_and_measured_confidence(schema_file, monkeypatch, muse_logprobs):
    """A guided run whose default model measures logprobs (``muse_logprobs``: the
    checked-in registry with muse-glimmer measuring them, as before ZT-603 phase 5)."""
    from api.schemas import CriterionInput as C
    from inference import transport

    def e(token, top=None):
        top = top or [(token, 1.0)]
        return {"token": token, "logprob": math.log(dict(top).get(token, 1.0)),
                "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}

    async def send(prompt):
        tokens = [e('{"'), e("score"), e('":'), e(" "), e("8", [("8", 0.7), ("7", 0.2), (" eight", 0.1)]), e(","),
                  e(' "verdict":'), e(' "PASS",'), e(' "confidence":'), e(" 90,"), e(' "reason":'), e(' "ok"}')]
        return {"choices": [{"message": {"content": "".join(t["token"] for t in tokens)},
                             "logprobs": {"content": tokens}}]}

    monkeypatch.setattr(transport, "_send", send)
    guided = check_result(schema_file, _run([_doc(_png(), "p.png")],
                                            [C(name="has a meter", type="llm",
                                               options={"hint": "presence", "reference": {}})],
                                            references_plan=_guided_plan("has a meter")))
    entry = _entries(guided)["has a meter"]
    assert entry["detail"]["reference"]["applied"] is True and guided["references"]["mode"] == "explicit"
    assert entry["detail"]["confidence"]["source"] == "logprobs"


def _typed_plan(name: str, options: dict, examples: list) -> dict:
    """A plan whose ``examples`` (``(reference_id, expected answer, verdict)``) guide ``name``
    (its resolved ``options.reference`` as ``options``), each composite in the reference store."""
    from references.model import composite_name
    from references.store import reference_files

    rows = []
    for k, (rid, answer, verdict) in enumerate(examples):
        reference_files.write(rid, composite_name(name), _png(40 + 30 * k))
        rows.append({
            "reference_id": rid, "title": None, "criterion": name,
            "expected": {"answer": answer, "verdict": verdict,
                         "score": None if verdict is None else (10 if verdict == "PASS" else 1),
                         "reason": None, "reason_source": None, "source": "pipeline"},
            "polarity": {"PASS": "pass", "FAIL": "fail", None: "unjudged"}[verdict],
            "region_source": "whole_page", "regions": [], "composite": composite_name(name),
            "geometry": None, "hint": None,
        })
    return {
        "mode": "explicit", "requested": sorted({r for r, _, _ in examples}), "pool": None,
        "pool_truncated": False, "resolved": sorted({r for r, _, _ in examples}),
        "inherited": False,
        "criteria": {name: {"matched": name, "matched_by": "name", "examples": rows,
                            "skipped": [], "options": options}},
    }


def test_guided_typed_answers(schema_file, monkeypatch):
    """A guided hits, label or value answer combined by options.reference.combine any / all keeps a
    call, tagged with the rule — on each item's ``detail.unit`` too (``$defs.unit_type_entry``,
    ``units.detail.UNIT_DETAIL``); under ``mean`` its calls POOL into one answer (the user's rule
    C), a unit with no rule, its distribution and bands: reasoned hits under ``mean`` (one page,
    and two documents under an aggregate), a fast yes / no under ``mean``, a reasoned yes / no
    under ``all``, a fast yes / no, a value under ``any`` and an adaptive value that escalates to
    guided reasoned calls."""
    from api.schemas import CriterionInput as C
    from inference import transport
    from test_fast_mode import readout_response
    from test_reference_guidance import _symbols
    from test_value_answers import _written_reply

    solo, muse = "qwen3.8-solo", "muse-glimmer"
    hits = {"type": "hits", "count": 3, "censored": False}
    yes = {"type": "label", "kind": "yesno", "label": "yes"}
    no = {"type": "label", "kind": "yesno", "label": "no"}
    found = {"type": "value", "format": "text", "value": "0042", "found": True}
    missing = {"type": "value", "format": "text", "value": None, "found": False}
    said = iter([])

    async def send(prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            symbols = _symbols(prompt)
            if symbols:                                                   # a yes / no readout
                return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})
            return _written_reply([("12", 0.5), ("345", 0.6)])            # unsure: escalates
        return {"choices": [{"message": {"content": json.dumps(next(said))},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10}}

    monkeypatch.setattr(transport, "_send", send)

    def run(docs, criterion, examples):
        c = C.model_validate(criterion)
        plan = _typed_plan(c.name, c.reference_options(), examples)
        result = check_result(schema_file, _run(docs, [c], references_plan=plan))
        return _entries(result)[c.name]

    # Reasoned hits under mean: [PASS, FAIL] then [PASS] — two calls, a mean count.
    said = iter([{"count": n, "confidence": 80, "reason": f"{n} seen"} for n in (4, 1, 3, 2)])
    criterion = {"name": "solar panels", "type": "llm", "options": {
        "answer": {"type": "hits", "pass": {"min": 2}}, "reference": {"combine": "mean"}}}
    examples = [("rfeed00000001", hits, "PASS"), ("rfeed00000002", {**hits, "count": 0}, "FAIL"),
                ("rfeed00000003", {**hits, "count": 5}, "PASS")]
    entry = run([_doc(_png(), "p.png")], criterion, examples)
    pooled = entry["items"][0]["detail"]["unit"]
    assert "rule" not in pooled and pooled["distribution"] and pooled["bands"]
    assert len(entry["detail"]["reference"]["calls"]) == 2
    entry = run([_doc(_png(), "a.png"), _doc(_png(90), "b.png")], criterion, examples[:2])
    assert not any("rule" in item["detail"]["unit"] for item in entry["items"])
    # A fast yes / no under mean: the readouts' pool, one answer's unit (its distribution).
    entry = run([_doc(_png(), "p.png")], {"name": "has a fence", "type": "llm", "options": {
        "model": solo, "mode": "fast", "answer": {"type": "label", "kind": "yesno"},
        "reference": {"combine": "mean"}}},
        [("rfeed0000000b", yes, "PASS"), ("rfeed0000000c", no, "FAIL"),
         ("rfeed0000000d", yes, "PASS")])
    pooled = entry["items"][0]["detail"]["unit"]
    assert "rule" not in pooled and set(pooled["distribution"]) == {"yes", "no"}
    assert len(entry["detail"]["reference"]["calls"]) == 2
    # A reasoned yes / no under all: one yes + no call; a value under any.
    said = iter([{"answer": "no", "confidence": 70, "reason": "none"}])
    entry = run([_doc(_png(), "p.png")], {"name": "has a meter", "type": "llm", "options": {
        "answer": {"type": "label", "kind": "yesno"}, "reference": {"combine": "all"}}},
        [("rfeed00000004", yes, "PASS"), ("rfeed00000005", no, "FAIL")])
    assert entry["items"][0]["detail"]["unit"]["rule"] == "worst"
    said = iter([{"value": "12345", "confidence": 90, "reason": "the account line"}])
    entry = run([_doc(_png(), "p.png")], {"name": "the account number", "type": "llm", "options": {
        "answer": {"type": "value"}, "reference": {}}}, [("rfeed00000006", found, "PASS")])
    assert entry["items"][0]["detail"]["unit"]["rule"] == "any"
    # A fast yes / no (one contrastive readout).
    entry = run([_doc(_png(), "p.png")], {"name": "has a gate", "type": "llm", "options": {
        "model": solo, "mode": "fast", "answer": {"type": "label", "kind": "yesno"},
        "reference": {}}}, [("rfeed00000007", yes, "PASS"), ("rfeed00000008", no, "FAIL")])
    assert entry["items"][0]["detail"]["unit"]["rule"] == "any"
    # An adaptive value whose guided readout is unsure: the escalation's guided reasoned calls.
    said = iter([{"value": "12345", "confidence": 90, "reason": "the account line"}])
    entry = run([_doc(_png(), "p.png")], {"name": "the meter number", "type": "llm", "options": {
        "model": solo, "mode": "adaptive", "answer": {"type": "value"}, "reference": {}}},
        [("rfeed00000009", found, "PASS"), ("rfeed0000000a", missing, "FAIL")])
    assert entry["detail"]["model"] == muse and entry["detail"]["reference"]["escalation_calls"]
    assert entry["items"][0]["detail"]["unit"]["rule"] == "any"


def test_a_fast_readout(schema_file, monkeypatch):
    """options.mode "fast" (one token, read from its probabilities): the
    result, ``detail.mode`` and the readout's ``detail.confidence``, alone and
    beside an explicit ``reasoned`` criterion, under ``mean`` across two
    documents too (``detail_llm_mean`` keeps ``mode``)."""
    from api.schemas import CriterionInput as C
    from inference import transport
    from models.registry import get_registry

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

    monkeypatch.setattr(transport, "_send", send)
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
    from inference import transport
    from models.registry import get_registry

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

    monkeypatch.setattr(transport, "_send", send)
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

    monkeypatch.setattr(transport, "_send", mixed_send)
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
# A criterion entry's `detail` shape depends on BOTH levels' rules and on whether its answer has
# a verdict -- never on `score` -- not on the top-level rule alone: the documents level keeps its
# chosen member's detail whole under any / worst / all -- a pages-level `mean` detail when the
# pages rule was `mean` -- and a label without a verdict (a choice / levels without
# pass.labels) keeps its first member's whole detail under `mean` too
# (analysis.aggregate.aggregate_level). So every pairing runs, `score` true and false, over two
# documents of two pages each (both levels combine two members), through the real producer,
# and each completed result is checked against the published schema.

_RULES = ("any", "worst", "all", "mean")
# A value answer's rules (vocabulary.ruleset.ANSWER_RULES["value"]): it keeps a member,
# never averages.
_PICK_RULES = ("any", "worst", "all")
# key -> (criterion name, its options, the rules it takes). `score: false` only leaves the
# overall (ZT-603), so the score: false runs use the same criteria — except a choice / levels,
# which run without `pass` there (`_NO_VERDICT`: no verdict, which needs score: false), a choice
# then by `mean` only. An llm hits or label answer (options.answer, `llm-<answer type or kind>`:
# its own aggregate branch, analysis.aggregate._answer_level) reports its count / label (the
# yesno locates where the answer is yes). `text` is a hits record (its default answer, every
# level a whole match record, `sum` its default), `text-rating` the closeness rating;
# `llm-rating-pass` a rating under its own pass block; only hits add (`sum`).
_AGGREGATE_TYPES = {
    "llm": ("has a meter", {"hint": "presence", "boxes": True}, _RULES),
    "llm-rating-pass": ("has a meter", {"hint": "presence", "boxes": True, "answer": {
        "type": "rating", "pass": {"min": 8, "marginal_min": 6}}}, _RULES),
    "llm-hits": ("how many meters", {"answer": {"type": "hits", "pass": {"min": 2}}}, _RULES + ("sum",)),
    "text": ("Net 30", {}, _RULES + ("sum",)),
    "text-rating": ("Net 30", {"answer": {"type": "rating"}}, _RULES),
    "detector": ("has bicycle", {}, _RULES),
    "cv": ("has text", {}, _RULES),
    "llm-yesno": ("has a meter", {"boxes": True, "answer": {"type": "label", "kind": "yesno"}}, _RULES),
    # A value: any / worst / all only (no mean, no sum); found on document 0's pages, not on
    # document 1's (the `model` fixture), so every rule keeps a found or a not-found member.
    "llm-value": ("the meter number", {"boxes": True, "answer": {"type": "value"}}, _PICK_RULES),
    "llm-value-number": ("the module watts", {"answer": {"type": "value", "format": "number"}}, _PICK_RULES),
    "llm-value-date": ("the statement date", {"answer": {"type": "value", "format": "date"}}, _PICK_RULES),
    "llm-choice": ("which document", {"answer": {
        "type": "label", "kind": "choice",
        "labels": ["utility bill", "permit", {"label": "other", "means": "anything else"}],
        "pass": {"labels": ["utility bill"]}}}, _RULES),
    "llm-levels": ("how legible", {"answer": {
        "type": "label", "kind": "levels", "levels": ["unreadable", "readable", "crisp"],
        "pass": {"labels": ["readable", "crisp"]}}},
        _RULES),
}
_UNJUDGED_MEAN_ONLY = {"llm-choice"}       # config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY
# The keys whose score: false runs send no `pass` — a choice / levels then has no verdict.
_NO_VERDICT = {"llm-choice", "llm-levels"}


def _ctype(key: str) -> str:
    """The criterion type (and result method) of an _AGGREGATE_TYPES key."""
    return key.split("-")[0]


def _answer_type(key: str) -> str:
    """The answer type an _AGGREGATE_TYPES key resolves to: its options.answer's, else its
    criterion type's default (vocabulary.taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION)."""
    from vocabulary import taxonomy

    answer = _AGGREGATE_TYPES[key][1].get("answer")
    return (
        answer["type"] if answer is not None
        else taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION[_ctype(key)])


def _reports_answer(key: str) -> bool:
    """An llm hits, label or value answer: `detail.answer`, never the rating's keys."""
    return _ctype(key) == "llm" and _answer_type(key) in ("hits", "label", "value")


def _hits_record(key: str) -> bool:
    """A text hits criterion: its detail is a whole match record at every level."""
    return _ctype(key) == "text" and _answer_type(key) == "hits"


def _verdict(key: str, scored: bool) -> bool:
    """Whether the key's run under ``score`` has a verdict: always, but for a choice / levels
    under ``score: false`` (`_NO_VERDICT`: sent without `pass`)."""
    return scored or key not in _NO_VERDICT


def _options(key: str, verdict: bool) -> dict:
    """The key's options, a choice's / levels' `pass` dropped when it has no verdict."""
    options = _AGGREGATE_TYPES[key][1]
    if not verdict:
        options = {**options, "answer": {k: v for k, v in options["answer"].items() if k != "pass"}}
    return options


def _rules(key: str, verdict: bool) -> tuple:
    return ("mean",) if not verdict and key in _UNJUDGED_MEAN_ONLY else _AGGREGATE_TYPES[key][2]


def _rule_matrix():
    for type_ in _AGGREGATE_TYPES:
        for scored in (True, False):
            rules = _rules(type_, _verdict(type_, scored))
            for pages in rules:
                for documents in rules:
                    yield pytest.param(
                        type_, pages, documents, scored,
                        id=f"{type_}-pages_{pages}-documents_{documents}-{'scored' if scored else 'unscored'}")
    # A document-scope text criterion: one unit per document, so only the documents level.
    for type_ in ("text", "text-rating"):
        for documents in _AGGREGATE_TYPES[type_][2]:
            for scored in (True, False):
                yield pytest.param(
                    type_, None, documents, scored,
                    id=f"{type_}_document_scope-documents_{documents}-{'scored' if scored else 'unscored'}")


def _pairing(type_: str, pages, documents: str, scored: bool, verdict=None) -> dict:
    """The result of one pairing: the `type_` criterion of _AGGREGATE_TYPES
    over two copies of a two-page invoice (`pages` None: document scope) — with a verdict
    unless ``verdict`` says otherwise (default: ``_verdict``)."""
    from api.schemas import CriterionInput as C

    name = _AGGREGATE_TYPES[type_][0]
    options = _options(type_, _verdict(type_, scored) if verdict is None else verdict)
    if pages is None:
        options = {**options, "scope": "document", "aggregate": {"documents": documents}}
    else:
        options = {**options, "aggregate": {"pages": pages, "documents": documents}}
    pdf = (DOCS / "invoice_two_page.pdf").read_bytes()
    return _run([_doc(pdf, "a.pdf"), _doc(pdf, "b.pdf")],
                [C(name=name, type=_ctype(type_), score=scored, options=options)])


def _units_of(entry: dict) -> list:
    """Every `detail.unit` in a criterion entry: its own, each member's in its aggregate
    block (and their members', nested), every unit's own."""
    detail = entry["detail"] or {}
    found = [detail.get("unit"), *((detail.get("aggregate") or {}).get("units") or {}).values()]
    found += [(unit["detail"] or {}).get("unit") for unit in entry["items"]]
    out = []
    while found:
        unit = found.pop()
        if unit is not None:
            out.append(unit)
            found.extend((unit.get("units") or {}).values())
    return out


def _check_buckets(entry: dict) -> None:
    """What JSON Schema cannot state (it compares no two keys): every bucket list in a
    `detail.unit` -- a unit's own, every bucket kept -- runs upward by `lo`, each bucket's `hi`
    null or >= its `lo` (an interval may straddle the points beside it: a measured group), and
    holds the whole mass (rounded to units.settings.DETAIL_FLOAT_DECIMALS)."""
    for unit in _units_of(entry):
        buckets = unit.get("distribution")
        if not isinstance(buckets, list):
            continue
        assert buckets, unit
        for b in buckets:
            assert b["hi"] is None or b["hi"] >= b["lo"], buckets
        for a, b in zip(buckets, buckets[1:]):
            assert b["lo"] >= a["lo"], buckets
        assert abs(sum(b["p"] for b in buckets) - 1) < 0.01, buckets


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
    # Keyed on the resolved answer type (options.answer is always resolved on llm and text).
    answer_type = entry["options_used"].get("answer", {"type": "rating"})["type"]
    assert answer_type == _answer_type(type_), entry["options_used"]
    if entry["method"] == "llm" and answer_type in ("hits", "label", "value"):
        # An llm hits / label / value answer kept its own shape: `answer`, rebuilt at both levels, no rating keys.
        assert "answer" in entry["detail"] and "confidence" not in entry["detail"], sorted(entry["detail"])
        assert (entry["score"] in (1, 10)) if _verdict(type_, scored) else entry["score"] is None
        assert entry["verdict"] != "MARGINAL"
    # score: false withholds nothing: a criterion with a verdict reports it, whatever `scored` says.
    assert (entry["verdict"] is not None) is _verdict(type_, scored), (entry["verdict"], scored)
    _check_buckets(entry)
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


# Hand-built units, one per answer type, each valid on its own (unit_detail + unit_detail_values;
# checked in _wrong_details): a near miss swaps one in where the option's answer type differs.
_OTHER_UNITS = {
    "rating": {"type": "hits", "point": 2, "censored": False,
               "distribution": [{"lo": 2, "hi": 2, "p": 1.0}], "bands": {"PASS": 1.0, "FAIL": 0.0, "unsettled": 0.0}},
    "hits": {"type": "rating", "point": 8, "distribution": [{"lo": 8, "hi": 8, "p": 1.0}],
             "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.0}},
    "label": {"type": "rating", "point": 8, "distribution": [{"lo": 8, "hi": 8, "p": 1.0}],
              "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.0}},
}
# Bands another unit type carries, never this one's (unit_detail_values).
_WRONG_BANDS = {
    "rating": {"PASS": 1.0, "FAIL": 0.0},                               # a label's: no `unsettled`
    "hits": {"PASS": 0.5, "MARGINAL": 0.5},                             # no FAIL
    "label": {"PASS": 1.0, "FAIL": 0.0, "unsettled": 0.0},              # a rating's
}


def _wrong_value_details(schema_file, type_: str) -> Dict[str, dict]:
    """A value answer's real pairings (any / worst / all only: always the whole shape, a member
    kept), checked valid, then changed into what the producer never emits: why -> the result."""
    name = _AGGREGATE_TYPES[type_][0]
    runs = {
        "any": _pairing(type_, "any", "any", True),          # document 0 (found), its first page
        "worst": _pairing(type_, "worst", "all", True),      # document 1 (not found), its first page
        "score_false": _pairing(type_, "any", "worst", False),
    }
    for label, result in runs.items():
        assert _result_errors(schema_file, result) == [], label
    entries = {label: _entries(result)[name] for label, result in runs.items()}
    found = entries["any"]
    fmt = found["options_used"]["answer"]["format"]
    assert found["detail"]["answer"]["found"] is True and entries["worst"]["detail"]["answer"]["found"] is False
    assert found["detail"]["aggregate"]["from"] == "document 0" and entries["worst"]["detail"]["aggregate"]["from"] == "document 1"

    def changed(label: str, *, item_detail=None, **entry) -> dict:
        result = copy.deepcopy(runs[label])
        target = _entries(result)[name]
        target.update(copy.deepcopy(entry))
        if item_detail is not None:
            target["items"][0]["detail"] = item_detail
        return result

    detail = found["detail"]
    answer = detail["answer"]
    item = found["items"][0]["detail"]
    other_value = "abc" if fmt != "text" else 12
    wrong_value = {"number": "1,200", "date": "02/29/2024", "text": 7}[fmt]
    return {
        "a value entry under a pages `mean`":
            changed("any", aggregate_used={**found["aggregate_used"], "pages": "mean"}),
        "a value entry under a documents `sum`":
            changed("any", aggregate_used={**found["aggregate_used"], "documents": "sum"}),
        "a value level under `mean`":
            changed("any", detail={**detail, "aggregate": {**detail["aggregate"], "rule": "mean"}}),
        "a value `answer` of another type": changed("any", detail={**detail, "answer": {**answer, "type": "hits"}}),
        "a value `answer` carrying a label kind": changed("any", detail={**detail, "answer": {**answer, "kind": "yesno"}}),
        "a value `answer` of another format": changed("any", detail={**detail, "answer": {
            **answer, "format": next(f for f in ("text", "number", "date") if f != fmt)}}),
        "a value `answer` found with no value": changed("any", detail={**detail, "answer": {**answer, "value": None}}),
        "a value `answer` not found with a value": changed("worst", detail={
            **entries["worst"]["detail"], "answer": {**entries["worst"]["detail"]["answer"], "value": "x"}}),
        f"a {fmt} value of another JSON type": changed("any", detail={**detail, "answer": {**answer, "value": other_value}}),
        f"a {fmt} value as no {fmt} writes it": changed("any", detail={**detail, "answer": {**answer, "value": wrong_value}}),
        "a value `answer` from a mixed source": changed("any", detail={**detail, "answer": {**answer, "source": "mixed"}}),
        "a value `answer` confidence over 100": changed("any", detail={**detail, "answer": {**answer, "confidence": 250}}),
        "a value `answer` with an undeclared key": changed("any", detail={**detail, "answer": {**answer, "count": 1}}),
        "a value detail carrying the rating's `hint`": changed("any", detail={**detail, "hint": "auto"}),
        "a value detail without its `answer`": changed("any", detail={k: v for k, v in detail.items() if k != "answer"}),
        "a value unit carrying a distribution": changed("any", item_detail={**item, "unit": {
            **item["unit"], "distribution": [{"lo": 1, "hi": 1, "p": 1.0}]}}),
        "a value unit carrying bands": changed("any", item_detail={**item, "unit": {**item["unit"], "bands": None}}),
        "a value unit of another format": changed("any", item_detail={**item, "unit": {
            **item["unit"], "format": next(f for f in ("text", "number", "date") if f != fmt)}}),
        "a value unit without `found`": changed("any", item_detail={**item, "unit": {
            k: v for k, v in item["unit"].items() if k != "found"}}),
        "a value level under `mean`": changed("any", detail={**detail, "unit": {**detail["unit"], "rule": "mean"}}),
        "a nested value unit of another type": changed("any", detail={**detail, "aggregate": {
            **detail["aggregate"], "units": {**detail["aggregate"]["units"], "document 0": {
                **detail["aggregate"]["units"]["document 0"], "units": {
                    "item 0": {"type": "rating", "point": 8, "distribution": [{"lo": 8, "hi": 8, "p": 1.0}],
                               "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.0}}}}}}}),
        "the whole shape without naming the kept member (`from` null)":
            changed("any", detail={**detail, "aggregate": {**detail["aggregate"], "from": None}}),
    }


def _wrong_details(schema_file, type_: str) -> Dict[str, dict]:
    """The real pairings of a `type_` criterion, checked valid -- the two
    shapes under the rule that makes each, and the two the old rule-based
    choice refused (a text hits record: every level whole, a mean / sum
    built with `from` null; a type that adds: its `sum` too) -- then changed
    into what the producer never emits: why -> the changed result. A value answer (no mean:
    one shape) has its own (``_wrong_value_details``)."""
    from api.criterion_specs import specs

    if _answer_type(type_) == "value":
        return _wrong_value_details(schema_file, type_)
    name = _AGGREGATE_TYPES[type_][0]
    ctype = _ctype(type_)
    answer_type = _answer_type(type_)
    whole_only = whole_only_keys(specs()[ctype])
    adds = "sum" in _AGGREGATE_TYPES[type_][2]
    no_verdict = type_ in _NO_VERDICT
    runs = {
        "mean": _pairing(type_, "any", "mean", True),       # a judged mean: stable keys, `from` null
        "kept": _pairing(type_, "mean", "any", True),       # a documents `any` of pages means: kept whole
        "whole": _pairing(type_, "any", "any", True),       # the full shape, `from` the chosen document
        # score: false with a verdict: the same shapes as score: true (the stable keys under mean).
        "score_false_mean": _pairing(type_, "any", "mean", False, verdict=True),
    }
    if no_verdict:
        # A choice / levels without pass.labels: the full shape under `mean`, `from` set (a choice
        # takes mean only).
        runs["no_verdict"] = _pairing(type_, _rules(type_, False)[0], "mean", False, verdict=False)
    if adds:
        runs["sum"] = _pairing(type_, "sum", "sum", True)   # hits: one combined record / answer, `from` null
    for label, result in runs.items():
        assert _result_errors(schema_file, result) == [], label
    entries = {label: _entries(result)[name] for label, result in runs.items()}
    detail = {label: entry["detail"] for label, entry in entries.items()}
    assert {entry["options_used"].get("answer", {}).get("type", "rating")
            for entry in entries.values()} == {answer_type}
    hits_record = _hits_record(type_)
    if hits_record:
        # A text hits record is whole at every level: mean / sum build one (`from` null, under
        # score: false too), any keeps a member's (`from` names it) -- text_unit_entry.
        assert all(set(whole_only) <= set(d) for d in detail.values()), {k: sorted(d) for k, d in detail.items()}
        assert all(detail[k]["aggregate"]["from"] is None for k in ("mean", "sum", "score_false_mean"))
        assert detail["kept"]["aggregate"]["from"] and detail["whole"]["aggregate"]["from"]
    else:
        # The two shapes the old choice (by the top-level rule alone) refused.
        assert detail["kept"]["aggregate"]["rule"] == "any" and not set(whole_only) & set(detail["kept"])
        assert detail["mean"]["aggregate"]["from"] is None
        # score: false changes no shape: its mean is the stable keys, `from` null.
        assert detail["score_false_mean"]["aggregate"]["rule"] == "mean"
        assert not set(whole_only) & set(detail["score_false_mean"])
        assert detail["score_false_mean"]["aggregate"]["from"] is None
        if no_verdict:
            assert detail["no_verdict"]["aggregate"]["rule"] == "mean"
            assert set(whole_only) <= set(detail["no_verdict"]) and detail["no_verdict"]["aggregate"]["from"]
    if adds and not hits_record:
        # An llm hits judged `sum`: the stable keys, `from` null (llm_mean_detail_aggregate).
        assert detail["sum"]["aggregate"]["rule"] == "sum" and detail["sum"]["aggregate"]["from"] is None
        assert not set(whole_only) & set(detail["sum"])

    mean_keys = set(schema_file.defs[f"detail_{ctype}_mean"]["properties"])
    typed = _reports_answer(type_)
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
        if answer_type == "label":
            other = next(k for k in ("yesno", "choice", "levels") if k != whole_answer["kind"])
            value_changes = {
                "a typed `answer` of another answer type": {"type": "hits"},
                "a typed `answer` of another label kind": {"kind": other},
                "a typed `answer` from an unknown source": {"source": "guess"},
                "a typed `answer` read out some other way": {"readout": "hex"},
                "a typed `answer` confidence over 100": {"confidence": 250},
            }
            unit_change = ("a typed unit's `answer` of another label kind", {"kind": other})
        else:
            value_changes = {
                "a hits `answer` of another answer type": {"type": "label"},
                "a hits `answer` carrying a label kind": {"kind": "yesno"},
                "a hits `answer` from an unknown source": {"source": "guess"},
                "a hits `answer` read out as letters": {"readout": "letters"},
                "a hits `answer` confidence over 100": {"confidence": 250},
                "a hits `answer` with a negative count": {"count": -1},
                "a hits `answer` posting no readout": {"calls": 0},
            }
            unit_change = ("a hits unit's `answer` of another answer type", {"type": "label"})
        for why, change in value_changes.items():
            answer_keys[why] = changed("whole", detail={**detail["whole"], "answer": {**whole_answer, **change}})
        answer_keys[unit_change[0]] = changed(
            "whole", item_detail={**first_item, "answer": {**first_item["answer"], **unit_change[1]}})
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
    # detail.unit (unit_type_entry, unit_detail_values): its type is the option's answer type -- the
    # entry's, a member's in the block (nested too), a unit's; a unit carries its own distribution
    # and that type's bands, numbers in range; a level its rule and point (a label level also the
    # distribution and P(pass) its rule read), never a combined distribution, bands or `passing`.
    level = detail["whole"]["unit"]                 # the documents any's result
    own = first_item["unit"]                        # a unit's own
    other_unit = _OTHER_UNITS[answer_type]
    unit_schema = schemas.standalone({"allOf": [{"$ref": "#/$defs/unit_detail"},
                                                {"$ref": "#/$defs/unit_detail_values"}]}, schema_file.defs)
    assert schemas.validate(unit_schema, other_unit) == [], other_unit
    assert (level["type"], level["rule"], own["type"]) == (answer_type, "any", answer_type), (level, own)
    assert "rule" not in own and own["bands"] is not None, own
    members = detail["whole"]["aggregate"]["units"]
    member = next(iter(members))
    # Two-page documents: each member is a pages level, its pages' own units nested under it.
    assert set(members[member]["units"]) and "rule" in members[member], members[member]
    page = next(iter(members[member]["units"]))

    def with_own(**changes) -> dict:
        return changed("whole", item_detail={**first_item, "unit": {**own, **changes}})

    def with_level(**changes) -> dict:
        return changed("whole", detail={**detail["whole"], "unit": {**level, **changes}})

    unit_keys = {
        "a `detail.unit` of another answer type":
            changed("whole", detail={**detail["whole"], "unit": other_unit}),
        "a member's unit (`aggregate.units`) of another answer type":
            changed("whole", detail={**detail["whole"], "aggregate": block(
                "whole", units={**members, member: other_unit})}),
        "a nested member's unit of another answer type":
            changed("whole", detail={**detail["whole"], "aggregate": block("whole", units={
                **members, member: {**members[member], "units": {**members[member]["units"], page: other_unit}}})}),
        "a unit's own `detail.unit` of another answer type":
            changed("whole", item_detail={**first_item, "unit": other_unit}),
        "a unit's own `detail.unit` with another type's bands": with_own(bands=_WRONG_BANDS[answer_type]),
        "a unit's own band over 1": with_own(bands={**own["bands"], "PASS": 1.5}),
        "a unit's own `detail.unit` without its distribution":
            changed("whole", item_detail={**first_item, "unit": {k: v for k, v in own.items() if k != "distribution"}}),
        "a unit's own `detail.unit` tagged with a rule": with_own(rule="any"),
        "the entry's `detail.unit` carrying its members (`units`)": with_level(units=members),
        "a `detail.unit` carrying a passing distribution": with_level(
            passing=[{"lo": 0, "hi": 0, "p": 0.5}, {"lo": 1, "hi": 1, "p": 0.5}]),
        "a level under a rule its type does not take": with_level(rule="all"),
    }
    if answer_type == "label":
        labels = list(own["distribution"])
        unit_keys["a label level without its distribution"] = changed(
            "whole", detail={**detail["whole"], "unit": {k: v for k, v in level.items() if k != "distribution"}})
        unit_keys["a label distribution probability over 1"] = with_level(distribution={k: 1.5 for k in labels})
        unit_keys["a label unit of another kind"] = with_level(
            kind=next(k for k in ("yesno", "choice", "levels") if k != level["kind"]))
        unit_keys["a nested label unit of another kind"] = changed("whole", detail={**detail["whole"], "aggregate": block(
            "whole", units={**members, member: {**members[member], "units": {
                **members[member]["units"],
                page: {**members[member]["units"][page],
                       "kind": next(k for k in ("yesno", "choice", "levels") if k != level["kind"])}}}})})
    else:
        unit_keys["a level carrying a combined distribution"] = with_level(distribution=own["distribution"])
        unit_keys["a level carrying bands"] = with_level(bands=own["bands"])
        unit_keys["a bucket probability over 1"] = with_own(
            distribution=[{**own["distribution"][0], "p": 1.5}, *own["distribution"][1:]])
        unit_keys["a bucket without its `hi`"] = with_own(
            distribution=[{k: v for k, v in own["distribution"][0].items() if k != "hi"}, *own["distribution"][1:]])
    if answer_type == "rating":
        unit_keys["a rating point off the 1-10 scale"] = with_level(point=11)
        unit_keys["a rating level under `sum`"] = with_level(rule="sum")
    if answer_type == "hits":
        unit_keys["a hits level without `censored`"] = changed(
            "whole", detail={**detail["whole"], "unit": {k: v for k, v in level.items() if k != "censored"}})
        unit_keys["a negative hits point"] = with_level(point=-1)
    if not adds:
        # A rating or a label never adds (no_sum_entry; llm_answer_entry, text_unit_entry).
        unit_keys[f"a {type_} entry under `sum`"] = changed(
            "whole", aggregate_used={**entries["whole"]["aggregate_used"], "pages": "sum"})
    if hits_record:
        return {
            **unit_keys,
            "the stable-keys shape under hits":
                changed("mean", detail={k: v for k, v in detail["mean"].items() if k in mean_keys}),
            "a hits `mean` with `from` set":
                changed("mean", detail={**detail["mean"], "aggregate": block("mean", **{"from": "document 0"})}),
            "a hits `sum` with `from` set":
                changed("sum", detail={**detail["sum"], "aggregate": block("sum", **{"from": "document 0"})}),
            "a hits `any` with `from` null":
                changed("whole", detail={**detail["whole"], "aggregate": block("whole", **{"from": None})}),
            "a hits record without `count`":
                changed("mean", detail={k: v for k, v in detail["mean"].items() if k != "count"}),
            "a hits record without `pass_min`":
                changed("mean", detail={k: v for k, v in detail["mean"].items() if k != "pass_min"}),
            "a text-rating entry under `sum`":
                changed("sum", options_used={**entries["sum"]["options_used"],
                                             "answer": {"type": "rating", "pass": {"min": 7, "marginal_min": 4}}}),
            "the full shape without one of its whole-only keys":
                changed("whole", detail={k: v for k, v in detail["whole"].items() if k != whole_only[0]}),
            "an aggregate block on a unit's own detail":
                changed("whole", item_detail={**first_item, "aggregate": detail["whole"]["aggregate"]}),
        }
    if adds:
        # An llm hits judged `sum` IS the stable keys with `from` null; naming a member is not.
        under_sum = ("the stable-keys shape under `sum` with `from` set",
                     changed("mean", detail={**detail["mean"], "aggregate": block(
                         "mean", rule="sum", **{"from": "document 0"})}))
    else:
        under_sum = ("the stable-keys shape under `sum`",
                     changed("mean", detail={**detail["mean"], "aggregate": block("mean", rule="sum")}))
    return {
        **answer_keys,
        **unit_keys,
        # Its keys.
        "the full shape without one of its whole-only keys":
            changed("whole", detail={k: v for k, v in detail["whole"].items() if k != whole_only[0]}),
        "a whole-only key added to the stable-keys shape":
            changed("mean", detail={**detail["mean"], whole_only[0]: detail["whole"][whole_only[0]]}),
        f"`{stray}` added to the stable-keys shape":
            changed("mean", detail={**detail["mean"], stray: {}}),
        # Its own aggregate block.
        "a judged `mean` (`from` null) in the full shape":
            changed("mean", detail={**detail["whole"], "aggregate": detail["mean"]["aggregate"]}),
        under_sum[0]: under_sum[1],
        "the stable-keys shape chosen by any at the pages level":
            changed("kept", detail={**detail["kept"], "aggregate": block("kept", level="pages")}),
        # The entry it is in.
        **({"the stable-keys shape for a label without a verdict":
                changed("no_verdict", detail=detail["mean"])} if no_verdict else {}),
        "a stable-keys document chosen when the pages rule was not `mean`":
            changed("whole", detail={**detail["kept"], "aggregate": detail["whole"]["aggregate"]}),
        "a judged `mean` keeping one member's whole detail (`from` set)":
            changed("mean", detail={**detail["whole"], "aggregate": block("mean", **{"from": "document 0"})}),
        "a score: false `mean` keeping one member's whole detail (`from` set)":
            changed("score_false_mean", detail={**detail["whole"], "aggregate": block(
                "score_false_mean", **{"from": "document 0"})}),
        "a score: false entry with a verdict reporting none":
            changed("score_false_mean", score=None, verdict=None),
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
    """A judged pages `mean` under documents `documents` (any / worst /
    all) over two documents of different lengths, `first` then `second`."""
    from api.schemas import CriterionInput as C

    name = _AGGREGATE_TYPES[type_][0]
    options = {**_options(type_, True), "aggregate": {"pages": "mean", "documents": documents}}
    return _run([_doc((DOCS / first).read_bytes(), "a.pdf"), _doc((DOCS / second).read_bytes(), "b.pdf")],
                [C(name=name, type=_ctype(type_), score=True, options=options)])


@pytest.mark.parametrize("type_", [t for t in _AGGREGATE_TYPES if "mean" in _AGGREGATE_TYPES[t][2]])
def test_a_one_page_document_is_kept_whole_under_a_pages_mean(schema_file, model, detector, type_):
    """The one pairing where both shapes are real: under a judged pages
    `mean`, a documents-level any / worst / all keeps the chosen document's
    answer whole -- a pages-level `mean` (stable keys) for a two-page
    document, but its page's own full detail for a one-page document, which
    `mean` passes straight through. Each rule and order is checked against
    the schema, and the shape against the document `from` names; which
    document a rule chooses depends on the scores, so the full shape is
    required somewhere across the three rules, not under each."""
    from api.criterion_specs import specs

    name = _AGGREGATE_TYPES[type_][0]
    whole_only = set(whole_only_keys(specs()[_ctype(type_)]))
    # A text hits pages mean is itself a whole match record (analysis.aggregate._hits_level).
    hits_record = _hits_record(type_)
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
            if hits_record:
                assert whole and detail["aggregate"]["from"] in ("document 0", "document 1"), where
            else:
                assert whole == (detail["aggregate"]["from"] == one_page), (where, detail["aggregate"])
            shapes.add("whole" if whole else "mean")
    # Both shapes really ran: the one-page document was chosen at least once (a text hits record:
    # only the whole shape exists).
    assert shapes == ({"whole"} if hits_record else {"whole", "mean"}), f"{type_}: only {shapes}"


@pytest.mark.parametrize("pages, kept", [("any", 1), ("worst", 0), ("all", 0), (None, 0)])
def test_a_value_headline_answer_sits_on_its_entry(schema_file, monkeypatch, pages, kept):
    """The Operations Assistant reads ``per_criterion_scores[<name>].detail.answer`` — on the
    criterion's OWN entry, beside its reason, score, verdict and confidence, all of ONE page (the
    kept member, ``detail.aggregate.from``) — over two pages of one document where only the
    SECOND finds the value (``pages`` None: a one-page document, its own answer, no aggregate);
    the whole result valid against the published schema, ``schema_version`` 3."""
    import config
    from analysis import pipeline
    from api.schemas import CriterionInput as C
    from inference import transport
    from usage import attribution

    async def send(prompt):
        assert config.VALUE_INSTRUCTION in _prompt_text(prompt)
        item = (attribution.unit_var.get() or {}).get("item")
        value = "12345678" if item == 1 else None
        body = {"value": value, "confidence": 70 + item, "reason": f"page {item}: {value or 'none'}"}
        return {"choices": [{"message": {"content": json.dumps(body)}}]}

    monkeypatch.setattr(transport, "_send", send)
    name = "the meter number"
    options = {"answer": {"type": "value"}, **({"aggregate": {"pages": pages}} if pages else {})}
    doc = (_doc((DOCS / "invoice_two_page.pdf").read_bytes(), "bill.pdf") if pages
           else _doc((DOCS / "invoice_native.pdf").read_bytes(), "bill.pdf"))
    result = check_result(schema_file, _run([doc], [C(name=name, options=options)]))
    assert result["schema_version"] == pipeline.SCHEMA_VERSION == 3
    entry = _entries(result)[name]
    answer = entry["detail"]["answer"]
    page = entry["items"][kept]
    assert answer == page["detail"]["answer"]
    assert (answer["type"], answer["format"]) == ("value", "text")
    assert (answer["value"], answer["found"]) == (("12345678", True) if kept == 1 else (None, False))
    assert (entry["confidence"], entry["verdict"], entry["score"]) == (
        answer["confidence"], page["verdict"], page["score"]) == (
        70 + kept, "PASS" if kept == 1 else "FAIL", 10 if kept == 1 else 1)
    assert entry["reason"].endswith(f"page {kept}: {answer['value'] or 'none'}")
    if pages is None:
        assert "aggregate" not in entry["detail"] and len(entry["items"]) == 1
    else:
        assert entry["detail"]["aggregate"]["from"] == f"item {kept}" and len(entry["items"]) == 2


# -- (b) the artifact routes ---------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The collection's request bodies are requests this build accepts
# ---------------------------------------------------------------------------

COLLECTION_PATH = SERVICE_DIR / "classifier.postman_collection.json"
# An empty collection variable gets a value of its own shape (a job / reference id, base64).
_STAND_INS = {"jobId": "0123456789ab", "referenceId": "r0123456789ab",
              "invoice_native_b64": "aGVsbG8="}


def _postman_requests():
    """``(name, method, path, body)`` for every POST /assess, POST /assess/validate, POST
    /references and PATCH /references/:referenceId item, the body as the service builds it: a
    raw JSON body
    parsed, a multipart form turned into the request the endpoint makes of it (a file part a
    base64 document, ``criteria`` / ``references`` / … parsed) — collection variables filled
    in."""
    import re

    data = postman.load(COLLECTION_PATH)
    variables = {v["key"]: v.get("value") or _STAND_INS.get(v["key"], "x")
                 for v in data.get("variable", [])}

    def fill(text: str) -> str:
        return re.sub(r"\{\{(\w+)\}\}", lambda m: str(variables.get(m.group(1), "x")), text)

    def walk(items, path=()):
        for item in items:
            if "item" in item:
                yield from walk(item["item"], path + (item["name"],))
            else:
                yield " / ".join(path + (item["name"],)), item

    for name, item in walk(data["item"]):
        request = item["request"]
        path = (request["url"]["raw"] if isinstance(request["url"], dict) else request["url"])
        path = path.split("}}", 1)[-1]
        method, body = request["method"], request.get("body") or {}
        if not ((method == "POST" and path.endswith(("/assess", "/assess/validate", "/references")))
                or (method == "PATCH" and "/references/" in path)):
            continue
        if body.get("mode") == "raw":
            yield name, method, path, json.loads(fill(body["raw"]))
            continue
        fields = [f for f in body.get("formdata") or [] if not f.get("disabled")]
        out: dict = {}
        if path.endswith("/assess"):
            out["documents"] = [
                {"type": "base64", "data": "aGVsbG8=", "filename": "x.png"}
                if f["key"] == "file" else {"type": "text", "data": fill(f["value"])}
                for f in fields if f["key"] in ("file", "text")]
            for f in fields:
                value = fill(f.get("value", "")).strip()
                if f["key"] == "criteria":
                    out["criteria"] = json.loads(value)
                elif f["key"] == "references":
                    out["references"] = "auto" if value == "auto" else json.loads(value)
                elif f["key"] == "model":
                    out["model"] = value
        else:
            for f in fields:
                key, value = f["key"], fill(f.get("value", ""))
                if key == "file":
                    out["document"] = {"type": "base64", "data": "aGVsbG8=", "filename": "x.png"}
                elif key in ("criteria", "breakdown", "regions"):
                    out[key] = json.loads(value)
                elif key in ("page", "from_job_item"):
                    out[key] = int(value)
                elif key == "tags":
                    out[key] = json.loads(value) if value.lstrip().startswith("[") else [value]
                else:
                    out[key] = value
        yield name, method, path, out


def test_every_postman_body_is_a_request_this_build_accepts():
    """Every ``/assess``, ``/assess/validate`` and ``/references`` item body validates through
    the request model the endpoint validates it with (``AssessRequest``,
    ``AssessValidateRequest``, ``ReferenceRequest``, ``ReferencePatch``) — its options, the model
    rules included. ``unit-tests/apidocs``
    checks the bodies against the JSON schemas, which leave a criterion's ``options`` open,
    so a key at its old place (``options.refine`` → ``options.boxes.refine``) is caught only
    here."""
    from pydantic import ValidationError

    from api.reference_schemas import ReferencePatch, ReferenceRequest
    from api.schemas import AssessRequest, AssessValidateRequest
    from common import validation

    options = []
    for name, method, path, body in _postman_requests():
        model = (AssessRequest if path.endswith("/assess") else
                 AssessValidateRequest if path.endswith("/assess/validate") else
                 ReferenceRequest if method == "POST" else ReferencePatch)
        try:
            model.model_validate(body)
        except ValidationError as exc:
            pytest.fail(f"{name}: {validation.validation_message(exc)}")
        options += [c.get("options") or {} for c in body.get("criteria") or []]
    assert len(options) >= 50
    # The box loop's object shape is exercised: the fast item, a loop setting, a reference
    # step, a criterion guided with the defaults.
    boxes = [o["boxes"] for o in options if isinstance(o.get("boxes"), dict)]
    references = [o["reference"] for o in options if isinstance(o.get("reference"), dict)]
    assert any(b.get("mode") == "fast" for b in boxes)
    assert any(b.get("refine") == "marks" for b in boxes)
    assert any((r.get("boxes") or {}).get("ask") is True for r in references)
    assert {} in references


def test_the_body_guard_refuses_a_loop_setting_outside_boxes():
    from api.schemas import AssessRequest

    (name, _, _, body) = next(r for r in _postman_requests()
                              if r[0].startswith("POST /assess — JSON, box loop — fast mode"))
    old = copy.deepcopy(body)
    old["criteria"][0]["options"]["refine"] = old["criteria"][0]["options"]["boxes"].pop("refine")
    with pytest.raises(Exception, match="options.refine: Extra inputs are not permitted"):
        AssessRequest.model_validate(old)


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


# -- (b) POST /assess/validate ------------------------------------------------------------------


class _ReferenceStore:
    """``api.assess``'s reference store, stubbed: ``get`` by id, ``list`` for the auto pool."""

    def __init__(self, refs):
        self.refs = {r.id: r for r in refs}

    async def get(self, ref_id):
        return self.refs.get(ref_id)

    async def list(self, **_):
        return list(self.refs.values()), len(self.refs)


def _stored_reference(rid: str, **entries):
    """A ready reference whose usable criteria are ``entries`` (name → its stored answer and
    the options it was recorded under)."""
    from references.model import Reference

    criteria = {}
    for name, (answer, options) in entries.items():
        criteria[name] = {
            "usable": True, "guides": True, "region_source": "whole_page", "regions": [],
            "composite": "c.x.jpg",
            "expected": {"answer": answer, "verdict": "PASS", "score": 9, "reason": None,
                         "reason_source": None, "source": "pipeline"},
            "input": {"name": name, "type": "llm", "options": dict(options)},
        }
    return Reference(id=rid, status="ready", source_kind="document", created_at="", updated_at="",
                     title="t", record={"page": {}, "criteria": criteria})


def test_the_dry_run(schema_file, app_client, monkeypatch):
    """Real POST /assess/validate answers against the endpoint's schemas: every readout shape
    (a rating's digits, letters, digits, codes, a hits count's digit and number, a value
    written, a reasoned null), a criterion no model answers, the references plan — explicit
    ids with an example and a skipped one, inherited criteria, auto's pool — every Postman
    item's body, a 400 and a 415 (the generic error)."""
    from api import assess as assess_api
    from models import registry as models_registry

    previous = models_registry.use_registry(models_registry.load_registry())
    try:
        rid = _STAND_INS["referenceId"]
        yesno = {"type": "label", "kind": "yesno"}
        monkeypatch.setattr(assess_api, "reference_registry", _ReferenceStore([_stored_reference(
            rid, **{"has a house": ({"type": "rating", "score": 9}, {"hint": "presence"}),
                    "has a meter": ({"type": "label", "kind": "yesno", "label": "yes"},
                                    {"answer": yesno})})]))
        path = "/assess/validate"
        fast = {"model": "qwen3.8-solo", "mode": "fast"}
        body = {"criteria": [
            {"name": "rating", "options": fast},
            {"name": "yesno", "options": {**fast, "answer": yesno}},
            {"name": "letters as digits", "score": False, "options": {**fast, "answer": {
                "type": "label", "kind": "choice", "labels": ["A", "B", "C"]}}},
            {"name": "codes", "options": {**fast, "answer": {
                "type": "label", "kind": "choice", "labels": [f"u{i}" for i in range(60)],
                "pass": {"labels": ["u0"]}}}},
            {"name": "count", "options": {**fast, "mode": "adaptive",
                                          "answer": {"type": "hits", "up_to": 5}}},
            {"name": "count digit", "options": {"model": "qwen3.5-4b", "mode": "fast",
                                                "answer": {"type": "hits", "up_to": 9}}},
            {"name": "value", "options": {**fast, "answer": {"type": "value", "format": "date"}}},
            {"name": "reasoned", "options": {"hint": "presence", "boxes": True}},
            {"name": "Net 30", "type": "text"},
        ]}
        out = check(schema_file, "POST", path, app_client.post(path, json=body))
        kinds = {c["name"]: (c["readout"] or {}).get("kind") for c in out["criteria"]}
        assert kinds == {"rating": "digits", "yesno": "letters", "letters as digits": "digits",
                         "codes": "codes", "count": "number", "count digit": "digit",
                         "value": "written", "reasoned": None, "Net 30": None}
        assert out["references"] is None
        guided = {"criteria": [
            {"name": "has a house", "options": {"reference": {}}},
            {"name": "has a meter", "options": {"reference": {}}},
        ], "references": [rid]}
        out = check(schema_file, "POST", path, app_client.post(path, json=guided))
        plan = out["references"]["criteria"]
        assert [e["criterion"] for e in plan["has a house"]["examples"]] == ["has a house"]
        assert plan["has a meter"]["examples"] == [] and len(plan["has a meter"]["skipped"]) == 1
        inherited = check(schema_file, "POST", path, app_client.post(path, json={"references": [rid]}))
        assert inherited["references"]["inherited"] is True
        auto = {**guided, "references": {"auto": True}}
        out = check(schema_file, "POST", path, app_client.post(path, json=auto))
        assert out["references"]["pool"] == [rid]
        items = [item_body for _, _, item_path, item_body in _postman_requests()
                 if item_path.endswith(path)]
        assert len(items) >= 2
        for item_body in items:
            check(schema_file, "POST", path, app_client.post(path, json=item_body))
        refused = app_client.post(path, json={"documents": [], **body})
        assert refused.status_code == 400
        check(schema_file, "POST", path, refused)
        wrong_type = app_client.post(path, content=b"x", headers={"content-type": "text/plain"})
        assert wrong_type.status_code == 415
        check(schema_file, "POST", path, wrong_type)
    finally:
        models_registry.use_registry(previous)
    RAN.add("validate")


# -- last: everything declared that can be produced here was ------------------------------------


def test_every_declared_response_was_produced(schema_file):
    if RAN != PRODUCERS:
        pytest.skip(f"needs the whole module (ran: {sorted(RAN)})")
    declared = {(key, status) for key, e in schema_file.endpoints.items() for status in e.responses()}
    assert NEEDS_POSTGRES <= declared, sorted(NEEDS_POSTGRES - declared)
    assert declared - NEEDS_POSTGRES - SEEN == set(), "declared but never produced by a real response"
