"""The box loop's per-criterion options (ZT-527; the ``options.boxes`` object, ZT-603 phase 4).

An ``llm`` criterion's ``options.boxes`` IS the loop: ``true`` (≡ ``{}``, every
default) or an object of the loop's own settings —

  * ``mode``: ``"reasoned"`` | ``"fast"`` (no env default: unset = reasoned),
  * ``max_attempts``: 1 to CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS,
  * ``refine``: ``"grid"`` | ``"marks"`` (service default
    CLASSIFIER_LLM_BBOX_REFINE_MODE),
  * ``verify_partial``: bool (CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL),
  * ``verify_min_span``: 0-1 (CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN),

— and ``false`` / absent is no loop. Its REFERENCE settings live in
``options.reference.boxes``:

  * ``ask`` / ``refine`` / ``verify``: bools (CLASSIFIER_REFERENCE_BOX_ASK /
    _REFINE / _VERIFY),
  * ``text``: bool (CLASSIFIER_REFERENCE_BOX_TEXT).

The removed position check's ``position`` / ``min_iou`` are pydantic's plain
unknown-key 400 there (a reference box is an example, never compared with a
candidate's box).

What is pinned here, model-level and through the pipeline with a scripted
model (no app, no database):

  * the object — ``true`` resolves exactly as ``{}``; ``false``, null and
    absent are no loop; a string or a number is pydantic's type 400; every
    key accepted, alone and together;
  * a loop setting outside its object (at the top of ``options``, or directly in
    ``options.reference``) is pydantic's unknown-key 400, null included; on cv
    ``options.reference.boxes`` is ``BOX_OPTION_ON_CV`` on its value (the loop's
    own keys there are unknown keys);
  * the other refusals — hint quality with the loop
    (``BOXES_NEED_LOCATABLE_HINT``), ``options.reference.boxes`` without the
    loop (``REFERENCE_BOXES_NEED_BOXES``), ``boxes.max_attempts`` over the cap
    at ``options.boxes.max_attempts``, ``boxes`` on text / detector / cv, at a
    criterion's top level and at the request level (unknown keys), bad values
    with their field named, ``options.reference`` without ``references``;
  * precedence — a value on the criterion beats the service default; unset
    takes the default, with the env patched on and off (patched where the
    service reads it, ``api.criterion_options``);
  * ``options_used`` — ``boxes`` the full object (key order pinned, ``mode``
    ``"reasoned"`` when unset) or null; ``reference`` (when sent) with its
    ``boxes`` the four-key object, or null with the loop off — and
    ``box_loop_settings``, and ``GET /criterion-types`` (its ``box_loop``
    and ``reference`` blocks, and an ``options_schema`` that takes the
    ``true`` / ``false`` shorthand of ``boxes`` and ``reference``, as
    ``/assess`` does);
  * plumbing — ``analysis.llm_eval`` hands ``llm.boxes.locate_criterion``
    the criterion's resolved values (two criteria on one page run the loop
    two ways), and a criterion's own ``boxes.refine: "marks"`` runs the marks
    refine with the service default ``grid``;
  * payloads — a schema-5 payload is stale (``StalePayloadError``), a
    schema-6 one without ``boxes`` runs exactly as one with ``boxes: null``,
    and the round trip through the three re-validation paths; the
    reference-inheritance comparison (``references.resolve._same``) compares
    the resolved loop.

The box mode's own tests (the ``BoxMode`` pin, fast with references, the
fast-block 400, identity under fast, the wiring under fast) are
``test_box_mode.py``'s; the reference-guided half through the app
(``reference.boxes`` showing the examples per criterion, ``reference.boxes.text``
reaching the captions) is in ``test_references_assess.py``; the loop's
behaviour with each setting on is ``test_llm_box_marks.py``'s.

Run with::

    UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \\
        python -m pytest unit-tests/classifier/test_box_loop_options.py -q -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import base64

import pytest
from pydantic import ValidationError

from common import validation

from api import criterion_options
from api.criterion_options import box_loop_settings, criterion_types
from api.schemas import AssessRequest, CriterionInput
from config import (
    BOX_OPTION_ON_CV,
    BOXES_NEED_LOCATABLE_HINT,
    LLM_BBOX_MAX_ATTEMPTS,
    LLM_BBOX_MARKS_MAX,
    REFERENCE_BOXES_NEED_BOXES,
)
from inference import calling
from llm import boxes as llm_boxes
from test_llm_boxes import ScriptedModel, _analyze, _entry, _png_bytes, _scoring_call

DOC = {"type": "text", "data": "hello"}
NAME = "has solar panels"
REF = "r000000000000"
LOOP_KEYS = ("refine", "verify_partial", "verify_min_span")
BOX_KEYS = ["mode", "max_attempts", "refine", "verify_partial", "verify_min_span"]
REFERENCE_BOX_KEYS = ["ask", "refine", "verify", "text"]
# The service defaults, as the service reads them (api.criterion_options).
DEFAULTS = ("LLM_BBOX_REFINE_MODE", "LLM_BBOX_VERIFY_PARTIAL", "LLM_BBOX_VERIFY_MIN_SPAN",
            "REFERENCE_BOX_ASK", "REFERENCE_BOX_REFINE", "REFERENCE_BOX_VERIFY",
            "REFERENCE_BOX_TEXT")


def _criterion(**options) -> dict:
    return {"name": NAME, "type": "llm", "options": {"hint": "presence", **options}}


def _request(*criteria, references=None) -> AssessRequest:
    body = {"document": DOC, "criteria": list(criteria)}
    if references is not None:
        body["references"] = references
    return AssessRequest.model_validate(body)


def _error(*criteria, references=None) -> str:
    with pytest.raises(ValidationError) as exc:
        _request(*criteria, references=references)
    return validation.validation_message(exc.value)


@pytest.fixture
def service_on(monkeypatch):
    """Every service default ON (the env set on the box), where the service
    reads it."""
    for name, value in zip(DEFAULTS, ("marks", True, 0.08, True, True, True, True)):
        monkeypatch.setattr(criterion_options, name, value)


# ---------------------------------------------------------------------------
# The object: true ≡ {}, false / null / absent = no loop
# ---------------------------------------------------------------------------


def _resolved(**options) -> dict:
    return CriterionInput.model_validate(_criterion(**options)).resolved_options()


def test_true_resolves_exactly_as_the_empty_object():
    assert _resolved(boxes=True) == _resolved(boxes={})
    assert _resolved(boxes=True)["boxes"] == {
        "mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS, "refine": "grid",
        "verify_partial": False, "verify_min_span": 0.0,
    }
    # The validated criterion holds the object, true or {} alike.
    for sent in (True, {}):
        options = CriterionInput.model_validate(_criterion(boxes=sent)).options
        assert isinstance(options.boxes, criterion_options.BoxOptions)


@pytest.mark.parametrize("off", [{"boxes": False}, {"boxes": None}, {}],
                         ids=["false", "null", "absent"])
def test_false_null_and_absent_are_no_loop(monkeypatch, off):
    assert _resolved(**off)["boxes"] is None
    assert CriterionInput.model_validate(_criterion(**off)).options.boxes is None
    result, model = _analyze(monkeypatch, CriterionInput.model_validate(_criterion(**off)),
                             answers=[{"bbox": [100, 200, 300, 400]}, {"score": 9}])
    assert model.calls == []
    assert _entry(result)["options_used"]["boxes"] is None
    assert _entry(result)["localization"] == {"attempts": [], "accepted_attempt": None, "calls": 0}


@pytest.mark.parametrize("value, kind", [("yes", "str"), (1, "int"), (0, "int"), ([], "list")])
def test_any_other_boxes_value_is_a_type_400(value, kind):
    assert _error(_criterion(boxes=value)) == (
        "criteria.0: options.boxes: Input should be a valid dictionary or instance of BoxOptions")


@pytest.mark.parametrize("boxes", [
    {"refine": "marks"}, {"refine": "grid"},
    {"verify_partial": True}, {"verify_partial": False},
    {"verify_min_span": 0}, {"verify_min_span": 1}, {"verify_min_span": 0.08},
    {"max_attempts": 1}, {"max_attempts": LLM_BBOX_MAX_ATTEMPTS},
    {"mode": "reasoned"}, {"mode": None},
    {"refine": "marks", "verify_partial": True, "verify_min_span": 0.08, "max_attempts": 2},
])
def test_each_loop_setting_is_accepted_in_the_object(boxes):
    resolved = _request(_criterion(boxes=boxes)).criteria[0].resolved_options()
    for key, value in boxes.items():
        if value is not None:
            assert resolved["boxes"][key] == value


@pytest.mark.parametrize("reference_boxes", [
    {"ask": True}, {}, {"ask": False, "refine": True, "verify": True}, {"text": True},
    {"ask": True, "text": False},
    {"ask": True, "refine": True, "verify": True, "text": True},
])
def test_each_reference_setting_is_accepted_with_boxes(reference_boxes):
    request = _request(_criterion(boxes={"refine": "marks"},
                                  reference={"boxes": reference_boxes}), references=[REF])
    resolved = request.criteria[0].resolved_options()
    assert list(resolved["reference"]["boxes"]) == REFERENCE_BOX_KEYS
    for key, value in reference_boxes.items():
        assert resolved["reference"]["boxes"][key] == value


# ---------------------------------------------------------------------------
# A loop setting outside its object: pydantic's unknown-key 400
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("options, path", [
    ({"boxes": True, "refine": "marks"}, "options.refine"),
    ({"max_attempts": None}, "options.max_attempts"),
    ({"boxes": True, "reference": {"text": True}}, "options.reference.text"),
    ({"boxes": True, "reference": {"use": True}}, "options.reference.use"),
], ids=["loop-setting", "loop-setting-null", "reference-setting", "reference-use"])
def test_a_key_outside_its_object_is_an_unknown_key(options, path):
    """The loop's own settings live in options.boxes and its reference settings in
    options.reference.boxes; anywhere else a key is one the options model does not have."""
    assert _error(_criterion(**options), references=[REF]) == (
        f"criteria.0: {path}: Extra inputs are not permitted")


@pytest.mark.parametrize("key, value", [("position", "check"), ("position", "off"),
                                        ("min_iou", 0.3)])
def test_the_removed_position_check_keys_are_plain_unknown_keys(key, value):
    """The position check is gone — a reference box is an example shown to the model, never
    compared with a candidate's box — so its keys in options.reference.boxes are pydantic's
    plain unknown-key 400 (no named 400), beside a step that is still accepted."""
    assert _error(_criterion(boxes=True, reference={"boxes": {"ask": True, key: value}}),
                  references=[REF]) == (
        f"criteria.0: options.reference.boxes.{key}: Extra inputs are not permitted")


@pytest.mark.parametrize("reference", [{"boxes": {"ask": True}}, {"boxes": {}}])
@pytest.mark.parametrize("fallback", [{}, {"fallback": "llm"}], ids=["default", "llm-fallback"])
def test_reference_boxes_on_cv_is_refused_by_name(reference, fallback):
    message = _error({"name": "has a house", "type": "cv",
                      "options": {**fallback, "reference": reference}}, references=[REF])
    assert message == "criteria.0: " + BOX_OPTION_ON_CV
    # reference.boxes null is what a cv criterion's dump carries: refused on its VALUE.
    assert _request({"name": "has a house", "type": "cv",
                     "options": {**fallback, "reference": {"boxes": None}}}, references=[REF])
    # The loop's reference settings outside reference.boxes are unknown keys on cv too.
    assert _error({"name": "has a house", "type": "cv",
                   "options": {**fallback, "reference": {"ask": True}}},
                  references=[REF]) == (
        "criteria.0: options.reference.ask: Extra inputs are not permitted")


# ---------------------------------------------------------------------------
# The other refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("boxes", [True, {}, {"refine": "marks", "mode": "reasoned"}])
def test_hint_quality_with_the_loop_is_refused(boxes):
    assert _error(_criterion(hint="quality", boxes=boxes)) == (
        f"criteria.0: options: {BOXES_NEED_LOCATABLE_HINT}")


@pytest.mark.parametrize("hint", ["presence", "auto"])
def test_presence_and_auto_take_the_loop(hint):
    assert _resolved(hint=hint, boxes=True)["boxes"] is not None
    # Quality without the loop is as it always was.
    assert _resolved(hint="quality")["boxes"] is None


@pytest.mark.parametrize("off", [{"boxes": False}, {}], ids=["false", "absent"])
@pytest.mark.parametrize("reference_boxes", [{}, {"ask": True}, {"text": False}])
def test_reference_boxes_without_the_loop_is_refused(off, reference_boxes):
    assert _error(_criterion(reference={"boxes": reference_boxes}, **off),
                  references=[REF]) == (f"criteria.0: options: {REFERENCE_BOXES_NEED_BOXES}")
    # The scoring half of options.reference needs no loop.
    assert _request(_criterion(reference={"combine": "all"}, **off), references=[REF])


def test_max_attempts_over_the_cap_is_located_in_the_object():
    assert _error(_criterion(boxes={"max_attempts": LLM_BBOX_MAX_ATTEMPTS + 1})) == (
        f"criteria.0: options.boxes.max_attempts: max_attempts {LLM_BBOX_MAX_ATTEMPTS + 1} "
        f"exceeds this server's cap (CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS={LLM_BBOX_MAX_ATTEMPTS}); "
        f"send {LLM_BBOX_MAX_ATTEMPTS} or less, or omit it for the cap")


@pytest.mark.parametrize("criterion, fragment", [
    (_criterion(boxes={"verify_min_span": 1.5}),
     "options.boxes.verify_min_span: Input should be less than or equal to 1"),
    (_criterion(boxes={"verify_min_span": -0.1}),
     "options.boxes.verify_min_span: Input should be greater than or equal to 0"),
    (_criterion(boxes={"verify_min_span": "0.1"}),
     "options.boxes.verify_min_span: Input should be a valid number"),
    (_criterion(boxes={"refine": "Marks"}), "options.boxes.refine: Input should be 'grid' or 'marks'"),
    (_criterion(boxes={"refine": "zoom"}), "options.boxes.refine: Input should be 'grid' or 'marks'"),
    (_criterion(boxes={"verify_partial": "yes"}),
     "options.boxes.verify_partial: Input should be a valid boolean"),
    (_criterion(boxes={"max_attempts": 0}),
     "options.boxes.max_attempts: Input should be greater than or equal to 1"),
    (_criterion(boxes={"mode": "adaptive"}),
     "options.boxes.mode: Input should be 'reasoned' or 'fast'"),
    (_criterion(boxes={"zoom": True}), "options.boxes.zoom: Extra inputs are not permitted"),
    (_criterion(boxes=True, reference={"boxes": {"ask": 1}}),
     "options.reference.boxes.ask: Input should be a valid boolean"),
    (_criterion(boxes=True, reference={"boxes": {"zoom": True}}),
     "options.reference.boxes.zoom: Extra inputs are not permitted"),
    (_criterion(boxes=True, reference={"boxes": True}), "options.reference.boxes"),
    (_criterion(boxes=True, reference={"boxes": {"text": "yes"}}),
     "options.reference.boxes.text: Input should be a valid boolean"),
    # Not on the types that never run the loop: an unknown key, as hint is.
    ({"name": "Total", "type": "text", "options": {"boxes": True}},
     "options.boxes: Extra inputs are not permitted"),
    ({"name": "has bicycle", "type": "detector", "options": {"boxes": {}}},
     "options.boxes: Extra inputs are not permitted"),
    ({"name": "has a house", "type": "cv", "options": {"boxes": True}},
     "options.boxes: Extra inputs are not permitted"),
    ({"name": "Total", "type": "text", "options": {"refine": "marks"}},
     "options.refine: Extra inputs are not permitted"),
    ({"name": "has a house", "type": "cv", "options": {"verify_min_span": 0.1}},
     "options.verify_min_span: Extra inputs are not permitted"),
    # At a criterion's top level: an unknown key.
    ({"name": NAME, "type": "llm", "boxes": True}, "boxes: Extra inputs are not permitted"),
    ({"name": "Total", "type": "text", "options": {"reference": {"boxes": {}}}},
     "references guide the vision model"),
])
def test_bad_loop_options_are_refused_with_the_field_named(criterion, fragment):
    assert fragment in _error(criterion, references=[REF])


def test_boxes_at_the_request_level_is_an_unknown_key():
    with pytest.raises(ValidationError) as exc:
        AssessRequest.model_validate({"document": DOC, "criteria": [_criterion()], "boxes": True})
    assert validation.validation_message(exc.value) == "boxes: Extra inputs are not permitted"


def test_reference_boxes_without_references_are_refused():
    message = _error(_criterion(boxes=True, reference={"boxes": {"ask": True, "text": True}}))
    assert message == (
        f"options.reference on ['{NAME}'] but the request lists no `references`")


@pytest.mark.parametrize("options", [
    {"mode": "fast", "model": "qwen3.8-solo"},
    {"mode": "adaptive", "model": "qwen3.8-solo"},
    # A label yesno and a value locate; a hits answer takes no loop at all (ANSWER_BOXES_REFUSED).
    # (hint null — unset: hint belongs to the rating alone.)
    {"hint": None, "answer": {"type": "label", "kind": "yesno"}},
    {"hint": None, "answer": {"type": "value"}},
])
def test_options_reference_with_reference_boxes_on_every_mode_and_answer(options):
    """ZT-603 phase 7b: every mode and answer type the model answers is guided — options.reference
    with only the loop's reference settings in it included; they resolve as on a reasoned
    rating."""
    criterion = _criterion(boxes=True, reference={"boxes": {"text": False}})
    criterion["options"].update(options)
    request = AssessRequest.model_validate({"document": DOC, "criteria": [criterion],
                                            "references": [REF]})
    resolved = request.criteria[0].resolved_options()["reference"]
    assert request.criteria[0].uses_references()
    assert resolved["boxes"]["text"] is False and resolved["combine"] == "any"


def test_a_reference_criterion_takes_no_reference_boxes():
    """POST /references: a reference's own criteria are never guided — reference.boxes
    included."""
    from api.reference_schemas import ReferenceRequest

    with pytest.raises(ValidationError) as exc:
        ReferenceRequest.model_validate({
            "document": {"type": "base64", "data": "ZmFrZQ=="},
            "criteria": [_criterion(boxes=True, reference={"boxes": {"ask": False}})]})
    assert "a reference's own criteria are not guided by other references" in (
        validation.validation_message(exc.value))


# ---------------------------------------------------------------------------
# Precedence: the criterion's value, else the service default
# ---------------------------------------------------------------------------


def test_unset_takes_the_service_defaults_off():
    resolved = _resolved(boxes=True, reference={})
    assert resolved["boxes"] == {"mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
                                 "refine": "grid", "verify_partial": False,
                                 "verify_min_span": 0.0}
    assert resolved["reference"]["boxes"] == {"ask": False, "refine": False, "verify": False,
                                              "text": False}


def test_unset_takes_the_service_defaults_on(service_on):
    resolved = _resolved(boxes=True, reference={})
    assert (resolved["boxes"]["refine"], resolved["boxes"]["verify_partial"],
            resolved["boxes"]["verify_min_span"]) == ("marks", True, 0.08)
    assert resolved["reference"]["boxes"] == {"ask": True, "refine": True, "verify": True,
                                              "text": True}


def test_a_criterion_value_beats_the_service_default_on(service_on):
    resolved = _resolved(boxes={"refine": "grid", "verify_partial": False, "verify_min_span": 0},
                         reference={"boxes": {"ask": False, "refine": False, "verify": False,
                                              "text": False}})
    assert (resolved["boxes"]["refine"], resolved["boxes"]["verify_partial"],
            resolved["boxes"]["verify_min_span"]) == ("grid", False, 0.0)
    assert resolved["reference"]["boxes"] == {"ask": False, "refine": False, "verify": False,
                                              "text": False}


def test_a_criterion_value_beats_the_service_default_off():
    resolved = _resolved(boxes={"refine": "marks", "verify_partial": True, "verify_min_span": 0.1,
                                "max_attempts": 1},
                         reference={"boxes": {"ask": True, "verify": True, "text": True}})
    assert resolved["boxes"] == {"mode": "reasoned", "max_attempts": 1, "refine": "marks",
                                 "verify_partial": True, "verify_min_span": 0.1}
    # A step left out of reference.boxes is still the service default.
    assert resolved["reference"]["boxes"] == {"ask": True, "refine": False, "verify": True,
                                              "text": True}


def test_a_partial_reference_boxes_mixes_with_the_defaults(monkeypatch):
    monkeypatch.setattr(criterion_options, "REFERENCE_BOX_REFINE", True)
    resolved = _resolved(boxes=True, reference={"boxes": {"ask": True, "verify": False}})
    assert resolved["reference"]["boxes"] == {"ask": True, "refine": True, "verify": False,
                                              "text": False}


@pytest.mark.parametrize("env, shown", [("marks", "marks"), ("grid", "grid"),
                                        ("grid-ish", "grid"), ("", "grid")])
def test_the_refine_default_reads_anything_but_marks_as_grid(monkeypatch, env, shown):
    """As llm.boxes reads the env var — options_used never shows a mode the
    loop would not run."""
    monkeypatch.setattr(criterion_options, "LLM_BBOX_REFINE_MODE", env)
    assert _resolved(boxes=True)["boxes"]["refine"] == shown


def test_box_loop_settings_follow_the_resolved_options(service_on):
    """The keywords llm_eval passes: the criterion's, else the defaults —
    including for a criterion that sent no options.reference at all (its
    reference steps the service defaults)."""
    assert box_loop_settings(_resolved(
        boxes={"refine": "grid", "max_attempts": 2},
        reference={"boxes": {"ask": False}},
    )) == {
        "box_mode": "reasoned", "max_attempts": 2, "refine_mode": "grid",
        "verify_partial": True, "verify_min_span": 0.08,
        "guide_ask": False, "guide_refine": True, "guide_verify": True, "reference_text": True,
    }
    assert box_loop_settings(_resolved(boxes=True)) == {
        "box_mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS, "refine_mode": "marks",
        "verify_partial": True, "verify_min_span": 0.08,
        "guide_ask": True, "guide_refine": True, "guide_verify": True, "reference_text": True,
    }


def test_box_loop_settings_need_the_loop_on():
    with pytest.raises(ValueError, match="the loop is off"):
        box_loop_settings(_resolved())
    with pytest.raises(ValueError, match="the loop is off"):
        box_loop_settings({})


# ---------------------------------------------------------------------------
# What options_used and GET /criterion-types show
# ---------------------------------------------------------------------------


def test_options_used_shows_the_values_that_ran(monkeypatch):
    result, _ = _analyze(monkeypatch, CriterionInput.model_validate(
        _criterion(boxes={"refine": "marks", "verify_min_span": 0.1})), answers=[])
    used = _entry(result)["options_used"]
    # `answer` last, always (ZT-603 phase 3b: the rating's resolved pass block).
    assert list(used) == ["hint", "boxes", "ocr", "aggregate", "answer"]
    assert list(used["boxes"]) == BOX_KEYS
    assert used["boxes"] == {"mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
                             "refine": "marks", "verify_partial": False,
                             "verify_min_span": 0.1}
    # The request block keeps what was SENT (unset is null), options_used
    # what ran.
    sent = result["request"]["criteria"][0]["options"]["boxes"]
    assert sent == {"mode": None, "max_attempts": None, "refine": "marks",
                    "verify_partial": None, "verify_min_span": 0.1}


def test_options_used_reference_is_there_only_when_sent():
    assert "reference" not in _resolved(boxes=True)
    with_loop = _resolved(boxes=True, reference={})
    assert list(with_loop["reference"]) == ["criterion", "combine", "boxes"]
    assert list(with_loop["reference"]["boxes"]) == REFERENCE_BOX_KEYS
    without_loop = _resolved(reference={"combine": "mean"})
    assert without_loop["reference"] == {"criterion": NAME, "combine": "mean", "boxes": None}


def test_criterion_types_lists_the_keys_and_this_containers_defaults(service_on):
    payload = criterion_types()
    llm = payload["types"]["llm"]
    assert llm["defaults"]["boxes"] is None
    assert "boxes" in llm["options_schema"]["properties"]
    for key in (*LOOP_KEYS, "max_attempts"):
        assert key not in llm["options_schema"]["properties"]
        assert key not in llm["defaults"]
    for type_ in ("text", "cv", "detector"):
        assert "boxes" not in payload["types"][type_]["options_schema"]["properties"]
    reference = payload["reference"]
    assert set(reference["options_schema"]["properties"]) == {"criterion", "combine", "boxes"}
    assert reference["defaults"] == {
        "criterion": "<name>", "combine": "any",
        "boxes": {"ask": True, "refine": True, "verify": True, "text": True},
    }
    loop = payload["box_loop"]
    assert set(loop["options"]) == {f"boxes.{k}" for k in BOX_KEYS} | {
        f"reference.boxes.{k}" for k in REFERENCE_BOX_KEYS}
    assert set(loop["options_schema"]["properties"]) == set(BOX_KEYS)
    assert loop["service_defaults"] == {
        "boxes.max_attempts": LLM_BBOX_MAX_ATTEMPTS,
        "boxes.refine": "marks", "boxes.verify_partial": True, "boxes.verify_min_span": 0.08,
        "reference.boxes": {"ask": True, "refine": True, "verify": True, "text": True},
    }
    assert loop["marks_max"] == LLM_BBOX_MARKS_MAX


@pytest.mark.parametrize("type_, options", [
    ("llm", {"hint": "presence", "boxes": True}),
    ("llm", {"hint": "presence", "boxes": False}),
    ("llm", {"hint": "presence", "boxes": {}}),
    ("llm", {"hint": "presence", "boxes": {"mode": "fast", "refine": "marks"}}),
    ("llm", {"reference": True}),
    ("llm", {"reference": False}),
    ("llm", {"hint": "presence", "boxes": True,
             "reference": {"boxes": {"ask": True, "text": False}}}),
    ("cv", {"fallback": "llm", "reference": True}),
    ("cv", {"fallback": "llm", "reference": False}),
    ("cv", {"fallback": "llm", "reference": {"combine": "all"}}),
])
def test_the_served_options_schema_takes_what_assess_accepts(type_, options):
    """GET /criterion-types' options_schema is generated from the models /assess validates
    with, and the before-validator's true / false shorthand (options.boxes,
    options.reference) is in it too — a caller checking a criterion against the schema is
    told what the endpoint takes."""
    from common.apidocs import schemas as apidocs_schemas

    schema = criterion_types()["types"][type_]["options_schema"]
    assert apidocs_schemas.validate(schema, options) == []
    name = NAME if type_ == "llm" else "has a house"
    CriterionInput.model_validate({"name": name, "type": type_, "options": options})
    for key in ("boxes", "reference"):
        if key in schema["properties"]:
            assert schema["properties"][key]["anyOf"][0] == {"type": "boolean"}


@pytest.mark.parametrize("options", [{"boxes": 1}, {"boxes": "yes"}, {"reference": 0},
                                     {"reference": "true"}])
def test_the_served_options_schema_refuses_what_assess_refuses(options):
    from common.apidocs import schemas as apidocs_schemas

    schema = criterion_types()["types"]["llm"]["options_schema"]
    assert apidocs_schemas.validate(schema, {"hint": "presence", **options})
    with pytest.raises(ValidationError):
        CriterionInput.model_validate(_criterion(**options))


# ---------------------------------------------------------------------------
# Plumbing: llm_eval hands the loop the criterion's own values
# ---------------------------------------------------------------------------


@pytest.fixture
def loop_calls(monkeypatch):
    """Record the keywords every ``locate_criterion`` call receives, then run
    the real loop."""
    calls: dict[str, dict] = {}
    real = llm_boxes.locate_criterion

    async def recording(name, **kwargs):
        calls[name] = kwargs
        return await real(name, **kwargs)

    monkeypatch.setattr(llm_boxes, "locate_criterion", recording)
    return calls


def _loop_keywords(kwargs: dict) -> dict:
    return {key: kwargs[key] for key in (
        "box_mode", "max_attempts", "refine_mode", "verify_partial", "verify_min_span",
        "guide_ask", "guide_refine", "guide_verify")}


@pytest.mark.parametrize("on", [False, True], ids=["service-off", "service-on"])
def test_llm_eval_passes_the_service_defaults_for_unset_options(monkeypatch, loop_calls, on):
    if on:
        for name, value in zip(DEFAULTS, ("marks", True, 0.08, True, True, True, True)):
            monkeypatch.setattr(criterion_options, name, value)
    _analyze(monkeypatch, CriterionInput.model_validate(_criterion(boxes=True)),
             answers=[{"bbox": [100, 200, 300, 400]}, {"score": 9}])
    assert _loop_keywords(loop_calls[NAME]) == (
        {"box_mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
         "refine_mode": "marks", "verify_partial": True, "verify_min_span": 0.08,
         "guide_ask": True, "guide_refine": True, "guide_verify": True} if on else
        {"box_mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
         "refine_mode": "grid", "verify_partial": False, "verify_min_span": 0.0,
         "guide_ask": False, "guide_refine": False, "guide_verify": False})


def test_llm_eval_passes_the_criterions_values_over_the_defaults(
    monkeypatch, loop_calls, service_on
):
    _analyze(monkeypatch, CriterionInput.model_validate(_criterion(boxes={
        "refine": "grid", "verify_partial": False, "verify_min_span": 0.2, "max_attempts": 1,
    })), answers=[{"bbox": [100, 200, 300, 400]}, {"score": 9}])
    assert _loop_keywords(loop_calls[NAME]) == {
        "box_mode": "reasoned", "max_attempts": 1,
        "refine_mode": "grid", "verify_partial": False, "verify_min_span": 0.2,
        # No options.reference sent: the reference steps are the defaults.
        "guide_ask": True, "guide_refine": True, "guide_verify": True,
    }


def test_two_criteria_on_one_page_run_the_loop_two_ways(monkeypatch, loop_calls):
    """An amount due by marks with a taller verify crop; a chart on the grid,
    both on one page, one job."""
    from analysis import pipeline as analysis_pipeline
    from documents import loading

    monkeypatch.setattr(calling, "call_model", _scoring_call(10))
    monkeypatch.setattr(calling, "call_model_json", ScriptedModel(
        [{"bbox": [100, 200, 300, 400]}, {"score": 9}] * 2))
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    criteria = [
        CriterionInput.model_validate({"name": "the amount due", "options": {
            "hint": "presence", "boxes": {"refine": "marks", "verify_partial": True,
                                          "verify_min_span": 0.08}}}),
        CriterionInput.model_validate({"name": "the monthly usage chart", "options": {
            "hint": "presence", "boxes": True}}),
    ]
    doc = loading.load_document_bytes(_png_bytes(), "page.png", "image/png", keep_source=True)
    result = asyncio.run(analysis_pipeline.analyze_document(doc, criteria))
    assert _loop_keywords(loop_calls["the amount due"]) == {
        "box_mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
        "refine_mode": "marks", "verify_partial": True, "verify_min_span": 0.08,
        "guide_ask": False, "guide_refine": False, "guide_verify": False}
    assert _loop_keywords(loop_calls["the monthly usage chart"]) == {
        "box_mode": "reasoned", "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
        "refine_mode": "grid", "verify_partial": False, "verify_min_span": 0.0,
        "guide_ask": False, "guide_refine": False, "guide_verify": False}
    entries = result["assessment"]["per_criterion_scores"]
    assert entries["the amount due"]["options_used"]["boxes"]["refine"] == "marks"
    assert entries["the monthly usage chart"]["options_used"]["boxes"]["refine"] == "grid"


def test_max_attempts_bounds_the_loop(monkeypatch):
    """boxes.max_attempts reaches the loop: one attempt, rejected, and no retry."""
    result, model = _analyze(
        monkeypatch, CriterionInput.model_validate(_criterion(boxes={"max_attempts": 1})),
        answers=[{"bbox": [100, 200, 300, 400]}, {"score": 2}, {"bbox": [100, 200, 300, 400]}])
    assert model.labels() == [f"bbox/{NAME}#1", f"verify/{NAME}#1"]
    loc = _entry(result)["localization"]
    assert (len(loc["attempts"]), loc["accepted_attempt"]) == (1, None)


def test_a_criterions_own_marks_refine_runs_with_the_service_on_grid(monkeypatch):
    """The service default stays grid; the criterion's boxes.refine: marks
    numbers its own text layer's lines — the same path test_llm_box_marks.py
    drives through the env."""
    from analysis import pipeline as analysis_pipeline
    from documents import loading
    from documents import ocr as documents_ocr

    from test_llm_box_marks import FakeEngine

    assert criterion_options.LLM_BBOX_REFINE_MODE == "grid"
    engine = FakeEngine([("Amount due", (40, 100, 200, 130)), ("$193.33", (40, 140, 160, 170))])
    monkeypatch.setattr(documents_ocr, "get_ocr_engine", lambda: engine)
    monkeypatch.setattr(calling, "call_model", _scoring_call(10))
    model = ScriptedModel([{"bbox": [50, 100, 450, 350]}, {"marks": [1, 2]}, {"score": 9}])
    monkeypatch.setattr(calling, "call_model_json", model)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", True)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    criterion = CriterionInput.model_validate(_criterion(boxes={"refine": "marks"},
                                                         ocr="always"))
    doc = loading.load_document_bytes(_png_bytes(), "page.png", "image/png", keep_source=True)
    result = asyncio.run(analysis_pipeline.analyze_document(doc, [criterion]))
    assert model.labels() == [f"bbox/{NAME}#1", f"refine/marks/{NAME}#1", f"verify/{NAME}#1"]
    attempt = _entry(result)["localization"]["attempts"][0]
    assert attempt["refine_mode"] == "marks" and attempt["marks"] == [1, 2]
    assert attempt["bbox_px"] == [40.0, 100.0, 200.0, 170.0]


def test_a_criterions_verify_partial_reaches_the_verify_prompt(monkeypatch):
    result, model = _analyze(
        monkeypatch, CriterionInput.model_validate(_criterion(boxes={"verify_partial": True})),
        answers=[{"bbox": [100, 200, 300, 400]}, {"score": 9, "partial": False}])
    assert '"partial": false' in model.last_text(1)
    assert _entry(result)["localization"]["attempts"][0]["verify_partial"] is False


# ---------------------------------------------------------------------------
# Payloads: schema 7, and the round trip
# ---------------------------------------------------------------------------


def _run_payload(monkeypatch, payload: dict) -> tuple[dict, ScriptedModel]:
    from jobs.runners import run_assess

    monkeypatch.setattr(calling, "call_model", _scoring_call(10))
    model = ScriptedModel([{"bbox": [0, 0, 1000, 1000]}, {"bbox": [100, 200, 300, 400]},
                           {"score": 3, "reason": "tiles"}, {"bbox": [400, 200, 600, 400]},
                           {"score": 9, "reason": "panels"}])
    monkeypatch.setattr(calling, "call_model_json", model)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    return asyncio.run(run_assess(payload)), model


def _payload(*criteria) -> dict:
    from documents.receipt import SubmittedDocument
    from jobs.payloads import build_assess_payload

    request = AssessRequest.model_validate({
        "documents": [{"type": "base64", "data": base64.b64encode(_png_bytes()).decode()}],
        "criteria": list(criteria),
    })
    document = SubmittedDocument(raw=_png_bytes(), filename="page.png",
                                 content_type="image/png", kind="image", pages=1)
    return build_assess_payload(request, [document])


def test_a_schema_5_payload_is_stale(monkeypatch):
    """The object shape without the position check was PAYLOAD_SCHEMA 6; ZT-603 phase 7b's plan
    (``skipped``, ``reference.combine``) is 7: a payload with any other schema (5 here, whose
    guided criteria carry reference.boxes.position / min_iou) is stale — "resubmit" — never
    run."""
    from jobs.runners import StalePayloadError

    new = _payload(_criterion(boxes=True))
    assert new["schema"] == 7
    old = {**new, "schema": 5}
    with pytest.raises(StalePayloadError, match="has schema 5, and this classifier runs schema 7"):
        _run_payload(monkeypatch, old)


def test_a_payload_without_boxes_runs_exactly_as_one_with_boxes_null(monkeypatch):
    new = _payload(_criterion())
    assert new["criteria"][0]["options"]["boxes"] is None
    absent = {**new, "criteria": [
        {**c, "options": {k: v for k, v in c["options"].items() if k != "boxes"}}
        for c in new["criteria"]]}
    assert "boxes" not in absent["criteria"][0]["options"]
    absent_result, absent_model = _run_payload(monkeypatch, absent)
    new_result, new_model = _run_payload(monkeypatch, new)
    assert absent_model.calls == new_model.calls == []
    assert _entry(absent_result)["options_used"] == _entry(new_result)["options_used"]
    assert _entry(absent_result)["localization"] == _entry(new_result)["localization"]


@pytest.mark.parametrize("options", [
    {}, {"boxes": None}, {"boxes": True}, {"boxes": {}},
    {"boxes": {"mode": "fast", "max_attempts": 2, "refine": "marks", "verify_partial": True,
               "verify_min_span": 0.1}, "model": "qwen3.8-solo"},
    {"boxes": {"refine": "marks"}, "reference": {}},
    {"boxes": True, "reference": {"criterion": "a roof", "combine": "mean", "boxes": {
        "ask": True, "refine": False, "verify": None, "text": True}}},
    {"reference": {"combine": "all"}},
], ids=["absent", "null", "true", "empty", "fast-full", "reference-empty", "reference-full",
        "reference-no-loop"])
def test_the_round_trip_holds_through_every_revalidation(options):
    """The runner's model_validate(model_dump()), from_job's model_dump(mode="json") and a
    reference input (references.resolve._inherit) all re-validate to the same criterion."""
    c = CriterionInput.model_validate(_criterion(**options))
    for dump in (c.model_dump(), c.model_dump(mode="json")):
        again = CriterionInput.model_validate(dump)
        assert again.resolved_options() == c.resolved_options()
        assert again.model_dump() == c.model_dump()


@pytest.mark.parametrize("reference", [True, {}, {"criterion": "a house", "combine": "all"}])
def test_a_cv_criterions_reference_round_trips(reference):
    """A cv criterion's options.reference dumps with ``boxes: null`` (the field is shared with
    llm); re-validated, that is not the loop's reference settings (BOX_OPTION_ON_CV reads
    reference.boxes on its value)."""
    c = CriterionInput.model_validate({"name": "has a house", "type": "cv",
                                       "options": {"fallback": "llm", "reference": reference}})
    dump = c.model_dump(mode="json")
    assert dump["options"]["reference"]["boxes"] is None
    again = CriterionInput.model_validate(dump)
    assert again.resolved_options() == c.resolved_options()
    assert list(c.resolved_options()["reference"]) == ["criterion", "combine"]


def test_the_reference_comparison_reads_the_resolved_loop(monkeypatch):
    """``references.resolve._same`` compares RESOLVED options: an input that leaves the
    loop's settings unset (null) and one set to the service default are one criterion;
    one that would run the loop differently is a conflict — until the default changes to
    match. A stored reference input never holds options.reference."""
    from references.resolve import _same

    new = CriterionInput.model_validate(_criterion(boxes=True))
    stored = CriterionInput.model_validate(new.model_dump(mode="json"))
    assert stored.model_dump(mode="json")["options"]["boxes"]["refine"] is None
    assert _same(stored, new)

    default = CriterionInput.model_validate(_criterion(
        boxes={"refine": "grid", "verify_partial": False, "max_attempts": LLM_BBOX_MAX_ATTEMPTS,
               "mode": "reasoned"}))
    marks = CriterionInput.model_validate(_criterion(boxes={"refine": "marks"}))
    off = CriterionInput.model_validate(_criterion())
    assert _same(stored, default)
    assert not _same(stored, marks)
    assert not _same(stored, off)
    monkeypatch.setattr(criterion_options, "LLM_BBOX_REFINE_MODE", "marks")
    assert _same(stored, marks) and not _same(stored, default)
