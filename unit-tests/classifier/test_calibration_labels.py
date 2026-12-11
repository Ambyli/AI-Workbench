"""``bin/confidence_calibration.py --mode fast --answer yesno | choice`` (ZT-603 phase 5, brief
§§ 2.3-2.4) — the label calibration fit and order stability, on scripted readouts.

Pinned here:

  * the yes / no path end to end — three readouts per unit (given and reversed in one debiased
    fast pass, the reasoned label call on the escalation model), the truth (PASS = yes, FAIL =
    no, MARGINAL left out), the hint filter (F1: presence by default), each record's two
    readouts' own data, the printed block loading into a ``fast:`` block;
  * the choice path (its own choice answer; the truth the label's text, matched by its key);
  * the Platt fit recovering a known ``(T, bias)`` from synthetic data, and the choice
    temperature fit;
  * the order-stability numbers on a scripted first-position lean, and its four answers —
    given raw / calibrated, reversed raw, and the debiased answer as production forms it (the
    mean of the two RAW readouts, never calibrated);
  * the holdout flags (``--temperature`` / ``--bias`` / ``--escalate-below``, ``--no-fit``) and
    the refusals of the new flags;
  * no model, page or criterion text — nor a label's — in anything printed.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import pathlib
import random
import textwrap
import types

import pytest
import yaml

import config
from common.logprobs import platt
from confidence import settings as confidence_settings
from inference import reading as inference_reading
from inference import transport
from llm import client as llm_client
from models import _fast
from models import registry as models_registry
from models import settings as models_settings
from usage import ledger

from test_fast_mode import _png, readout_response
from test_label_answers import E2E, QUICK, Typed, _model_entry, _user_of, e2e  # noqa: F401

_TOOL = pathlib.Path(__file__).resolve().parents[2] / "ai" / "classifier" / "bin" / "confidence_calibration.py"
_spec = importlib.util.spec_from_file_location("confidence_calibration_labels", _TOOL)
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

# Criterion names and label texts that must never reach the terminal.
SECRET_A = "the meter serial ZX-41 is legible"
SECRET_B = "the roof photo shows the rails"
SECRET_Q = "the shading looks acceptable"
REASON = "the model's own private words"


def _args(tmp_path, docs, criteria, labels, **extra) -> argparse.Namespace:
    return argparse.Namespace(**{
        "docs": str(docs), "criteria": str(criteria), "labels": str(labels), "model": "quick",
        "escalation_model": None, "concurrency": 1, "samples": 1, "export_labels": None,
        "deliberate_reasoning": "xhigh", "deliberate_max_tokens": 32768, "deliberate_timeout": 900,
        "out": str(tmp_path / "out.json"), "mode": "fast", "max_accuracy_loss": 0.01,
        "ground_truth": "human", **extra,
    })


def _restore(monkeypatch):
    # The tool installs its meter and readout capture process-wide; restored here.
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)


def _docs(tmp_path, names=("a.png", "b.png")):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in names:
        (docs / name).write_bytes(_png())
    return docs


class Biased(Typed):
    """``Typed`` (a readout written on the prompt's own symbols), plus a first-position lean:
    ``lean`` is moved from the second-listed label to the first-listed one in every readout."""

    def __init__(self, tops, lean=0.0, **kw):
        super().__init__(tops=tops, **kw)
        self.lean = lean

    async def __call__(self, prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt and self.lean:
            spec = transport._target.get()
            self.calls.append((spec.id, prompt))
            from test_label_answers import _SYMBOL, _name_of

            listed = _SYMBOL.findall(_user_of(prompt))           # [(symbol, label)] in order
            top = dict(self.tops[_name_of(prompt)])
            first, second = listed[0][1], listed[1][1]
            moved = min(self.lean, top[second])
            top[first] += moved
            top[second] -= moved
            symbols = {label: symbol for symbol, label in listed}
            return readout_response({symbols[k]: v for k, v in top.items() if v > 0})
        return await super().__call__(prompt)


def _yesno_setup(tmp_path):
    docs = _docs(tmp_path)
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([
        {"name": SECRET_A, "options": {"hint": "presence"}},
        {"name": SECRET_B, "options": {"hint": "presence"}},
        {"name": SECRET_Q, "options": {"hint": "quality"}},
    ]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({
        "a.png": {SECRET_A: "PASS", SECRET_B: "FAIL", SECRET_Q: "PASS"},
        "b.png": {SECRET_A: "MARGINAL", SECRET_B: "fail"},
    }), encoding="utf-8")
    return docs, criteria, labels


def test_the_yesno_path_end_to_end(e2e, monkeypatch, tmp_path, capsys):
    docs, criteria, labels = _yesno_setup(tmp_path)
    model = Biased(tops={SECRET_A: {"yes": 0.8, "no": 0.2}, SECRET_B: {"yes": 0.3, "no": 0.7},
                         SECRET_Q: {"yes": 0.5, "no": 0.5}},
                   lean=0.1, answers={SECRET_A: ("yes", 90, REASON), SECRET_B: ("no", 80, REASON)})
    monkeypatch.setattr(transport, "_send", model)
    _restore(monkeypatch)
    summary = asyncio.run(cc.run(_args(tmp_path, docs, criteria, labels, answer="yesno")))

    assert (summary["answer"], summary["model"], summary["escalation_model"]) == ("yesno", "quick", "reasoner")
    # F1: the quality criterion is left out; 2 presence criteria × 2 pages, one MARGINAL.
    assert summary["hints"] == {"kept": ["presence"], "criteria_kept": 4, "criteria_left_out": 2}
    assert summary["units"] == 4 and summary["labelled"] == 3
    assert summary["left_out"] == {"marginal": 1}
    # Three readouts per unit: given and reversed (both quick), the reasoned label call.
    readouts = [p for m, p in model.calls if p.get("logprobs") is True]
    assert len(readouts) == 8 and {m for m, p in model.calls if p.get("logprobs") is True} == {"quick"}
    reasoned = [m for m, p in model.calls if config.LABEL_INSTRUCTION in _user_of(p)]
    assert reasoned and set(reasoned) == {"reasoner"}

    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    rec = next(r for r in report["records"] if r["criterion"] == SECRET_A and r["file"] == "a.png")
    assert rec["truth"] == 0 and rec["truth_status"] == "ok" and rec["judged"] is True and rec["pass"] == [0]
    assert rec["scheme"] == "letters" and rec["symbols"] == ["A", "B"]
    given, reversed_ = rec["readouts"]["given"], rec["readouts"]["reversed"]
    assert given["readout"] == reversed_["readout"] == "ok"
    # Each readout's own data, keyed by its symbol: given A = yes (0.8 + the lean), reversed A = no.
    assert given["probs"]["A"] == pytest.approx(0.9) and reversed_["probs"]["A"] == pytest.approx(0.3)
    assert set(given) == {"readout", "probs", "logprobs", "coverage", "unseen_bound", "seconds"}
    assert rec["reasoned"] == {"index": 0, "confidence": 90}
    # The lean moves P(yes) by +0.1 given and -0.1 reversed: no flip on these units, |dP(yes)| 0.2.
    stability = summary["order_stability"]
    assert stability["units"] == 4 and stability["labelled"] == 3
    assert stability["mean_abs_delta_p"] == pytest.approx(0.2, abs=1e-4)
    assert stability["first_position_lean"] == pytest.approx(0.1, abs=1e-4)
    # The answers production can give, in print order: no calibrated reversed or debiased row.
    assert list(stability["accuracy"]) == ["given_raw", "given_calibrated", "reversed_raw", "debiased_raw"]
    assert stability["accuracy"]["debiased_raw"]["accuracy"] == 1.0
    fit = summary["temperature_fit"]
    assert summary["temperature_source"] == "fitted" and fit["n"] == 3

    printed = capsys.readouterr().out
    for secret in (SECRET_A, SECRET_B, SECRET_Q, REASON):
        assert secret not in printed
    assert "Order stability" in printed and "first-position lean" in printed
    assert "debiased_raw" in printed and "debiased_calibrated" not in printed
    # The printed block is a valid models.yaml `fast:` block.
    tail = printed[printed.index("      calibration:"):].splitlines()
    snippet = "\n".join(line for line in tail[:tail.index("")] if line.startswith("      "))
    loaded = yaml.safe_load(textwrap.dedent(snippet))
    fast = _fast.FastConfig.model_validate({**QUICK, **loaded})
    leaf = fast.calibration_for("label", "yesno")
    assert (leaf.temperature, leaf.bias, leaf.n, leaf.ground_truth) == (
        fit["temperature"], fit["bias"], 3, "human")
    assert fast.escalate_below_for("label", "yesno") == summary["suggested_escalate_below"]


def test_the_hints_flag_keeps_quality_too(e2e, monkeypatch, tmp_path):
    docs, criteria, labels = _yesno_setup(tmp_path)
    monkeypatch.setattr(transport, "_send", Typed(tops={SECRET_A: {"yes": 0.8, "no": 0.2},
                                                        SECRET_B: {"yes": 0.3, "no": 0.7},
                                                        SECRET_Q: {"yes": 0.6, "no": 0.4}}))
    _restore(monkeypatch)
    summary = asyncio.run(cc.run(_args(tmp_path, docs, criteria, labels, answer="yesno",
                                       hints="presence,quality")))
    assert summary["hints"]["criteria_left_out"] == 0 and summary["labelled"] == 4
    # Quality on b.png has no label: unlabelled, left out of the truth.
    assert summary["left_out"] == {"marginal": 1, "unlabelled": 1}


def test_the_choice_path(e2e, monkeypatch, tmp_path, capsys):
    docs = _docs(tmp_path, ("a.png",))
    issuers = ["Pacific Gas", "Edison South", {"label": "Somebody Else", "means": "another issuer"}]
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([
        {"name": SECRET_A, "options": {"answer": {"type": "label", "kind": "choice", "labels": issuers}}},
        {"name": SECRET_B, "options": {"answer": {"type": "label", "kind": "choice", "labels": issuers,
                                                  "pass": {"labels": ["Pacific Gas"]}}}},
    ]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"a.png": {SECRET_A: "edison  SOUTH", SECRET_B: "nobody"}}), encoding="utf-8")
    model = Typed(tops={SECRET_A: {"Pacific Gas": 0.2, "Edison South": 0.7, "Somebody Else": 0.1},
                        SECRET_B: {"Pacific Gas": 0.6, "Edison South": 0.3, "Somebody Else": 0.1}},
                  answers={SECRET_A: ("Edison South", 85, REASON)})
    monkeypatch.setattr(transport, "_send", model)
    _restore(monkeypatch)
    summary = asyncio.run(cc.run(_args(tmp_path, docs, criteria, labels, answer="choice")))
    assert summary["answer"] == "choice" and summary["hints"] is None
    assert summary["labelled"] == 1 and summary["left_out"] == {"unmatched": 1}
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    by_name = {r["criterion"]: r for r in report["records"]}
    assert by_name[SECRET_A]["truth"] == 1 and by_name[SECRET_A]["judged"] is False   # no pass: unjudged
    assert by_name[SECRET_B]["judged"] is True and by_name[SECRET_B]["pass"] == [0]
    assert by_name[SECRET_A]["symbols"] == ["A", "B", "C"] and by_name[SECRET_A]["n_labels"] == 3
    assert summary["rows"]["fast_raw"]["accuracy"] == 1.0
    leaf = summary["fast_block"]["calibration"]["label"]["choice"]
    assert set(leaf) == {"temperature", "n", "fitted_on", "ground_truth"}       # no bias on choice
    printed = capsys.readouterr().out
    for secret in (SECRET_A, SECRET_B, REASON, "Pacific Gas", "Edison South", "Somebody Else", "another issuer"):
        assert secret not in printed
    assert json.dumps(report["records"]).count("Edison") == 0                    # no label text kept


# ---------------------------------------------------------------------------
# The fits
# ---------------------------------------------------------------------------


def test_the_platt_fit_recovers_a_known_t_and_bias():
    true_t, true_b = 2.0, -0.7
    rng = random.Random(603)
    points = []
    for _ in range(2500):
        p = rng.uniform(0.02, 0.98)
        q = platt(p, true_t, true_b)
        points.append((p, rng.random() < q))
    fit = cc._fit_platt(points)
    assert fit["temperature"] == pytest.approx(true_t, rel=0.12)
    assert fit["bias"] == pytest.approx(true_b, abs=0.12)
    assert fit["log_loss"] < fit["log_loss_raw"] and fit["n"] == 2500
    # The Newton steps leave the grid cell (a grid value of 0.25-step bias cannot be -0.7 exactly).
    assert (fit["temperature"], fit["bias"]) != (fit["grid"]["temperature"], fit["grid"]["bias"])
    assert cc._fit_platt([]) is None


def test_the_platt_fit_on_exact_frequencies():
    """Each P(yes) appears 1000 times with exactly round(1000 × q) yes truths: the MLE is the
    generating (T, bias) to within the rounding."""
    true_t, true_b = 0.6, 0.4
    points = []
    for p in (0.05, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 0.97):
        yes = round(1000 * platt(p, true_t, true_b))
        points += [(p, True)] * yes + [(p, False)] * (1000 - yes)
    fit = cc._fit_platt(points)
    assert fit["temperature"] == pytest.approx(true_t, abs=0.01)
    assert fit["bias"] == pytest.approx(true_b, abs=0.01)


def test_the_platt_fit_stays_inside_the_grid_on_separable_data():
    """A threshold separates every yes from every no: the unbounded optimum is a step (T → 0,
    the bias without bound). The fit stops at the grid's ends instead of printing T 0.04,
    bias -21."""
    points = [(0.8, True), (0.9, True), (0.3, False), (0.6, True)]
    fit = cc._fit_platt(points)
    assert cc.TEMPERATURE_GRID[0] <= fit["temperature"] <= cc.TEMPERATURE_GRID[-1]
    assert cc.BIAS_GRID[0] <= fit["bias"] <= cc.BIAS_GRID[-1]
    assert fit["log_loss"] < fit["log_loss_raw"]


def _label_record(given, reversed_=None, truth=0, *, answer="yesno", scheme="letters", judged=True,
                  reasoned=None, n=2):
    symbols = [chr(65 + i) for i in range(n)]

    def entry(probs):
        if probs is None:
            return {"readout": "not_posted", "probs": None, "logprobs": None, "coverage": None,
                    "unseen_bound": None, "seconds": 0.0}
        return {"readout": "ok", "probs": dict(zip(symbols, probs)),
                "logprobs": {s: math.log(p) for s, p in zip(symbols, probs) if p > 0},
                "coverage": 1.0, "unseen_bound": 0.0, "seconds": 1.0}

    return {"answer": answer, "judged": judged, "pass": [0] if judged else None, "n_labels": n,
            "scheme": scheme, "symbols": symbols, "truth": truth, "truth_status": "ok",
            "readouts": {"given": entry(given), "reversed": entry(reversed_)},
            "reasoned": reasoned, "reasoned_seconds": 2.0 if reasoned else 0.0}


def test_the_choice_temperature_fit_flattens_an_overconfident_readout():
    rows = ([_label_record([0.9, 0.05, 0.05], truth=0, answer="choice", judged=False, n=3)] * 5
            + [_label_record([0.9, 0.05, 0.05], truth=1, answer="choice", judged=False, n=3)] * 5)
    fit = cc._fit_label_temperature(rows)
    assert fit["temperature"] > 1.0 and fit["log_loss"] < fit["log_loss_raw"]
    assert (
        fit["temperature"] in cc.TEMPERATURE_GRID
        == confidence_settings.CALIBRATION_TEMPERATURE_GRID
    )


def test_order_stability_on_a_scripted_lean():
    """A model with no opinion and a lean of 0.2 toward the first-listed label: P(yes) 0.7
    given, 0.3 reversed — every unit flips, |dP(yes)| 0.4, the lean +0.2; the debiased mean
    is 0.5 (a FAIL by the tie rule: P(pass) must be OVER 0.5)."""
    records = [_label_record([0.7, 0.3], [0.7, 0.3], truth=t) for t in (0, 1, 1, 0)]
    out = cc.order_stability(records)
    assert (out["units"], out["labelled"]) == (4, 4)
    assert out["flip_rate"] == 1.0 and out["mean_abs_delta_p"] == 0.4
    assert out["first_position_lean"] == 0.2
    acc = out["accuracy"]
    assert acc["given_raw"]["accuracy"] == 0.5 and acc["reversed_raw"]["accuracy"] == 0.5
    # The debiased answer is "no" (0.5, a tie) for all four: right on the two no's.
    assert acc["debiased_raw"]["accuracy"] == 0.5 and acc["debiased_raw"]["mean_signal"] == 0.5
    # Calibrated = raw without a calibration.
    assert acc["given_calibrated"] == acc["given_raw"]
    # A unit read in one order only is not paired.
    alone = cc.order_stability(records + [_label_record([0.9, 0.1], None)])
    assert alone["units"] == 4


def test_order_stability_debiased_is_the_raw_mean_whatever_the_calibration():
    """The debiased row is production's debiased answer — the mean of the two RAW readouts — with
    or without a calibration; the calibration moves the given_calibrated row only."""
    cal = types.SimpleNamespace(temperature=2.0, bias=0.0)
    records = [_label_record([0.8, 0.2], [0.4, 0.6], truth=0)]       # P(yes) 0.8 given, 0.6 reversed
    out = cc.order_stability(records, cal)
    raw = cc.order_stability(records)
    acc = out["accuracy"]
    assert list(acc) == ["given_raw", "given_calibrated", "reversed_raw", "debiased_raw"]
    # The raw mean, P(yes) 0.7 — the same with the calibration as without.
    assert acc["debiased_raw"]["mean_signal"] == 0.7 and acc["debiased_raw"] == raw["accuracy"]["debiased_raw"]
    # Not the mean of the calibrated readouts (0.6667 and 0.5505 → 0.61).
    calibrated_mean = (platt(0.8, 2.0) + platt(0.6, 2.0)) / 2
    assert round(calibrated_mean, 2) == 0.61
    # The calibration is the given row's: Platt on the given readout alone.
    assert acc["given_calibrated"]["mean_signal"] == pytest.approx(round(platt(0.8, 2.0), 2), abs=0.01)
    assert acc["given_raw"]["mean_signal"] == 0.8 and acc["reversed_raw"]["mean_signal"] == 0.6


def test_the_label_curve_is_productions_adaptive():
    confident = _label_record([0.95, 0.05], [0.05, 0.95], truth=0, reasoned={"index": 1, "confidence": 90})
    unsure = _label_record([0.6, 0.4], [0.4, 0.6], truth=1, reasoned={"index": 1, "confidence": 90})
    error = _label_record([0.6, 0.4], truth=1, reasoned={"index": 1, "confidence": 90})
    error["readouts"]["given"]["readout"] = "error"
    curve = {c["threshold"]: c for c in (cc._label_curve_point([confident, unsure, error], None, t)
                                         for t in (50, 95))}
    # At 50 both readouts stand (the unsure one wrongly), the errored unit counts wrong.
    assert curve[50]["accuracy"] == round(1 / 3, 4) and curve[50]["escalation_rate"] == 0.0
    # At 95 the unsure one escalates to the right reasoned answer.
    assert curve[95]["accuracy"] == round(2 / 3, 4) and curve[95]["escalation_rate"] == round(1 / 3, 4)


# ---------------------------------------------------------------------------
# The holdout flags and the refusals
# ---------------------------------------------------------------------------


def test_a_fixed_platt_calibration_and_threshold_holdout(e2e, monkeypatch, tmp_path, capsys):
    docs, criteria, labels = _yesno_setup(tmp_path)
    monkeypatch.setattr(transport, "_send", Typed(tops={SECRET_A: {"yes": 0.8, "no": 0.2},
                                                        SECRET_B: {"yes": 0.3, "no": 0.7},
                                                        SECRET_Q: {"yes": 0.5, "no": 0.5}},
                                                  answers={SECRET_A: ("yes", 90, REASON)}))
    _restore(monkeypatch)
    summary = asyncio.run(cc.run(_args(tmp_path, docs, criteria, labels, answer="yesno",
                                       temperature=1.5, bias=-0.25, escalate_below=70)))
    assert summary["temperature_source"] == "given" and summary["temperature_fit"] is None
    assert summary["calibration"] == {"temperature": 1.5, "bias": -0.25}
    assert summary["rows"]["fast_calibrated"]["temperature"] == 1.5
    assert summary["fast_block"]["calibration"]["label"]["yesno"] == {"temperature": 1.5, "bias": -0.25}
    check = summary["checked_escalate_below"]
    assert check["threshold"] == 70 and check["source"] == "given" and check["verdict"] in ("PASS", "FAIL")
    printed = capsys.readouterr().out
    assert "Holdout check" in printed and "do NOT paste" in printed
    lines = [line for line in printed.rstrip().splitlines() if line.strip()]
    assert lines[-1].startswith("wrote ")                    # only `wrote <out>` after the answer
    assert lines[-2].startswith("at escalate_below 70 (given, from tune)")


def test_no_fit_reads_the_entrys_label_leaf(monkeypatch, tmp_path):
    fast = {**QUICK, "calibration": {"label": {"yesno": {"temperature": 1.25, "bias": 0.5}}},
            "escalate_below": {"label": {"yesno": 65}}}
    reg = models_registry.parse_registry(
        {**E2E, "models": {**E2E["models"], "quick": _model_entry("quick", fast=fast)}},
        env={models_settings.ESCALATION_MODEL_ENV: "reasoner"})
    previous = models_registry.use_registry(reg)
    try:
        docs, criteria, labels = _yesno_setup(tmp_path)
        monkeypatch.setattr(transport, "_send", Typed(tops={SECRET_A: {"yes": 0.8, "no": 0.2},
                                                            SECRET_B: {"yes": 0.3, "no": 0.7},
                                                            SECRET_Q: {"yes": 0.5, "no": 0.5}}))
        _restore(monkeypatch)
        monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
        summary = asyncio.run(cc.run(_args(tmp_path, docs, criteria, labels, answer="yesno", no_fit=True)))
    finally:
        models_registry.use_registry(previous)
    assert summary["temperature_source"] == "configured"
    assert summary["calibration"] == {"temperature": 1.25, "bias": 0.5}
    assert summary["checked_escalate_below"]["threshold"] == 65
    assert summary["checked_escalate_below"]["source"] == "configured"


@pytest.mark.parametrize("extra, problem", [
    ({"answer": "yesno", "bias": 0.3}, "--bias needs --temperature"),
    ({"answer": "choice", "temperature": 1.2, "bias": 0.3}, "--answer yesno only"),
    ({"answer": "choice", "hints": "presence"}, "--hints picks the yes / no pairs"),
    ({"answer": "rating", "bias": 0.1, "temperature": 1.0}, "--answer yesno only"),
    ({"answer": "yesno", "temperature": 1.2, "bias": float("nan")}, "--bias must be a finite number"),
])
def test_the_new_flags_refusals(tmp_path, extra, problem):
    args = _args(tmp_path, tmp_path, tmp_path / "c.json", tmp_path / "l.json", **extra)
    with pytest.raises(SystemExit, match=problem.replace("(", r"\(").replace(")", r"\)")):
        asyncio.run(cc.run(args))


def test_label_flags_are_fast_mode_only(tmp_path):
    args = _args(tmp_path, tmp_path, tmp_path / "c.json", tmp_path / "l.json", answer="yesno")
    args.mode = "reasoned"
    with pytest.raises(SystemExit, match="--answer: --mode fast only"):
        asyncio.run(cc.run(args))


def test_the_cli_refuses_bias_without_temperature(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["confidence_calibration.py", "--docs", "d", "--criteria", "c.json",
                                     "--labels", "l.json", "--mode", "fast", "--answer", "yesno",
                                     "--bias", "0.2"])
    with pytest.raises(SystemExit):
        cc.main()
    assert "--bias needs --temperature" in capsys.readouterr().err


def test_a_rating_run_is_unchanged_by_the_new_flags_defaults():
    """The rating path reads none of the new attributes: a caller's Namespace without them
    still runs (``_answer`` defaults to rating)."""
    args = argparse.Namespace(mode="fast")
    assert cc._answer(args) == "rating" and cc._label_args_problem(args) is None
    assert cc._fast_only_flags(args) == []
