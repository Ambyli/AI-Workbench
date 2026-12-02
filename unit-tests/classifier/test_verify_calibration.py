"""``fast.calibration.verify`` — the box loop's fast verify readout, calibrated (ZT-603 phase 5,
brief § 4.4).

The leaf is the BOX loop's, not an answer type's: ``FastCalibrations.verify``, read with
``FastConfig.calibration_for("verify")`` — so no ``escalate_below``. ``llm.boxes._verify_fast``
hands it to ``llm.confidence.rate_readout`` with the two-band block ``_verify_fast_pass()`` builds
(the band rule unchanged — it reads the calibrated masses). ``verify_readout`` keeps the RAW
distribution (D4') and, only on an entry with the leaf, ``calibrated`` (true when the calibration
rated this readout). The partial readout is never calibrated. Unset = today's raw rule and record,
byte for byte. qwen3.8-solo's checked-in leaf (fitted 2026-11-30) is taken away where a test needs
the raw readout (``test_box_mode``'s ``unset_solo``).

Pinned here: the leaf and its accessors (load, ``calibrated()``, ``GET /models``); unset =
byte-identical records and decisions; a temperature that flips a borderline readout either way,
the acceptance moving with it; a refused or massless readout records ``calibrated: false``;
``verify_partial`` unaffected; the record against the closed ``$defs/box_attempt``.
"""

from __future__ import annotations

import dataclasses
import json
import math

import pytest
from pydantic import ValidationError

import config
from llm import boxes as llm_boxes
from llm import confidence as llm_confidence
from llm import models as llm_models
from llm.models import FastCalibration, FastCalibrations, FastConfig, parse_registry

from test_box_mode import (
    GOOD_BOX,
    LOW_COVERAGE,
    NAME,
    UNSURE,
    BoxModel,
    _no_digit_top,
    _option_readout,
    _run,
    checked_in,  # noqa: F401 -- the fixtures
    solo,  # noqa: F401
    unset_solo,  # noqa: F401
)
from test_fast_mode import _data, _entry

QUICK = {"chat_template_kwargs": {"enable_thinking": False}, "top_logprobs": 20}


def _with_verify(spec, temperature):
    """``spec`` with ``fast.calibration.verify`` at ``temperature`` (None: unset)."""
    leaf = None if temperature is None else FastCalibration(temperature=temperature, n=12,
                                                            ground_truth="zt527")
    calibration = spec.fast.calibration.model_copy(update={"verify": leaf})
    return dataclasses.replace(spec, fast=spec.fast.model_copy(update={"calibration": calibration}))


# ---------------------------------------------------------------------------
# The leaf
# ---------------------------------------------------------------------------


def test_the_leaf_loads_and_is_read_by_calibration_for():
    fast = {**QUICK, "calibration": {"verify": {"temperature": 1.7, "n": 1800, "fitted_on": "2026-12-01",
                                                "ground_truth": "zt527"}}}
    block = parse_registry(_data(a=_entry("http://a:1/x", "a", fast=fast)), env={}).default.fast
    leaf = block.calibration_for(config.FAST_VERIFY_CALIBRATION)
    assert config.FAST_VERIFY_CALIBRATION == "verify"
    assert (leaf.temperature, leaf.n, leaf.ground_truth) == (1.7, 1800, "zt527")
    assert block.calibrated() == {"rating": False, "hits": False,
                                  "label": {"yesno": False, "choice": False, "levels": False}, "value": False,
                                  "verify": True}
    # Not an answer type: no escalate_below, and no kind.
    with pytest.raises(ValueError):
        block.escalate_below_for("verify")
    with pytest.raises(ValueError):
        block.calibration_for("verify", "yesno")
    assert "verify" not in block.escalate_below.model_dump()
    assert FastConfig.model_validate(QUICK).calibration_for("verify") is None


@pytest.mark.parametrize("bad", [
    {"escalate_below": {"verify": 50}},                       # no threshold: the box loop's leaf
    {"calibration": {"verify": {"temperature": 0}}},
    {"calibration": {"verify": {"temperature": 1.2, "bias": 0.1}}},  # Platt is yesno's only
    {"calibration": {"label": {"verify": {"temperature": 1.2}}}},
])
def test_what_the_leaf_refuses_at_load(bad):
    with pytest.raises(ValidationError):
        FastConfig.model_validate({**QUICK, **bad})


def test_get_models_reports_the_verify_leaf(checked_in):
    from api.introspection import list_models

    reg = parse_registry(_data(
        a=_entry("http://a:1/x", "a", fast={**QUICK, "calibration": {"verify": {"temperature": 1.3}}}),
        b=_entry("http://b:1/x", "b", fast=QUICK)), env={})
    previous = llm_models.use_registry(reg)
    try:
        payload = json.loads(list_models().body.decode("utf-8"))
    finally:
        llm_models.use_registry(previous)
    by_id = {m["id"]: m for m in payload["models"]}
    assert by_id["a"]["fast"]["calibrated"]["verify"] is True
    assert by_id["b"]["fast"]["calibrated"]["verify"] is False
    assert "temperature" not in json.dumps(by_id["a"]["fast"]["calibrated"])


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

# P(score >= 7) — digit 6 or more — is 0.45 raw (rejected); squared and renormalised (T 0.5)
# 0.2025 / 0.355 = 0.57 (accepted).
UNDER = {"6": 0.45, "0": 0.30, "1": 0.25}
# P(score >= 7) is 0.55 raw (accepted); at T 0.5 0.1525 / 0.355 = 0.43 (rejected).
OVER = {"6": 0.30, "7": 0.25, "0": 0.45}


def test_unset_is_byte_identical(solo, unset_solo, monkeypatch):
    assert solo.fast.calibration_for("verify").temperature == 3.3636   # the checked-in leaf
    assert unset_solo.fast.calibration_for("verify") is None           # ... taken away
    for top in (UNDER, OVER, UNSURE):
        base, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]), unset_solo)
        unset, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]),
                        _with_verify(solo, None))
        assert unset.as_dict() == base.as_dict()
        record = base.as_dict()["attempts"][0]
        assert set(record["verify_readout"]) == {"distribution", "coverage", "unseen_bound"}
        # The decision is the raw rule's.
        raw = llm_confidence.rate_readout(_option_readout({d: top.get(d, 0.0) for d in config.FAST_DIGITS}),
                                          llm_boxes._verify_fast_pass())
        assert base.attempts[0].verify_score == raw["score"]


@pytest.mark.parametrize("top, raw_accepted, calibrated_accepted, calibrated_score", [
    (UNDER, False, True, 7),
    (OVER, True, False, 1),
])
def test_a_temperature_flips_a_borderline_readout(solo, unset_solo, monkeypatch, top, raw_accepted,
                                                  calibrated_accepted, calibrated_score):
    raw, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]), unset_solo)
    assert raw.attempts[0].accepted is raw_accepted
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]), _with_verify(solo, 0.5))
    attempt = loc.attempts[0]
    assert attempt.accepted is calibrated_accepted and attempt.verify_score == calibrated_score
    record = loc.as_dict()["attempts"][0]
    # The RAW distribution, then whether the calibration rated it.
    assert record["verify_readout"]["distribution"] == raw.as_dict()["attempts"][0]["verify_readout"]["distribution"]
    assert record["verify_readout"]["distribution"]["7"] == top["6"]
    assert record["verify_readout"]["calibrated"] is True
    if not calibrated_accepted:
        assert attempt.reject == config.BOX_VERIFY_REJECT.format(
            box="[100, 200, 300, 400]", name=NAME, score=calibrated_score)


def test_the_calibrated_band_mass_is_softmax_at_t(solo):
    readout = _option_readout({d: UNDER.get(d, 0.0) for d in config.FAST_DIGITS})
    rated = llm_confidence.rate_readout(readout, llm_boxes._verify_fast_pass(),
                                        FastCalibration(temperature=0.5))
    weights = {d: p ** 2 for d, p in UNDER.items()}
    expected = weights["6"] / sum(weights.values())          # 0.2025 / 0.355
    assert round(expected, 4) == 0.5704
    assert math.isclose(rated["block"]["band"]["PASS"], round(expected, 4))
    assert rated["verdict"] == "PASS" and rated["score"] == 7


@pytest.mark.parametrize("visible, why", [
    (LOW_COVERAGE, "refused"),
    ("no mass", "no mass"),
])
def test_an_unrated_readout_records_calibrated_false(solo, monkeypatch, visible, why):
    spec = _with_verify(solo, 0.5)
    if visible == "no mass":
        spec = dataclasses.replace(spec, fast=spec.fast.model_copy(update={"min_coverage": 0.0}))
        visible = _no_digit_top()
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[visible]), spec)
    record = loc.as_dict()["attempts"][0]
    assert loc.attempts[0].verify_score is None and record["verify_error"]
    assert record["verify_readout"]["calibrated"] is False, why


def test_verify_partial_is_unaffected(solo, unset_solo, monkeypatch):
    yes = {"A": 0.6, "B": 0.4}
    runs = {}
    for name, spec in (("raw", unset_solo), ("calibrated", _with_verify(solo, 0.5))):
        loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE], partial=[yes]),
                      spec, verify_partial=True)
        runs[name] = loc.as_dict()["attempts"][0]
    raw, calibrated = runs["raw"], runs["calibrated"]
    assert calibrated["verify_partial"] is raw["verify_partial"] is True
    assert calibrated["verify_partial_readout"] == raw["verify_partial_readout"]
    assert "calibrated" not in calibrated["verify_partial_readout"]
    assert calibrated["verify_readout"]["calibrated"] is True and "calibrated" not in raw["verify_readout"]


def test_a_calibrated_attempt_validates_against_the_published_schema(solo, unset_solo, monkeypatch):
    from common.apidocs import schemas as apidocs_schemas

    root = __import__("pathlib").Path(__file__).resolve().parents[2]
    schema_file = apidocs_schemas.load_schemas(root / "ai" / "classifier" / "classifier.schemas.json")
    attempt_schema = apidocs_schemas.standalone({"$ref": "#/$defs/box_attempt"}, schema_file.defs)
    for spec, visible in ((_with_verify(solo, 0.5), UNDER), (_with_verify(solo, 0.5), LOW_COVERAGE),
                          (unset_solo, UNDER)):
        loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[visible],
                                            partial=[{"A": 0.1, "B": 0.9}]), spec, verify_partial=True)
        for record in loc.as_dict()["attempts"]:
            assert apidocs_schemas.validate(attempt_schema, record) == [], record
    # `calibrated` is a boolean; the partial readout's record never has one.
    record = loc.as_dict()["attempts"][0]
    bad = {**record, "verify_readout": {**record["verify_readout"], "calibrated": "yes"}}
    assert apidocs_schemas.validate(attempt_schema, bad) != []
