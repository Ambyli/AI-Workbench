"""Per-type criterion options: validation, defaults, caps, and the request rules.

Everything here is model-level (``api.schemas`` / ``api.criterion_options``),
so it runs without the app. The HTTP layer's own refusals — the item cap,
the removed form fields — are in test_classifier_endpoint.py.

Run with::

    UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \\
        python -m pytest unit-tests/classifier/test_criterion_options.py -q -p no:cacheprovider
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from common import validation

import config
from api import criterion_options
from api.criterion_options import (
    CVOptions,
    DetectorOptions,
    LLMOptions,
    TextOptions,
    criterion_types,
)
from api.schemas import AssessRequest, CriterionInput, check_unique_keys
from config import (
    ANSWER_ACCEPTS,
    ANSWER_FIXED_RATING,
    HITS_CAP,
    LLM_BBOX_MAX_ATTEMPTS,
)
from detector.settings import DETECTOR_MIN_SCORE
from scoring.settings import DEFAULT_RATING_PASS
from vocabulary.settings import CRITERION_NAME_MAX_CHARS

DOC = {"type": "text", "data": "hello"}


def _request(*criteria):
    return AssessRequest.model_validate({"document": DOC, "criteria": list(criteria)})


def _error(*criteria) -> str:
    with pytest.raises(ValidationError) as exc:
        _request(*criteria)
    return validation.validation_message(exc.value)


# ── Typed options per type ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "type_, model",
    [("llm", LLMOptions), ("text", TextOptions), ("cv", CVOptions), ("detector", DetectorOptions)],
)
def test_options_become_the_model_for_the_type(type_, model):
    c = CriterionInput(name="x", type=type_)
    assert isinstance(c.options, model)


def test_type_defaults_to_llm_and_options_resolve():
    c = CriterionInput(name="has a roof")
    assert c.type == "llm"
    assert c.resolved_options() == {
        # The box loop off: null (its settings live in the options.boxes object).
        "hint": "auto", "boxes": None,
        "ocr": "auto", "aggregate": {"pages": "worst", "documents": "worst"},
        # Always, last (ZT-603 phase 3b): the resolved answer, the default bands.
        "answer": {"type": "rating", "pass": dict(DEFAULT_RATING_PASS)},
    }


def test_text_pattern_defaults_to_the_name():
    c = CriterionInput(name="Notice to Owner", type="text")
    assert c.resolved_options()["pattern"] == "Notice to Owner"
    c = CriterionInput(name="n", type="text", options={"pattern": "NTO", "match": "fuzzy"})
    assert c.resolved_options()["pattern"] == "NTO"
    assert c.resolved_options()["fuzzy_threshold"] == 0.85


def test_detector_threshold_defaults_to_the_env_floor():
    assert CriterionInput(name="x", type="detector").resolved_options() == {
        "threshold": DETECTOR_MIN_SCORE, "aggregate": {"pages": "any", "documents": "all"},
    }
    assert CriterionInput(
        name="x", type="detector", options={"threshold": 0.5}
    ).resolved_options()["threshold"] == 0.5


def test_cv_fallback_default_follows_the_detector_configuration(monkeypatch):
    from detector import settings as detector_settings

    def fallback(**kw):
        return CriterionInput(name="has bicycle", type="cv", **kw).resolved_options()["fallback"]

    assert fallback() == "llm"
    monkeypatch.setattr(detector_settings, "DETECTOR_URL", "http://detector:8000")
    assert fallback() == "detector"
    assert fallback(options={"fallback": "llm"}) == "llm"


def test_options_round_trip_through_a_payload():
    c = CriterionInput(name="x", type="text", options={"match": "regex", "pattern": r"\d+"})
    again = CriterionInput.model_validate(c.model_dump())
    assert again.resolved_options() == c.resolved_options()


# ── Refusals, per field ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "criterion, fragment",
    [
        ({"name": "x", "options": {"boxes": 1}},
         "options.boxes: Input should be a valid dictionary or instance of BoxOptions"),
        ({"name": "x", "options": {"hint": "vibes"}}, "options.hint"),
        ({"name": "x", "options": {"unknown": 1}}, "options.unknown: Extra inputs are not permitted"),
        ({"name": "x", "options": {"boxes": {"max_attempts": 0}}}, "options.boxes.max_attempts"),
        ({"name": "x", "options": {"boxes": {"max_attempts": LLM_BBOX_MAX_ATTEMPTS + 1}}},
         "exceeds this server's cap (CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS="),
        ({"name": "x", "options": {"boxes": {"max_attempts": "2"}}}, "valid integer"),
        ({"name": "x", "options": {"max_attempts": 2}},
         "options.max_attempts: Extra inputs are not permitted"),
        ({"name": "x", "options": "boxes"}, "options must be an object"),
        ({"name": "x", "type": "text", "options": {"fuzzy_threshold": 1.5}}, "options.fuzzy_threshold"),
        ({"name": "x", "type": "text", "options": {"answer": {"type": "hits", "pass": {"min": 0}}}},
         "options.answer: answer.pass.min 0 is out of range"),
        ({"name": "x", "type": "text", "options": {"answer": {"type": "hits", "pass": {"min": HITS_CAP + 1}}}},
         f"answer.pass.min {HITS_CAP + 1} is out of range"),
        ({"name": "x", "type": "text", "options": {"pattern": "a" * 501}}, "options.pattern"),
        ({"name": "x", "type": "text", "options": {"match": "regex", "pattern": "(unclosed"}},
         "Invalid regular expression"),
        ({"name": "x", "type": "text", "options": {"hint": "presence"}}, "options.hint: Extra inputs"),
        ({"name": "x", "type": "cv", "options": {"fallback": "ocr"}}, "options.fallback"),
        ({"name": "x", "type": "detector", "options": {"threshold": -0.1}}, "options.threshold"),
        ({"name": "x", "type": "nope"}, "type"),
        ({"name": "x", "weight": 0}, "weight"),
        ({"name": ""}, "name"),
        ({"name": "x", "hint": "presence"}, "criteria.0.hint: Extra inputs are not permitted"),
        ({"name": "x", "pattern": "y"}, "criteria.0.pattern: Extra inputs are not permitted"),
        ({"name": "x", "regions": True}, "Extra inputs are not permitted"),
    ],
)
def test_bad_options_are_refused_with_the_field_named(criterion, fragment):
    assert fragment in _error(criterion)


# ── Cross-criterion rules ──────────────────────────────────────────────────


def test_duplicate_names_are_refused():
    assert "duplicate criterion name 'a'" in _error({"name": "a"}, {"name": "a", "type": "text"})


def test_unknown_dependency_is_refused():
    assert "depends_on 'ghost', which is not a criterion" in _error({"name": "a", "depends_on": "ghost"})


def test_self_dependency_is_refused():
    assert "depends on itself" in _error({"name": "a", "depends_on": "a"})


def test_cycles_are_refused():
    message = _error(
        {"name": "a", "depends_on": "c"},
        {"name": "b", "depends_on": "a"},
        {"name": "c", "depends_on": "b"},
    )
    assert "dependency cycle: a -> c -> b -> a" in message


def test_chains_are_fine():
    request = _request(
        {"name": "a", "type": "text"},
        {"name": "b", "type": "text", "depends_on": "a"},
        {"name": "c", "type": "text", "depends_on": "b"},
    )
    assert [c.depends_on for c in request.criteria] == [None, "a", "b"]


def test_depending_on_a_score_false_criterion_is_accepted():
    """score: false only leaves the overall: the target still has its verdict, so it gates."""
    request = _request(
        {"name": "where", "type": "text", "score": False},
        {"name": "b", "depends_on": "where"},
    )
    assert request.criteria[0].has_verdict() and request.criteria[1].depends_on == "where"


def test_depending_on_a_criterion_without_a_verdict_is_refused():
    choice = {"type": "label", "kind": "choice", "labels": ["a", "b"]}
    message = _error(
        {"name": "which", "score": False, "options": {"answer": choice}},
        {"name": "b", "depends_on": "which"},
    )
    assert config.DEPENDS_ON_NO_VERDICT.format(name="b", target="which") in message


@pytest.mark.parametrize(
    "criterion",
    [
        {"name": "has a roof", "type": "llm", "score": False},  # boxes off
        {"name": "sharpness", "type": "cv", "score": False},   # whole-page measurement
        {"name": "has bicycle", "type": "cv", "score": False,
         "options": {"fallback": "llm"}},                       # llm fallback, no boxes
    ],
)
def test_score_false_without_geometry_is_accepted(criterion):
    """No geometry, no answer to report: score: false is still a judged, reported criterion — it
    only leaves the overall (ZT-603), so the old "would return nothing" refusal is gone."""
    c = _request(criterion).criteria[0]
    assert c.score is False and c.has_verdict()


def test_quality_with_the_box_loop_is_refused_before_the_geometry_rule():
    """Quality is not a place: the loop with it is its own 400
    (config.BOXES_NEED_LOCATABLE_HINT), whether the criterion is judged or not."""
    for score in (False, True):
        message = _error({"name": "has a roof", "type": "llm", "score": score,
                          "options": {"hint": "quality", "boxes": True}})
        assert message == f"criteria.0: options: {config.BOXES_NEED_LOCATABLE_HINT}"


@pytest.mark.parametrize(
    "criterion",
    [
        {"name": "has a roof", "type": "llm", "score": False, "options": {"boxes": True}},
        {"name": "Total", "type": "text", "score": False},
        {"name": "has sky", "type": "cv", "score": False},
        {"name": "has bicycle", "type": "cv", "score": False, "options": {"fallback": "detector"}},
        {"name": "has bicycle", "type": "detector", "score": False},
    ],
)
def test_score_false_with_geometry_is_accepted(criterion):
    assert _request(criterion).criteria[0].score is False


def test_empty_criteria_are_refused_and_omitted_ones_default():
    assert "at least 1 item" in _error()
    request = AssessRequest.model_validate({"document": DOC})
    assert [c.name for c in request.criteria][0] == "document legibility"
    assert request.criteria[0].options.hint == "quality"


def test_document_input_shape():
    with pytest.raises(ValidationError):
        AssessRequest.model_validate({"document": {"type": "file", "data": "x"}})
    with pytest.raises(ValidationError):
        AssessRequest.model_validate({"document": {"type": "text", "data": ""}})
    with pytest.raises(ValidationError):
        AssessRequest.model_validate({"document": DOC, "regions": True})


def test_a_single_document_is_a_one_item_list():
    request = AssessRequest.model_validate({"document": DOC})
    assert request.document is None
    assert [d.data for d in request.documents] == ["hello"]
    request = AssessRequest.model_validate({"documents": [DOC, {"type": "text", "data": "b"}]})
    assert [d.data for d in request.documents] == ["hello", "b"]


@pytest.mark.parametrize(
    "body, fragment",
    [
        ({"document": DOC, "documents": [DOC]}, "not both"),
        ({}, "no document"),
        ({"documents": []}, "at least 1 item"),
        ({"documents": [{"type": "text", "data": ""}]}, "documents.0.data"),
    ],
)
def test_document_list_refusals(body, fragment):
    with pytest.raises(ValidationError) as exc:
        AssessRequest.model_validate(body)
    assert fragment in validation.validation_message(exc.value)


# ── options.aggregate and options.scope ────────────────────────────────────


@pytest.mark.parametrize(
    "criterion, expected",
    [
        ({"name": "x", "type": "llm", "options": {"hint": "presence"}}, ("any", "all")),
        ({"name": "x", "type": "llm", "options": {"hint": "quality"}}, ("worst", "worst")),
        ({"name": "x", "type": "llm"}, ("worst", "worst")),  # hint auto
        ({"name": "sharpness", "type": "cv"}, ("worst", "worst")),
        ({"name": "x", "type": "detector"}, ("any", "all")),
        ({"name": "x", "type": "text"}, ("sum", "sum")),
        # by the answer type
        ({"name": "x", "type": "text", "options": {"answer": {"type": "rating"}}}, ("any", "any")),
        ({"name": "x", "type": "llm", "options": {"answer": {"type": "hits"}}}, ("sum", "sum")),
        ({"name": "x", "type": "llm", "score": False,
          "options": {"answer": {"type": "hits", "up_to": 5}}}, ("sum", "sum")),
        ({"name": "x", "type": "llm", "options": {"answer": {"type": "label", "kind": "yesno"}}},
         ("worst", "worst")),
        # score: false changes no default: a yesno has its verdict, so worst / worst; only a
        # choice / levels without pass.labels (no verdict) defaults to mean / mean.
        ({"name": "x", "type": "llm", "score": False,
          "options": {"answer": {"type": "label", "kind": "yesno"}}}, ("worst", "worst")),
        ({"name": "x", "type": "llm", "score": False,
          "options": {"answer": {"type": "label", "kind": "levels", "levels": ["a", "b"]}}},
         ("mean", "mean")),
    ],
)
def test_aggregate_defaults_follow_the_table(criterion, expected):
    rules = CriterionInput.model_validate(criterion).aggregate_rules()
    assert (rules["pages"], rules["documents"]) == expected


def test_aggregate_a_string_sets_both_levels_and_an_object_sets_either():
    c = CriterionInput(name="x", options={"aggregate": "mean"})
    assert c.aggregate_rules() == {"pages": "mean", "documents": "mean"}
    c = CriterionInput(name="x", options={"hint": "presence", "aggregate": {"documents": "any"}})
    assert c.aggregate_rules() == {"pages": "any", "documents": "any"}
    c = CriterionInput(name="x", options={"aggregate": {"pages": "all"}})
    assert c.aggregate_rules() == {"pages": "all", "documents": "worst"}  # all is kept as sent
    assert c.resolved_options()["aggregate"] == c.aggregate_rules()


@pytest.mark.parametrize("type_, accepts", [
    ("llm", ANSWER_ACCEPTS["rating"]),
    ("cv", ANSWER_FIXED_RATING["cv"]),           # takes no answer: its fixed rating, never the
    ("detector", ANSWER_FIXED_RATING["detector"]),  # rating sentence (it advertises a pass block)
])
def test_sum_is_refused_off_text(type_, accepts):
    """`sum` is a hits rule: a rating's refusal is AGGREGATE_RULE_REFUSED, naming why and
    ending with the type's accepted schema."""
    for agg in ("sum", {"pages": "sum"}, {"documents": "sum"}):
        message = _error({"name": "has sky", "type": type_, "options": {"aggregate": agg}})
        assert "options: aggregate 'sum' is not a rating rule (scores do not add): " in message
        assert accepts in message
        if type_ != "llm":
            assert ANSWER_ACCEPTS["rating"] not in message


@pytest.mark.parametrize("criterion, type_, why", [
    ({"name": "x", "type": "text", "options": {"answer": {"type": "rating"}, "aggregate": "sum"}},
     "rating", "scores do not add"),
    ({"name": "x", "options": {"answer": {"type": "label", "kind": "yesno"},
                               "aggregate": {"documents": "sum"}}}, "label", "labels do not add"),
])
def test_sum_is_refused_on_a_rating_or_a_label(criterion, type_, why):
    message = _error(criterion)
    assert f"aggregate 'sum' is not a {type_} rule ({why})" in message
    assert (ANSWER_ACCEPTS["rating"] if type_ == "rating" else config.ANSWER_ACCEPTS_KIND["yesno"]) in message


def test_sum_is_fine_on_hits():
    c = CriterionInput(
        name="x", type="text", options={"aggregate": {"documents": "sum", "pages": "any"}}
    )
    assert c.aggregate_rules() == {"pages": "any", "documents": "sum"}
    c = CriterionInput(name="x", options={"answer": {"type": "hits", "pass": {"min": 2}},
                                          "aggregate": {"pages": "mean", "documents": "sum"}})
    assert c.aggregate_rules() == {"pages": "mean", "documents": "sum"}


def test_a_text_documents_sum_after_a_pages_mean_is_accepted():
    """ZT-603 phase 3b: a pages `mean` hands each document its MEAN COUNT, which a documents
    `sum` adds — the stop-gap's 400 (`AGGREGATE_MEAN_THEN_SUM`) is gone."""
    assert not hasattr(config, "AGGREGATE_MEAN_THEN_SUM")
    c = CriterionInput(name="Net 30", type="text",
                       options={"aggregate": {"pages": "mean", "documents": "sum"}})
    assert c.aggregate_rules() == {"pages": "mean", "documents": "sum"}
    c = CriterionInput(name="Net 30", type="text", options={"aggregate": {"pages": "sum", "documents": "mean"}})
    assert c.aggregate_rules() == {"pages": "sum", "documents": "mean"}


def test_an_omitted_text_documents_level_defaults_to_sum():
    """An omitted level is the type's default — after a given pages `mean` too (the stop-gap's
    `mean` default is gone)."""
    c = CriterionInput(name="Net 30", type="text", options={"aggregate": {"pages": "mean"}})
    assert c.aggregate_rules() == {"pages": "mean", "documents": "sum"}
    assert c.resolved_options()["aggregate"] == c.aggregate_rules()
    for given, expected in (({"pages": "any"}, ("any", "sum")), ({"documents": "mean"}, ("sum", "mean")),
                            ("mean", ("mean", "mean")), ("worst", ("worst", "worst"))):
        rules = CriterionInput(name="x", type="text", options={"aggregate": given}).aggregate_rules()
        assert (rules["pages"], rules["documents"]) == expected, given
    c = CriterionInput(name="x", type="text", options={"scope": "document", "aggregate": {"pages": "mean"}})
    assert c.aggregate_rules()["documents"] == "sum"


@pytest.mark.parametrize(
    "agg, fragment",
    [
        ("median", "aggregate must be one of any, worst, all, mean, sum"),
        ({"page": "any"}, "unknown level(s) ['page']"),
        ({"pages": "best"}, "got pages: 'best'"),
        (3, "got int"),
    ],
)
def test_bad_aggregates_are_refused(agg, fragment):
    assert fragment in _error({"name": "x", "options": {"aggregate": agg}})


def test_text_scope():
    assert CriterionInput(name="x", type="text").scope() == "page"
    c = CriterionInput(name="x", type="text", options={"scope": "document"})
    assert c.scope() == "document" and c.resolved_options()["scope"] == "document"
    assert CriterionInput(name="x", type="llm").scope() == "page"
    assert "options.scope" in _error({"name": "x", "type": "text", "options": {"scope": "book"}})
    assert "options.scope: Extra inputs" in _error({"name": "x", "options": {"scope": "document"}})


# ── GET /criterion-types' payload ──────────────────────────────────────────


def test_criterion_types_payload():
    payload = criterion_types()
    assert set(payload["types"]) == set(criterion_options.OPTIONS_MODELS)
    for type_, entry in payload["types"].items():
        assert entry["options_schema"]["additionalProperties"] is False, type_
        assert set(entry["defaults"]) <= set(entry["options_schema"]["properties"]), type_
    assert payload["types"]["text"]["defaults"]["pattern"] == "<name>"
    assert payload["types"]["text"]["caps"] == {"pattern_max_chars": 500, "hits_max": HITS_CAP}
    # options.answer: text takes it (hits / rating), min_count is gone; the defaults carry it.
    assert "answer" in payload["types"]["text"]["options_schema"]["properties"]
    assert "min_count" not in payload["types"]["text"]["options_schema"]["properties"]
    assert payload["types"]["text"]["defaults"]["answer"] == {"type": "hits", "pass": {"min": 1},
                                                              "up_to": None}
    assert payload["types"]["llm"]["defaults"]["answer"] == {"type": "rating",
                                                             "pass": dict(DEFAULT_RATING_PASS)}
    assert payload["aggregate"]["defaults"]["text (rating)"] == {"pages": "any", "documents": "any"}
    assert "text (pages 'mean' given)" not in payload["aggregate"]["defaults"]
    assert payload["aggregate"]["rules"]["sum"] == config.AGGREGATE_RULE_SUM
    assert payload["answer"]["types"]["text"] == ["hits", "rating"]
    # answer_labels: CLASSIFIER_ANSWER_MAX_LABELS (typed options.answer, phase 3).
    assert payload["types"]["llm"]["caps"] == {"max_attempts": LLM_BBOX_MAX_ATTEMPTS,
                                               "answer_labels": config.ANSWER_MAX_LABELS}
    assert payload["types"]["text"]["defaults"]["aggregate"] == {"pages": "sum", "documents": "sum"}
    assert payload["types"]["text"]["defaults"]["scope"] == "page"
    assert payload["aggregate"]["rules"]["all"] == "alias of worst"
    assert payload["aggregate"]["defaults"]["llm (hint presence)"] == {
        "pages": "any", "documents": "all"
    }
    # options.model: on llm and cv, never in a type's defaults (only when sent).
    for type_ in ("llm", "cv"):
        assert "model" in payload["types"][type_]["options_schema"]["properties"]
        assert "model" not in payload["types"][type_]["defaults"]
    for type_ in ("text", "detector"):
        assert "model" not in payload["types"][type_]["options_schema"]["properties"]
    assert payload["model"]["default"] in payload["model"]["models"]


# ── The two input caps are config knobs ────────────────────────────────────


def test_criterion_name_cap_is_the_config_knob():
    CriterionInput(name="x" * CRITERION_NAME_MAX_CHARS, type="llm")
    with pytest.raises(ValidationError):
        CriterionInput(name="x" * (CRITERION_NAME_MAX_CHARS + 1), type="llm")
    assert f"1-{CRITERION_NAME_MAX_CHARS} characters" in criterion_types()["shared_fields"]["name"]


def test_the_hits_cap_bounds_pass_min():
    """CLASSIFIER_HITS_CAP (config.HITS_CAP) bounds a text hits answer's pass.min."""
    CriterionInput(name="total", type="text", options={"answer": {"type": "hits", "pass": {"min": HITS_CAP}}})
    with pytest.raises(ValidationError):
        CriterionInput(name="total", type="text",
                       options={"answer": {"type": "hits", "pass": {"min": HITS_CAP + 1}}})


# ── options.answer on text, cv, detector (ZT-603 phase 3b) ──────────────────────────────


@pytest.mark.parametrize("criterion, path", [
    ({"name": "x", "type": "text", "options": {"min_count": 2}}, "options.min_count"),
    ({"name": "x", "type": "text", "min_count": 2}, "min_count"),
    ({"name": "x", "type": "text", "pattern": "x"}, "pattern"),
])
def test_a_key_the_criterion_does_not_have_is_an_unknown_key(criterion, path):
    """A text criterion's threshold is options.answer.pass.min and its search settings live in
    options; any other key is pydantic's unknown-key 400."""
    message = _error(criterion)
    assert f"{path}: Extra inputs are not permitted" in message


@pytest.mark.parametrize("type_", ["cv", "detector"])
def test_answer_on_cv_and_detector_states_their_fixed_rating(type_):
    message = _error({"name": "sharpness", "type": type_, "options": {"answer": {"type": "rating"}}})
    assert ANSWER_FIXED_RATING[type_] in message and ANSWER_ACCEPTS["rating"] not in message
    assert "options.answer: " + ANSWER_FIXED_RATING[type_] in message
    # The aggregate rule's refusal names its own location only (never a second options.answer:).
    rule = _error({"name": "sharpness", "type": type_, "options": {"aggregate": {"pages": "sum"}}})
    assert ANSWER_FIXED_RATING[type_] in rule and "options.answer: " not in rule


def test_text_takes_hits_and_rating_and_refuses_a_label():
    hits = CriterionInput(name="Net 30", type="text", options={"answer": {"type": "hits", "pass": {"min": 2}}})
    assert hits.answer_type() == "hits"
    assert hits.resolved_options()["answer"] == {"type": "hits", "pass": {"min": 2}, "up_to": None}
    rating = CriterionInput(name="Net 30", type="text", options={"answer": {"type": "rating", "pass": {"min": 8}}})
    assert rating.answer_type() == "rating"
    assert rating.resolved_options()["answer"] == {"type": "rating", "pass": {"min": 8, "marginal_min": 4}}
    message = _error({"name": "x", "type": "text", "options": {"answer": {"type": "label", "kind": "yesno"}}})
    assert config.TEXT_ANSWER_TYPE_REFUSED.format(
        type="label", why=config.TEXT_ANSWER_TYPE_WHY["label"],
        criterion_accepts=config.CRITERION_ACCEPTS["text"], accepts_hits=ANSWER_ACCEPTS["hits"],
        accepts_rating=ANSWER_ACCEPTS["rating"]) in message
    # A value is llm only: a text search reads no value off the page.
    message = _error({"name": "x", "type": "text", "options": {"answer": {"type": "value"}}})
    assert config.TEXT_ANSWER_TYPE_REFUSED.format(
        type="value", why=config.TEXT_ANSWER_TYPE_WHY["value"],
        criterion_accepts=config.CRITERION_ACCEPTS["text"], accepts_hits=ANSWER_ACCEPTS["hits"],
        accepts_rating=ANSWER_ACCEPTS["rating"]) in message
    message = _error({"name": "x", "type": "text", "options": {"answer": {"type": "hits", "up_to": 5}}})
    assert config.HITS_UP_TO_TEXT.format(accepts=ANSWER_ACCEPTS["hits"]) in message


@pytest.mark.parametrize("type_, answer, resolved", [
    ("llm", {"type": "rating", "pass": {}}, {"type": "rating", "pass": dict(DEFAULT_RATING_PASS)}),
    ("llm", {"type": "hits", "pass": {}}, {"type": "hits", "pass": {"min": 1}, "up_to": None}),
    ("text", {"type": "hits", "pass": {}}, {"type": "hits", "pass": {"min": 1}, "up_to": None}),
    ("llm", {"type": "label", "kind": "yesno", "pass": {}},
     {"type": "label", "kind": "yesno", "yes_means": None, "no_means": None, "pass": {"labels": ["yes"]},
      "debias": False}),
])
def test_an_empty_pass_block_is_the_types_defaults(type_, answer, resolved):
    c = CriterionInput(name="x", type=type_, options={"answer": answer})
    assert c.resolved_options()["answer"] == resolved
    # ... and equals unset in the criterion's identity.
    unset = CriterionInput(name="x", type=type_, options={"answer": {k: v for k, v in answer.items() if k != "pass"}})
    assert criterion_options.identity(c.resolved_options(), type_) == \
        criterion_options.identity(unset.resolved_options(), type_)


def test_identity_drops_the_null_answer_and_keeps_a_custom_pass_block():
    for type_ in ("llm", "text"):
        plain = CriterionInput(name="x", type=type_)
        assert "answer" not in criterion_options.identity(plain.resolved_options(), type_)
    custom = CriterionInput(name="x", options={"answer": {"type": "rating", "pass": {"min": 9}}})
    assert criterion_options.identity(custom.resolved_options(), "llm")["answer"] == {
        "type": "rating", "pass": {"min": 9, "marginal_min": 4}}
    custom = CriterionInput(name="x", type="text", options={"answer": {"type": "hits", "pass": {"min": 3}}})
    assert criterion_options.identity(custom.resolved_options(), "text")["answer"]["pass"] == {"min": 3}


@pytest.mark.parametrize("criterion", [
    {"name": "x"},
    {"name": "x", "options": {"answer": {"type": "rating", "pass": {"min": 8.5, "marginal_min": 5}}}},
    {"name": "x", "score": False, "options": {"boxes": True, "answer": {"type": "rating"}}},
    {"name": "x", "options": {"answer": {"type": "hits", "pass": {"min": 3}}}},
    {"name": "x", "score": False, "options": {"answer": {"type": "hits"}}},
    {"name": "x", "score": False, "options": {"answer": {"type": "hits", "up_to": 20}}},
    {"name": "x", "type": "text"},
    {"name": "x", "type": "text", "score": False},
    {"name": "x", "type": "text", "options": {"answer": {"type": "rating", "pass": {"min": 7.4}}}},
    {"name": "x", "options": {"answer": {"type": "label", "kind": "levels", "levels": ["a", "b", "c"],
                                         "pass": {"labels": ["c", "b"]}}}},
])
def test_every_resolved_form_round_trips(criterion):
    """The round trip: the resolved form is a VALID input — the runner's
    ``model_validate(model_dump())``, from_job's ``model_dump(mode="json")`` and the resolved
    answer itself all validate back to the same resolution (the dump key is ``pass``)."""
    c = CriterionInput.model_validate(criterion)
    resolved = c.resolved_options()
    again = CriterionInput.model_validate(c.model_dump())
    assert again.resolved_options() == resolved
    as_json = CriterionInput.model_validate(c.model_dump(mode="json"))
    assert as_json.resolved_options() == resolved
    dumped = c.model_dump()["options"]["answer"]
    assert dumped is None or "pass" in dumped and "pass_" not in dumped
    fed_back = CriterionInput.model_validate({**criterion, "options": {
        **(criterion.get("options") or {}), "answer": resolved["answer"]}})
    assert fed_back.resolved_options()["answer"] == resolved["answer"]


def test_adaptive_on_a_custom_rating_block_needs_its_own_threshold():
    """Every fitted escalate_below.rating is fitted on the default bands — so adaptive on a
    non-default rating pass block must send options.escalate_below."""
    with pytest.raises(ValidationError) as exc:
        CriterionInput.model_validate({"name": "has a roof", "options": {
            "mode": "adaptive", "answer": {"type": "rating", "pass": {"min": 9}}}})
    message = validation.validation_message(exc.value)
    assert "criterion 'has a roof': mode 'adaptive' escalates" in message
    assert '{"min": 9, "marginal_min": 4}' in message and ANSWER_ACCEPTS["rating"] in message
    # Its own threshold, or the default block, is fine.
    CriterionInput.model_validate({"name": "x", "options": {
        "mode": "adaptive", "escalate_below": 60, "answer": {"type": "rating", "pass": {"min": 9}}}})
    CriterionInput.model_validate({"name": "x", "options": {
        "mode": "adaptive", "answer": {"type": "rating", "pass": {"min": 7, "marginal_min": 4.0}}}})


def test_a_rating_pass_block_may_be_guided_by_references():
    """A rating with its own pass block takes options.reference (its examples are
    re-judged under its block) — and so, since ZT-603 phase 7b, does every answer type."""
    c = CriterionInput.model_validate({"name": "x", "options": {
        "answer": {"type": "rating", "pass": {"min": 8}}, "reference": {}}})
    assert c.guided_by_llm()
    hits = CriterionInput.model_validate({"name": "x", "options": {
        "answer": {"type": "hits"}, "reference": {"combine": "mean"}}})
    assert hits.guided_by_llm() and hits.resolved_options()["reference"]["combine"] == "mean"
    # hits never sums its guided calls (the Literal has no sum): pydantic's literal 400.
    message = _error({"name": "x", "options": {"answer": {"type": "hits"},
                                               "reference": {"combine": "sum"}}})
    assert "options.reference.combine" in message


# ── key: reference matching only ───────────────────────────────────────────


def test_key_is_optional_stripped_and_round_trips():
    assert CriterionInput(name="x").key is None
    c = CriterionInput.model_validate({"name": "x", "key": "  is this a shape  "})
    assert c.key == "is this a shape"
    assert c.model_dump()["key"] == "is this a shape"
    assert CriterionInput.model_validate(c.model_dump()).key == "is this a shape"
    # A key is no option: it changes nothing a criterion resolves to.
    assert c.resolved_options() == CriterionInput(name="x").resolved_options()


@pytest.mark.parametrize("key, fragment", [
    ("", "a key cannot be blank"),
    ("   ", "a key cannot be blank"),
    ("k" * (CRITERION_NAME_MAX_CHARS + 1), "at most 200 characters"),
    (7, "valid string"),
])
def test_bad_keys_are_refused_with_the_field_named(key, fragment):
    message = _error({"name": "x", "key": key})
    assert "criteria.0.key" in message and fragment in message


def test_a_key_at_the_name_cap_is_accepted():
    assert CriterionInput(name="x", key="k" * CRITERION_NAME_MAX_CHARS).key


@pytest.mark.parametrize("criterion", [
    {"name": "has a roof", "type": "llm"},
    {"name": "Total", "type": "text"},
    {"name": "sharpness", "type": "cv"},
    {"name": "has a house", "type": "cv", "options": {"fallback": "llm"}},
    {"name": "has bicycle", "type": "detector"},
])
def test_a_key_is_accepted_on_every_type(criterion):
    assert _request({**criterion, "key": "k"}).criteria[0].key == "k"


def test_keys_may_repeat_on_assess_but_are_unique_in_a_reference():
    request = _request(
        {"name": "is this square", "key": "shape"},
        {"name": "is this rectangle", "key": "SHAPE"},
        {"name": "unkeyed"},
        {"name": "also unkeyed"},
    )
    assert [c.key for c in request.criteria] == ["shape", "SHAPE", None, None]
    with pytest.raises(ValueError) as exc:
        check_unique_keys(request.criteria)
    assert str(exc.value).startswith(
        "key 'SHAPE' is on both 'is this square' and 'is this rectangle'"
    )
    check_unique_keys(request.criteria[1:])  # one key, two key-less: fine


# ── options.reference ──────────────────────────────────────────────────────


def test_reference_resolves_only_when_sent():
    plain = CriterionInput(name="has a roof").resolved_options()
    assert "reference" not in plain
    guided = CriterionInput(name="has a roof", options={"reference": {}}).resolved_options()
    # The loop off: reference.boxes null.
    assert guided["reference"] == {"criterion": "has a roof", "combine": "any", "boxes": None}
    assert {k: v for k, v in guided.items() if k != "reference"} == plain
    located = CriterionInput(name="has a roof", options={
        "hint": "presence", "boxes": True, "reference": {}}).resolved_options()
    assert located["reference"] == {"criterion": "has a roof", "combine": "any", "boxes": {
        "ask": False, "refine": False, "verify": False, "text": False}}
    cv = CriterionInput(name="has a house", type="cv",
                        options={"reference": {"criterion": "a house", "combine": "mean"}})
    assert cv.resolved_options()["reference"]["criterion"] == "a house"


@pytest.mark.parametrize("criterion, fragment", [
    ({"name": "x", "type": "text", "options": {"reference": {}}}, "references guide the vision model"),
    ({"name": "x", "type": "detector", "options": {"reference": {}}}, "references guide the vision model"),
    ({"name": "sharpness", "type": "cv", "options": {"reference": {}}}, "OpenCV detector"),
    ({"name": "has a house", "type": "cv", "options": {"fallback": "detector", "reference": {}}},
     "the detector service"),
    ({"name": "x", "options": {"reference": {"boxes": {"ask": True}}}},
     "runs only with options.boxes (true, or an object of loop settings)"),
    ({"name": "x", "options": {"hint": "quality", "boxes": True,
                               "reference": {"boxes": {"ask": True}}}}, "hint 'quality'"),
    ({"name": "x", "options": {"reference": {"position": "check"}}},
     "options.reference.position: Extra inputs are not permitted"),
    ({"name": "x", "type": "cv", "options": {"reference": {"boxes": {}}}},
     "llm fallback runs without boxes"),
    ({"name": "x", "options": {"reference": {"combine": "sum"}}}, "combine"),
    ({"name": "x", "options": {"reference": {"guide": True}}}, "guide"),
])
def test_bad_references_are_refused(criterion, fragment):
    with pytest.raises(ValidationError) as exc:
        CriterionInput.model_validate(criterion)
    assert fragment in validation.validation_message(exc.value)


def test_criterion_types_has_a_reference_block():
    from config import REFERENCE_MAX_PER_CRITERION

    block = criterion_types()["reference"]
    assert block["options_schema"]["additionalProperties"] is False
    assert set(block["defaults"]) == {"criterion", "combine", "boxes"}
    assert set(block["defaults"]["boxes"]) == {"ask", "refine", "verify", "text"}
    assert block["guided"] == config.REFERENCE_GUIDED_ONLY_WITH
    assert block["caps"]["max_per_criterion"] == REFERENCE_MAX_PER_CRITERION
    # Images per prompt is per MODEL now (GET /models), not a global cap.
    assert "images_per_llm_prompt" not in block["caps"]
    assert "GET /models" in block["requires_model"]
    assert "reference" in criterion_types()["types"]["llm"]["options_schema"]["properties"]
    assert "reference" not in criterion_types()["types"]["text"]["options_schema"]["properties"]
    # The matching order, stated where a caller reads the reference options.
    match = block["match"]
    assert match.index("options.reference.criterion") < match.index("`key`") < match.index(
        "`name`")
    assert "never falls back to its name" in match
    assert "key" in criterion_types()["shared_fields"]
    assert "never shown to the model" in criterion_types()["shared_fields"]["key"]
