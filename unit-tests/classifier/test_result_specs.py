"""Every criterion type's ``detail`` matches its declaration.

Each type's ``detail`` shape is declared beside its evaluator
(``@result_spec`` in ``analysis.llm_eval`` / ``text_eval`` / ``detector_eval``
/ ``cv_eval``) and registered by type in ``results.registry``;
``GET /criterion-types`` serves it as each type's ``result`` block. This file
runs real jobs through ``analysis.pipeline.analyze_document`` — every type, the edge
paths (no text to search, a detector that finds nothing, ``score: false``),
and multi-document aggregates under every rule — and checks, for the
criterion AND for each of its per-unit ``items`` entries:

  * no key outside the declaration; every always-present key present;
  * ``metric`` / ``value`` follow the declared rule (a detail key for text and
    detector, a measurement for cv, the score for llm — under ``score: false``
    too; null only for a label without a verdict);
  * an aggregate carries exactly the ``aggregate_detail`` block; the
    stable-keys shape -- told from the detail's own keys, as the published
    schema tells it (``result_shape.whole_only_keys``), never from its rule
    alone -- keeps only the type's stable and rebuilt keys, and which shape
    an aggregate gets follows both levels' rules and whether the answer has a
    verdict -- never ``score`` (a judged ``mean``'s stable keys, kept whole by
    a documents-level any / worst / all; a label without a verdict keeps its
    first member whole under ``mean``);
  * the llm ``detail.confidence`` block (``confidence.assessment.BLOCK_KEYS``) from
    a logprob-carrying response and from the fallback (on the checked-in
    registry with its default measuring logprobs, ``muse_logprobs``) and on
    the checked-in default (stated, its headline calibrated), every key named
    in its declaration, kept per member under ``mean``, and the guided calls'
    ``verdict_probability``.

The model and the detector are scripted; OCR is off (text comes from .txt
documents), so the file runs in a few seconds.
"""

from __future__ import annotations

import asyncio
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from analysis import pipeline as analysis_pipeline
from api.criterion_specs import specs
from api.schemas import CriterionInput
from documents import loading
from inference import transport
from result_shape import answer_type_of_entry, whole_only_keys  # shared with test_api_schemas.py
from results.specification import AGGREGATE_BLOCK
from test_confidence import muse_logprobs  # noqa: F401 -- the fixture


def _png(value=128, w=400, h=300) -> bytes:
    return cv2.imencode(".png", np.full((h, w, 3), value, dtype=np.uint8))[1].tobytes()


def _doc(raw: bytes, name: str):
    return loading.load_document_bytes(raw, name, None, keep_source=True)


def _run(docs, criteria):
    return asyncio.run(analysis_pipeline.analyze_document(docs, criteria))


def _entries(result):
    return result["assessment"]["per_criterion_scores"]


@pytest.fixture
def model(monkeypatch):
    async def send(prompt):
        return {"choices": [{"message": {"content": json.dumps(
            {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "I see it."}
        )}}]}

    monkeypatch.setattr(transport, "_send", send)


@pytest.fixture
def detector(monkeypatch):
    """A stub detector that finds a box for 'has bicycle' and nothing else."""
    from common.vision import Region
    from detector import client as detector_client
    from detector import settings as detector_settings

    monkeypatch.setattr(detector_settings, "DETECTOR_URL", "http://stub")

    async def detect_page(image, labels, geometry, *, min_score, stats):
        stats.calls += 1
        return {
            label: ([Region(page=geometry.page if geometry else 0, kind="box",
                            points=[(1, 1), (50, 50)], label=label, score=0.8,
                            source="detector")] if label == "has bicycle" else [])
            for label in labels
        }

    monkeypatch.setattr(detector_client, "detect_page", detect_page)


def _stable_shape(detail, method: str) -> bool:
    """Whether ``detail`` is in the stable-keys shape a judged ``mean`` keeps
    -- told from its own keys, as the published schema tells it
    (``result_shape.whole_only_keys``): an ``aggregate`` block and none of
    the keys only a whole detail carries. Never from its rule alone (a
    ``mean`` of a label without a verdict keeps a member's whole detail; a
    documents-level any / worst / all keeps a pages ``mean``'s stable-keys
    one)."""
    return "aggregate" in detail and not set(detail) & set(whole_only_keys(specs()[method]))


def _check(detail, method: str, *, score=None, aggregated=False):
    """Assert one ``detail`` matches its type's declaration."""
    spec = specs()[method]
    assert isinstance(detail, dict), detail
    keys = set(detail)
    assert keys <= set(spec.fields), (method, sorted(keys - set(spec.fields)))
    required = spec.required()
    stable_shape = _stable_shape(detail, method)
    if stable_shape:
        # Only the stable keys, plus metric / value / aggregate and the
        # rebuilt keys (rebuilt from every member under every rule).
        assert keys <= spec.stable() | spec.rebuilt() | {"metric", "value", "aggregate"}, (
            method, keys)
    else:
        assert required <= keys, (method, sorted(required - keys))
    if method != "cv":
        assert detail["metric"] == spec.metric
    if method in ("text", "detector") and not stable_shape:
        # A whole detail's value is its metric key: a unit's own, the chosen
        # or first member's, or sum's rebuilt record.
        assert detail["value"] == detail[spec.metric]
    if method == "cv" and "measurements" in detail:
        assert detail["value"] == detail["measurements"][detail["metric"]]
    if method == "llm" and not aggregated:
        # The score, whatever `score` says (null only for a label without a verdict).
        assert detail["value"] == score
    if aggregated:
        assert set(detail["aggregate"]) == set(AGGREGATE_BLOCK)
    else:
        assert "aggregate" not in detail


def _has_verdict(entry) -> bool:
    """Whether a criterion entry's answer has a verdict (``CriterionInput.has_verdict``): all but a
    label choice / levels whose resolved ``pass`` is null — never its ``scored``."""
    answer = (entry.get("options_used") or {}).get("answer")
    return not (isinstance(answer, dict) and answer.get("type") == "label" and answer.get("pass") is None)


def _check_shape_choice(entry):
    """Which shape an aggregate's ``detail`` is in follows both levels'
    rules and whether the answer has a verdict (``analysis.aggregate.aggregate_level``) --
    what the schema's ``whole_detail_entry`` / ``judged_mean_entry`` and its
    ``whole_`` / ``mean_detail_aggregate`` blocks admit."""
    detail = entry["detail"]
    block = detail["aggregate"]
    stable = _stable_shape(detail, entry["method"])
    if entry["method"] == "text" and answer_type_of_entry(entry) == "hits":
        # A text hits criterion (ZT-603 phase 3b): never the stable-keys shape — mean / sum
        # build ONE full match record (`from` null), any / worst keep a member whole, judged
        # or not.
        assert not stable, (block, sorted(detail))
        assert (block["from"] is None) is (block["rule"] in ("mean", "sum")), block
        return
    if not _has_verdict(entry):
        # No verdict: the first member's whole detail, under every rule (`mean` too).
        assert not stable and block["from"] is not None, (block, sorted(detail))
    elif block["rule"] == "mean":
        # A judged mean keeps no one member's detail — under score: false too.
        assert stable and block["from"] is None, (block, sorted(detail))
    elif stable:
        # Kept whole by a documents-level any / worst / all: a document whose
        # pages a judged `mean` aggregated.
        assert block["rule"] in ("any", "worst", "all") and block["level"] == "documents", block
        assert entry["aggregate_used"]["pages"] == "mean", entry["aggregate_used"]


def _check_criterion(entry, *, scored=True, aggregated=False):
    assert entry["status"] == "ok", entry
    assert entry["scored"] is scored, entry["scored"]
    _check(entry["detail"], entry["method"], score=entry["score"], aggregated=aggregated)
    if aggregated:
        _check_shape_choice(entry)
    for unit in entry.get("items") or []:
        if unit["status"] == "ok":
            _check(unit["detail"], entry["method"], score=unit["score"])


# ---------------------------------------------------------------------------
# One document, every type
# ---------------------------------------------------------------------------


def test_llm_scored(model):
    r = _run([_doc(_png(), "p.png")], [CriterionInput(name="has a meter", type="llm")])
    _check_criterion(_entries(r)["has a meter"])
    assert _entries(r)["has a meter"]["detail"]["value"] == 8


def test_llm_score_false_reports_its_value(model):
    """score: false only leaves the overall (ZT-603): the score and detail.value stay."""
    c = CriterionInput(name="the meter", type="llm", score=False,
                       options={"hint": "presence", "boxes": True})
    entry = _entries(_run([_doc(_png(), "p.png")], [c]))["the meter"]
    _check_criterion(entry, scored=False)
    assert entry["score"] == 8 and entry["detail"]["value"] == 8


def test_text_hit_and_miss():
    doc = _doc(b"Payment Terms: Net 30\nNotice to Owner\n", "t.txt")
    r = _run([doc], [CriterionInput(name="Net 30", type="text"),
                     CriterionInput(name="Lien waiver", type="text")])
    _check_criterion(_entries(r)["Net 30"])
    _check_criterion(_entries(r)["Lien waiver"])
    assert _entries(r)["Net 30"]["detail"]["value"] == 1
    assert _entries(r)["Lien waiver"]["detail"]["value"] == 0


def test_text_with_no_text_available_has_the_same_shape():
    c = CriterionInput(name="Net 30", type="text", options={"ocr": "never"})
    entry = _entries(_run([_doc(_png(), "p.png")], [c]))["Net 30"]
    _check_criterion(entry)
    assert entry["detail"]["found"] is False and entry["detail"]["searched_chars"] == 0


def test_text_document_scope():
    from pathlib import Path

    pdf = (Path(__file__).parent / "documents" / "invoice_two_page.pdf").read_bytes()
    c = CriterionInput(name="Net 30", type="text", options={"scope": "document"})
    entry = _entries(_run([_doc(pdf, "inv.pdf")], [c]))["Net 30"]
    _check_criterion(entry)
    assert entry["detail"]["scope"] == "document"


def test_detector_hit_and_none(detector):
    r = _run([_doc(_png(), "p.png")], [CriterionInput(name="has bicycle", type="detector"),
                                       CriterionInput(name="has kite", type="detector")])
    _check_criterion(_entries(r)["has bicycle"])
    _check_criterion(_entries(r)["has kite"])
    assert _entries(r)["has bicycle"]["detail"]["value"] == 0.8
    assert _entries(r)["has kite"]["detail"]["value"] == 0.0


def test_cv():
    r = _run([_doc(_png(), "p.png")], [CriterionInput(name="sharpness", type="cv"),
                                       CriterionInput(name="exposure", type="cv")])
    _check_criterion(_entries(r)["sharpness"])
    _check_criterion(_entries(r)["exposure"])


# ---------------------------------------------------------------------------
# Aggregates: the block, and what each rule keeps
# ---------------------------------------------------------------------------


def _two_texts():
    return [_doc(b"Net 30 here\n", "a.txt"), _doc(b"no terms\n", "b.txt")]


@pytest.mark.parametrize("rule", ["any", "worst", "all", "mean", "sum"])
def test_text_aggregates_keep_the_shape(rule):
    c = CriterionInput(name="Net 30", type="text", options={"aggregate": rule})
    entry = _entries(_run(_two_texts(), [c]))["Net 30"]
    _check_criterion(entry, aggregated=True)
    block = entry["detail"]["aggregate"]
    assert block["rule"] == rule and block["level"] == "documents"
    assert block["values"] == {"document 0": 1, "document 1": 0}
    if rule == "any":
        assert block["from"] == "document 0" and entry["detail"]["value"] == 1
    elif rule in ("worst", "all"):
        assert block["from"] == "document 1" and entry["detail"]["value"] == 0
    elif rule == "mean":
        # A hits mean (ZT-603 phase 3b): the full match record, the count averaged — 0.5
        # against pass.min 1 is a FAIL.
        assert block["from"] is None and entry["detail"]["value"] == 0.5
        assert entry["detail"]["count"] == 0.5 and entry["verdict"] == "FAIL"
        assert entry["detail"]["snippets"][0]["from"] == "document 0"
    else:  # sum
        assert entry["detail"]["value"] == 1 and entry["detail"]["count"] == 1


def test_cv_mean_is_the_mean_measurement():
    docs = [_doc(_png(60), "dark.png"), _doc(_png(180), "light.png")]
    c = CriterionInput(name="exposure", type="cv", options={"aggregate": "mean"})
    entry = _entries(_run(docs, [c]))["exposure"]
    _check_criterion(entry, aggregated=True)
    assert entry["detail"]["metric"] == "mean_intensity"
    assert entry["detail"]["value"] == pytest.approx(120.0)
    assert entry["detail"]["aggregate"]["values"] == {"document 0": 60.0, "document 1": 180.0}
    assert "measurements" not in entry["detail"] and "thresholds" in entry["detail"]


def test_llm_any_across_documents(model):
    docs = [_doc(_png(), "a.png"), _doc(_png(), "b.png")]
    entry = _entries(_run(docs, [CriterionInput(name="has a meter", type="llm",
                                                options={"hint": "presence"})]))["has a meter"]
    _check_criterion(entry, aggregated=True)
    assert entry["detail"]["aggregate"]["rule"] == "all"   # presence default: documents all
    assert entry["detail"]["value"] == 8


# Criteria that can locate (the llm loop's boxes, a text search, the detector, a cv feature).
_LOCATING = {
    "llm": ("has a meter", {"hint": "presence", "boxes": True}),
    "text": ("Net 30", {}),
    "detector": ("has bicycle", {}),
    "cv": ("has text", {}),
}


@pytest.mark.parametrize("type_", list(_LOCATING))
@pytest.mark.parametrize("pages, documents, scored, shape", [
    ("mean", "mean", False, "stable"),  # score: false changes no shape: a judged mean
    ("any", "mean", False, "stable"),
    ("mean", "any", True, "stable"),    # a documents `any` keeps a pages mean whole
], ids=["score_false-mean-mean", "score_false-any-mean", "scored-mean-any"])
def test_mixed_rules_keep_the_declared_shape(model, detector, type_, pages, documents, scored,
                                             shape):
    """The detail's shape follows both levels' rules and whether the answer has a verdict —
    never ``score`` — not the top-level rule: `_check` tells the shapes apart by their keys, as
    the schema does, over two two-page documents (both levels combine two)."""
    from pathlib import Path

    pdf = (Path(__file__).parent / "documents" / "invoice_two_page.pdf").read_bytes()
    name, options = _LOCATING[type_]
    c = CriterionInput(name=name, type=type_, score=scored,
                       options={**options, "aggregate": {"pages": pages, "documents": documents}})
    entry = _entries(_run([_doc(pdf, "a.pdf"), _doc(pdf, "b.pdf")], [c]))[name]
    assert len(entry["items"]) == 4 and all(u["status"] == "ok" for u in entry["items"])
    _check_criterion(entry, scored=scored, aggregated=True)
    block = entry["detail"]["aggregate"]
    assert (block["rule"], block["level"]) == (documents, "documents")
    # A text hits mean is a whole match record (ZT-603 phase 3b), so a documents any keeps
    # a whole one.
    expected = "whole" if type_ == "text" else shape
    assert _stable_shape(entry["detail"], type_) is (expected == "stable")


# ---------------------------------------------------------------------------
# GET /criterion-types serves the declarations
# ---------------------------------------------------------------------------


@pytest.mark.postgres  # the app's lifespan opens the classifier's Postgres pool
def test_criterion_types_serves_each_result_shape():
    import main

    with TestClient(main.app) as client:
        body = client.get("/criterion-types").json()
    for type_, spec in specs().items():
        result = body["types"][type_]["result"]
        assert result["metric"] == spec.metric
        assert set(result["fields"]) == set(spec.fields)
        for f in result["fields"].values():
            assert {"kind", "description"} <= set(f)
    assert body["types"]["text"]["result"]["fields"]["pattern"]["stable"] is True
    assert body["types"]["text"]["result"]["fields"]["scope"]["when"]
    assert set(body["aggregate_detail"]) == {"rule", "level", "from", "values", "units"}


# ---------------------------------------------------------------------------
# The standard: declared beside the producer, registered by type
# ---------------------------------------------------------------------------


def test_each_type_is_declared_by_its_own_evaluator():
    """Every scheduler type has a spec, and that spec is the one its own
    evaluator module declares — not a copy defined somewhere else."""
    from analysis import cv_eval, detector_eval, llm_eval, text_eval
    from analysis.scheduler import EVALUATORS

    declared = specs()
    assert set(declared) == set(EVALUATORS)
    for type_, module in {"llm": llm_eval, "text": text_eval,
                          "detector": detector_eval, "cv": cv_eval}.items():
        assert module.evaluate.result_spec is declared[type_]
    # Every public entry point that produces a type's detail carries its spec.
    assert llm_eval.evaluate_with.result_spec is declared["llm"]
    assert text_eval.evaluate_document.result_spec is declared["text"]
    assert detector_eval.evaluate_label.result_spec is declared["detector"]


def test_a_second_different_spec_for_a_type_is_refused():
    from results.registry import register
    from results.specification import (
        AGGREGATE_FIELD,
        METRIC_FIELD,
        UNIT_FIELD,
        VALUE_FIELD,
        ResultSpec,
    )

    impostor = ResultSpec(type="text", metric="value", metric_from="detail",
                          fields={"metric": METRIC_FIELD, "value": VALUE_FIELD,
                                  "unit": UNIT_FIELD, "aggregate": AGGREGATE_FIELD})
    with pytest.raises(ValueError, match="already registered"):
        register(impostor)
    register(specs()["text"])  # the same object again is fine


def test_a_spec_missing_the_common_fields_is_refused():
    from results.specification import FieldSpec, ResultSpec

    with pytest.raises(ValueError, match="every type declares"):
        ResultSpec(type="x", metric="n", metric_from="detail",
                   fields={"n": FieldSpec("n", "integer")})


def test_a_field_kind_must_be_a_json_kind():
    """`kind` is a JSON Schema type (the detail schemas are generated from
    it), so a typo is refused where the field is declared."""
    from results.specification import KINDS, FieldSpec

    with pytest.raises(ValueError, match="unknown kind 'float'"):
        FieldSpec("a ratio", "float")
    for type_, spec in specs().items():
        assert {f.kind for f in spec.fields.values()} <= KINDS, type_
    # nullable is declared, and served beside stable / when.
    assert specs()["llm"].as_dict()["fields"]["value"]["nullable"] is True
    assert "nullable" not in specs()["text"].as_dict()["fields"]["count"]


def test_a_rebuilt_field_is_rebuilt_from_every_member_under_every_rule():
    """``FieldSpec(rebuild=...)``: served as ``rebuilt: true``, never also
    stable, and ``aggregated_detail`` replaces the chosen / base / first
    member's value with the combiner's over ALL the members — while a type
    without one (or members without the key) aggregates exactly as before."""
    from analysis.result_specs import aggregated_detail, rebuilt_keys
    from results.specification import FieldSpec

    with pytest.raises(ValueError, match="not both"):
        FieldSpec("x", "object", stable=True, rebuild=lambda values: values)
    # Today the rebuilt keys are every type's unit (ZT-603 phase 3b: the level's combined
    # unit), the adaptive llm tally and an llm hits / label answer.
    assert {t: s.rebuilt() for t, s in specs().items()} == {
        "llm": {"escalations", "answer", "unit"}, "text": {"unit"}, "detector": {"unit"},
        "cv": {"unit"}}
    served = specs()["llm"].as_dict()["fields"]
    assert served["escalations"]["rebuilt"] is True and served["answer"]["rebuilt"] is True
    assert served["unit"]["rebuilt"] is True
    assert all("rebuilt" not in f for k, f in served.items()
               if k not in ("escalations", "answer", "unit"))
    # The `$ref` of a nested declaration is the generated schema's, not served.
    assert "ref" not in served["answer"] and specs()["llm"].fields["answer"].ref == "answer_detail"
    assert specs()["text"].fields["unit"].ref == "unit_detail"

    def unit(value, escalated):
        from analysis.llm_eval import _unit_escalations

        tally = _unit_escalations(why="confidence", answered_by="m") if escalated \
            else _unit_escalations()
        return {"metric": "score", "value": value, "hint": "auto", "escalations": tally}

    members = [("item 0", unit(9, False)), ("item 1", unit(3, True)), ("item 2", unit(8, False))]
    expected = rebuilt_keys(specs()["llm"], members)["escalations"]
    assert (expected["units"], expected["escalated"]) == (3, 1)
    for chosen in (members[0], members[1], None):          # any, worst, mean
        detail = aggregated_detail(method="llm", rule="mean" if chosen is None else "any",
                                   level="pages", members=members, chosen=chosen, value=6.67)
        assert detail["escalations"] == expected
        assert list(detail)[-1] == "aggregate"
    # Members without the key (any non-adaptive criterion): nothing added.
    plain = [(label, {k: v for k, v in d.items() if k != "escalations"}) for label, d in members]
    assert rebuilt_keys(specs()["llm"], plain) == {}
    assert "escalations" not in aggregated_detail(method="llm", rule="mean", level="pages",
                                                  members=plain, value=6.67)


# ---------------------------------------------------------------------------
# detail.reference — declared once (REFERENCE_FIELD), on the llm type only
# ---------------------------------------------------------------------------


def _guided_plan(name: str) -> dict:
    """A one-example plan whose composite exists in the reference store —
    built by hand, so this file needs no reference endpoint."""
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


def test_reference_is_declared_on_llm_only():
    from analysis.result_specs import REFERENCE_FIELD

    declared = specs()
    assert declared["llm"].fields["reference"] is REFERENCE_FIELD
    assert not REFERENCE_FIELD.stable and REFERENCE_FIELD.when
    assert all("reference" not in s.fields for t, s in declared.items() if t != "llm")


def test_llm_guided_detail_matches_its_declaration(model):
    from analysis.result_specs import REFERENCE_DETAIL_KEYS

    c = CriterionInput(name="has a meter", type="llm",
                       options={"hint": "presence", "reference": {}})
    result = asyncio.run(analysis_pipeline.analyze_document(
        [_doc(_png(), "p.png")], [c], references_plan=_guided_plan("has a meter")))
    entry = _entries(result)["has a meter"]
    _check_criterion(entry)
    assert tuple(entry["detail"]["reference"]) == REFERENCE_DETAIL_KEYS
    assert entry["detail"]["reference"]["applied"] is True
    assert result["references"]["mode"] == "explicit"


def test_cv_llm_fallback_guided_has_the_llm_shape(model):
    # "has a meter" would fuzzy-match an OpenCV detector; this name matches none.
    c = CriterionInput(name="has a house", type="cv", options={"reference": {}})
    result = asyncio.run(analysis_pipeline.analyze_document(
        [_doc(_png(), "p.png")], [c], references_plan=_guided_plan("has a house")))
    entry = _entries(result)["has a house"]
    assert entry["method"] == "llm"
    _check_criterion(entry)
    assert entry["detail"]["reference"]["applied"] is True


# ---------------------------------------------------------------------------
# detail.confidence — declared on LLM_RESULT, built by confidence.assessment.assess
# ---------------------------------------------------------------------------


@pytest.fixture
def logprob_model(monkeypatch, muse_logprobs):
    """The model answering with token logprobs, shaped like muse-glimmer's
    (``10`` one token; the score's top list has numbers and junk), on the
    checked-in registry with its default measuring logprobs (``muse_logprobs``:
    models.yaml has muse-glimmer ``method: stated`` since ZT-603 phase 5)."""
    import math

    def e(token, top=None):
        top = top or [(token, 1.0)]
        return {"token": token, "logprob": math.log(dict(top).get(token, 1.0)),
                "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}

    async def send(prompt):
        assert prompt.get("logprobs") is True  # the default entry (muse_logprobs) measures logprobs
        tokens = [e('{"'), e("score"), e('":'), e(" "),
                  e("8", [("8", 0.7), ("7", 0.2), (" eight", 0.1)]), e(","),
                  e(' "verdict":'), e(' "PASS",'), e(' "confidence":'), e(" 90,"),
                  e(' "reason":'), e(' "ok"}')]
        content = "".join(t["token"] for t in tokens)
        return {"choices": [{"message": {"content": content},
                             "logprobs": {"content": tokens}}]}

    monkeypatch.setattr(transport, "_send", send)


def _check_confidence(block, *, source, headline="stated"):
    from confidence.assessment import BLOCK_KEYS, SAMPLES_KEYS

    assert tuple(block) == BLOCK_KEYS
    assert block["source"] == source and block["headline"] == headline
    # The declaration names every key the producer writes.
    declared = specs()["llm"].fields["confidence"].description
    for key in BLOCK_KEYS + SAMPLES_KEYS:
        assert key in declared, key
    if source == "stated":
        assert block["distribution"] is None and block["verdict_probability"] is None
    else:
        assert list(block["distribution"]) == [str(v) for v in range(1, 11)]
        assert set(block["band"]) == {"PASS", "MARGINAL", "FAIL"}
        assert 0.0 <= block["verdict_probability"] <= 1.0


def test_llm_confidence_is_declared_and_not_stable():
    # Present for the 1-10 rating only: a typed options.answer reports
    # detail.answer instead (and no hint).
    field = specs()["llm"].fields["confidence"]
    assert field.kind == "object" and not field.stable and "rating" in field.when
    assert specs()["llm"].fields["hint"].when == field.when


def test_llm_confidence_from_logprobs_matches_its_declaration(logprob_model):
    entry = _entries(_run([_doc(_png(), "p.png")], [CriterionInput(name="has a meter")]))
    entry = entry["has a meter"]
    _check_criterion(entry)
    block = entry["detail"]["confidence"]
    _check_confidence(block, source="logprobs")
    assert block["verdict_probability"] == pytest.approx(1.0)  # 8 and 7 are both PASS
    assert block["coverage"] == pytest.approx(0.9)
    assert entry["confidence"] == block["stated"] == 90


def test_llm_confidence_fallback_matches_its_declaration(model, muse_logprobs):
    # The plain scripted answer has no logprobs: the fallback, with a note.
    entry = _entries(_run([_doc(_png(), "p.png")], [CriterionInput(name="has a meter")]))
    block = entry["has a meter"]["detail"]["confidence"]
    _check_confidence(block, source="stated")
    assert block["method"] == "logprobs" and "no entries" in block["note"]


def test_llm_confidence_on_the_checked_in_default_matches_its_declaration(model):
    # muse-glimmer as checked in (ZT-603 phase 5): method stated, the headline
    # its stated number through the isotonic fit — the block's calibrated value.
    from confidence.assessment import apply
    from models.registry import get_registry

    conf = get_registry().default.confidence
    assert (conf.method, conf.headline, conf.calibration.signal) == ("stated", "calibrated", "stated")
    entry = _entries(_run([_doc(_png(), "p.png")], [CriterionInput(name="has a meter")]))["has a meter"]
    _check_criterion(entry)
    block = entry["detail"]["confidence"]
    _check_confidence(block, source="stated", headline="calibrated")
    assert block["method"] == "stated" and block["note"] is None and block["stated"] == 80
    assert block["calibrated"] == round(apply(conf.calibration.points, 0.80))
    assert entry["confidence"] == block["calibrated"]


def test_llm_confidence_is_dropped_by_mean_and_kept_in_items(logprob_model):
    c = CriterionInput(name="has a meter", type="llm", options={"aggregate": "mean"})
    entry = _entries(_run([_doc(_png(), "a.png"), _doc(_png(), "b.png")], [c]))["has a meter"]
    _check_criterion(entry, aggregated=True)
    assert "confidence" not in entry["detail"]
    for unit in entry["items"]:
        _check_confidence(unit["detail"]["confidence"], source="logprobs")


def test_guided_calls_carry_verdict_probability(logprob_model):
    c = CriterionInput(name="has a meter", type="llm",
                       options={"hint": "presence", "reference": {}})
    result = asyncio.run(analysis_pipeline.analyze_document(
        [_doc(_png(), "p.png")], [c], references_plan=_guided_plan("has a meter")))
    entry = _entries(result)["has a meter"]
    _check_criterion(entry)
    (call,) = entry["detail"]["reference"]["calls"]
    assert call["verdict_probability"] == pytest.approx(1.0)
    _check_confidence(entry["detail"]["confidence"], source="logprobs")


def test_reference_is_dropped_by_mean_and_kept_in_items(model):
    c = CriterionInput(name="has a meter", type="llm",
                       options={"hint": "presence", "aggregate": "mean", "reference": {}})
    docs = [_doc(_png(), "a.png"), _doc(_png(), "b.png")]
    result = asyncio.run(analysis_pipeline.analyze_document(
        docs, [c], references_plan=_guided_plan("has a meter")))
    entry = _entries(result)["has a meter"]
    _check_criterion(entry, aggregated=True)
    assert "reference" not in entry["detail"]
    assert all(u["detail"]["reference"]["applied"] for u in entry["items"])
