"""``bin/grounding_experiment.py --fit-verify`` — the box loop's fast verify calibration, fitted
from the gate's own records (ZT-603 phase 5, brief § 4.3). No model calls.

Pinned here: the attempt labels (a hit's box 1; a miss, or any box on an absent pair, 0); what
is left out (a refused verify, a size mismatch, an errored run, a pair with no truth, no box); a
known temperature recovered from scripted records; the holdout check's numbers, raw vs
calibrated, with the band rule's acceptance; the refusals (a reasoned record, mixed tools in a
side, a record without box_mode, a guided loop-only record, the truth sets); the CLI's pairing
of the flags; and nothing printed but counts and rates — never a page, a criterion or a reason.
"""

from __future__ import annotations

import json
import math

import pytest

import config
from confidence import settings as confidence_settings
from llm import boxes as llm_boxes

from test_grounding_experiment import _out, _run, ge

PAGE = "zz-secret-page-41.png"
OTHER = "zz-secret-page-42.png"
CRITERION = "zz secret criterion amount"
ABSENT = "zz secret criterion chart"
HIT_BOX = [10, 10, 50, 50]          # centre (30, 30): inside the truth box
MISS_BOX = [200, 200, 260, 260]
TRUTH = {
    PAGE: {"criteria": {CRITERION: [[0, 0, 100, 100]]}, "absent": [ABSENT]},
    OTHER: {"criteria": {CRITERION: [[0, 0, 100, 100]]}},
}


def _distribution(p7: float) -> dict:
    """A verify readout's recorded distribution: score 7 (digit 6) at ``p7``, score 1 the rest."""
    return {str(s): (round(p7, 4) if s == 7 else round(1 - p7, 4) if s == 1 else 0.0) for s in range(1, 11)}


def _attempt(p7: float, box, *, error=None, calibrated=None, n=1) -> dict:
    readout = {"distribution": _distribution(p7), "coverage": 1.0, "unseen_bound": 0.0}
    if calibrated is not None:
        readout["calibrated"] = calibrated
    score = 7 if p7 > 0.5 else 1
    out = {"attempt": n, "bbox_px": box, "valid": True, "accepted": score >= 7, "mode": "fast",
           "verify_readout": readout}
    if error:
        out["verify_error"] = error
    else:
        out["verify_score"] = score
    return out


def _truth(tmp_path, name="truth.json", data=None):
    path = tmp_path / name
    path.write_text(json.dumps(data or TRUTH), encoding="utf-8")
    return path


def _q(p7: float, t: float) -> float:
    a, b = p7 ** (1 / t), (1 - p7) ** (1 / t)
    return a / (a + b)


def _exact(t_true: float, *, image=OTHER, criterion=CRITERION, k=200) -> list[dict]:
    """Records whose attempts hit exactly round(k × P(score >= 7 | t_true)) times per readout."""
    records = []
    for p7 in (0.2, 0.35, 0.45, 0.55, 0.65, 0.8, 0.9):
        hits = round(k * _q(p7, t_true))
        attempts = ([_attempt(p7, HIT_BOX)] * hits) + ([_attempt(p7, MISS_BOX)] * (k - hits))
        records.append(_run(image, criterion, mode="fast", attempts=attempts))
    return records


def test_a_known_temperature_is_recovered(tmp_path, capsys):
    t_true = min(confidence_settings.CALIBRATION_TEMPERATURE_GRID, key=lambda t: abs(t - 2.0))
    fit_file = _out(tmp_path / "fit.json", _exact(t_true))
    check_file = _out(tmp_path / "check.json", _exact(t_true))
    truth = _truth(tmp_path)
    summary = ge.fit_verify(str(fit_file), str(check_file), f"{truth},{truth}")
    fit = summary["fit"]
    assert fit["temperature"] == t_true and fit["n"] == 7 * 200
    assert fit["log_loss"] < fit["log_loss_raw"]
    check = summary["check"]
    assert check["calibrated"]["log_loss"] < check["raw"]["log_loss"]
    assert check["calibrated"]["ece"] < check["raw"]["ece"]
    assert check["calibrated"]["brier"] <= check["raw"]["brier"]
    leaf = summary["block"]["verify"]
    assert (leaf["temperature"], leaf["n"], leaf["ground_truth"]) == (t_true, 1400, "zt527")
    printed = capsys.readouterr().out
    assert "      calibration:" in printed and f"        verify: {{temperature: {t_true}" in printed
    for secret in (PAGE, OTHER, CRITERION, ABSENT):
        assert secret not in printed


def test_the_labels_and_what_is_left_out(tmp_path):
    records = [
        _run(PAGE, CRITERION, mode="fast", attempts=[_attempt(0.9, HIT_BOX), _attempt(0.9, MISS_BOX, n=2)]),
        # Any box on an absent pair should be rejected.
        _run(PAGE, ABSENT, mode="fast", expected="absent", attempts=[_attempt(0.9, HIT_BOX)]),
        # A refused verify: the calibration cannot change it.
        _run(OTHER, CRITERION, mode="fast", attempts=[_attempt(0.2, HIT_BOX, error="readout incomplete")]),
        # No truth for this pair; no box.
        _run(OTHER, "zz unknown", mode="fast", attempts=[_attempt(0.9, HIT_BOX)]),
        _run(OTHER, CRITERION, mode="fast", attempts=[_attempt(0.9, None)]),
        # An attempt that never reached the verify.
        _run(OTHER, CRITERION, mode="fast", attempts=[{"attempt": 1, "bbox_px": None, "valid": False,
                                                       "accepted": False, "mode": "fast"}]),
    ]
    tool, attempts, left_out = ge.verify_attempts(_out(tmp_path / "a.json", records), TRUTH)
    assert tool == "loop"
    assert [a["accept"] for a in attempts] == [1, 0, 0]
    assert left_out == {"unrated": 1, "no_truth": 1, "no_box": 1}
    e2e = [
        _run(PAGE, CRITERION, mode="fast", tool="e2e", attempts=[_attempt(0.9, HIT_BOX)]),
        _run(PAGE, CRITERION, mode="fast", tool="e2e", status="size_mismatch", attempts=[_attempt(0.9, HIT_BOX)]),
        _run(PAGE, CRITERION, mode="fast", tool="e2e", status="error"),
    ]
    tool, attempts, left_out = ge.verify_attempts(_out(tmp_path / "e.json", e2e, tool="e2e"), TRUTH)
    assert tool == "e2e" and [a["accept"] for a in attempts] == [1]
    assert left_out == {"size_mismatch": 1, "errored": 1}


def test_the_check_counts_the_band_rules_acceptance(tmp_path):
    attempts = [
        {"distribution": _distribution(0.6), "accept": 1, "score": 7, "calibrated": None},   # accepted, right
        {"distribution": _distribution(0.45), "accept": 1, "score": 1, "calibrated": None},  # rejected, right box
        {"distribution": _distribution(0.55), "accept": 0, "score": 7, "calibrated": None},  # accepted, wrong
        {"distribution": _distribution(0.3), "accept": 0, "score": 1, "calibrated": None},   # rejected, wrong
    ]
    raw = ge.verify_check(attempts, 1.0)
    assert (raw["right_boxes"], raw["right_accepted"], raw["wrong_boxes"], raw["wrong_rejected"]) == (2, 1, 2, 1)
    assert raw["right_accepted_rate"] == 0.5 and raw["wrong_rejected_rate"] == 0.5
    # A sharpening temperature (T 0.25: p^4) pushes 0.45 / 0.55 apart; nothing crosses 0.5.
    sharp = ge.verify_check(attempts, 0.25)
    assert sharp["right_accepted"] == 1 and sharp["wrong_rejected"] == 1
    # The raw log loss by hand.
    expected = -(math.log(0.6) + math.log(0.45) + math.log(0.45) + math.log(0.7)) / 4
    assert raw["log_loss"] == round(expected, 4)
    # The rule is production's: the line is llm.boxes' binding.
    assert ge._accepted(_distribution(0.6), 1.0) and not ge._accepted(_distribution(0.5), 1.0)
    assert llm_boxes.LLM_BBOX_VERIFY_PASS == config.LLM_BBOX_VERIFY_PASS == 7


def test_a_temperature_moves_the_acceptance_of_a_borderline_readout():
    # Two seen scores on either side of the line: P(>= 7) = 0.45 raw; at T 0.5 (squared)
    # 0.45² / (0.45² + 0.3² + 0.25²) = 0.57 — accepted.
    distribution = {str(s): {7: 0.45, 1: 0.3, 2: 0.25}.get(s, 0.0) for s in range(1, 11)}
    assert not ge._accepted(distribution, 1.0) and ge._accepted(distribution, 0.5)
    assert round(ge._accept_q({"distribution": distribution}, 0.5), 4) == 0.5704


@pytest.mark.parametrize("make, fragment", [
    (lambda tmp: _out(tmp / "r.json", [_run(PAGE, CRITERION, mode="reasoned")]), "fast-side files only"),
    (lambda tmp: _out(tmp / "n.json", [{k: v for k, v in _run(PAGE, CRITERION, mode="fast").items()
                                        if k != "box_mode"}]), "has no box_mode"),
    (lambda tmp: _out(tmp / "g.json", [_run(PAGE, CRITERION, mode="fast", config="all")]),
     "ran configuration 'all'; the verify fit is measured on unguided readouts .* --configs off"),
])
def test_what_it_refuses_in_a_file(tmp_path, make, fragment):
    with pytest.raises(SystemExit, match=fragment):
        ge.verify_attempts(make(tmp_path), TRUTH)


def test_one_tool_per_side_and_two_truth_sets(tmp_path):
    loop = _out(tmp_path / "loop.json", [_run(PAGE, CRITERION, mode="fast", attempts=[_attempt(0.9, HIT_BOX)])])
    e2e = _out(tmp_path / "e2e.json", [_run(PAGE, CRITERION, mode="fast", tool="e2e",
                                            attempts=[_attempt(0.9, HIT_BOX)])], tool="e2e")
    truth = _truth(tmp_path)
    with pytest.raises(SystemExit, match="one tool per side"):
        ge.fit_verify(f"{loop},{e2e}", str(loop), f"{truth},{truth}")
    with pytest.raises(SystemExit, match="--truth-sets FIT_TRUTH,CHECK_TRUTH"):
        ge.fit_verify(str(loop), str(loop), str(truth))
    # The two SIDES may be different tools (a loop-only fit, an end-to-end check).
    summary = ge.fit_verify(str(loop), str(e2e), f"{truth},{truth}")
    assert summary["sides"]["fit"]["tool"] == "loop" and summary["sides"]["check"]["tool"] == "e2e"


def test_already_calibrated_attempts_are_counted_and_read_raw(tmp_path):
    records = [_run(PAGE, CRITERION, mode="fast", attempts=[_attempt(0.6, HIT_BOX, calibrated=True)])]
    path = _out(tmp_path / "c.json", records)
    truth = _truth(tmp_path)
    summary = ge.fit_verify(str(path), str(path), f"{truth},{truth}")
    assert summary["sides"]["fit"]["already_calibrated"] == 1
    assert summary["sides"]["fit"]["raw_rule_disagrees"] == 0


@pytest.mark.parametrize("argv, message", [
    (["--truth-sets", "a,b"], "--truth-sets and --ground-truth only go with --fit-verify"),
    (["--fit-verify", "a", "b"], "--fit-verify needs --truth-sets"),
    (["--fit-verify", "a", "b", "--truth-sets", "x,y", "--gate", "c", "d"], "separate runs"),
])
def test_the_cli_pairs_its_flags(argv, message, capsys):
    with pytest.raises(SystemExit):
        ge.main(argv)
    assert message in capsys.readouterr().err


def test_the_cli_runs_the_fit(tmp_path, capsys):
    t_true = min(confidence_settings.CALIBRATION_TEMPERATURE_GRID, key=lambda t: abs(t - 0.5))
    fit_file = _out(tmp_path / "fit.json", _exact(t_true, k=100))
    truth = _truth(tmp_path)
    ge.main(["--fit-verify", str(fit_file), str(fit_file), "--truth-sets", f"{truth},{truth}",
             "--ground-truth", "zt527-ops"])
    printed = capsys.readouterr().out
    assert f"verify: {{temperature: {t_true}, n: 700," in printed and 'ground_truth: zt527-ops' in printed
    for secret in (PAGE, OTHER, CRITERION):
        assert secret not in printed
