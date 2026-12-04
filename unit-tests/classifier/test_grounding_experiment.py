"""``bin/grounding_experiment.py``'s ``absent`` truth (ZT-527).

A truth file may list, per image, ``"absent": ["<criterion>", ...]`` beside
``criteria`` and ``decoys``: criteria that are NOT on the page. Pinned here,
on synthetic data (no model — the loop's model call is scripted, and no
real bill is read):

  * the loader — ``absent`` accepted, ``criteria`` optional with it,
    repeats collapsed, and refused: a name both absent and boxed (or a
    decoy), a list that is not names, an unknown key;
  * the scoring — an absent run is ``expected: "absent"``, CORRECT when no
    box was accepted and WRONG when one was, ``landed_on`` naming the decoy
    a wrong box landed on, ``hit`` null so it never reaches a hit rate; a
    present run is unchanged but for ``expected: "present"``;
  * the summary — absent pairs reported on their own (``correct_rate``,
    ``wrong_accept_rate``, ``bbox_null_rate``, ``landed_on_rates``), never
    in ``hit_rate`` / ``false_accept_rate``;
  * ``--write-failures`` takes an absent pair right in under 50% of its
    ``off`` runs; ``--references-from-truth`` never draws a PASS example
    from a page where the criterion is absent; ``--fail-from-decoys`` maps
    an absent-only criterion;
  * a whole ``run()`` on two synthetic pages: the absent criterion is asked
    like any other, and its record and summary say so.

And ZT-603 phase 4's ``--box-mode`` / ``--gate`` / ``--context`` (scripted
records only, no model, no real page):

  * ``LOOP_STEPS`` (the summary's fixed zip) vs ``LOOP_KINDS`` (the six loop
    call kinds, from ``llm.client.CALL_KINDS``); ``_LABEL`` on every
    reasoned and fast label of ``llm.boxes._LABELS``; ``_answer`` on the fast
    kinds (the marks' written text, the verify's token — never "not
    parsed" for not being JSON); ``call_log`` rows' ``finish``;
  * ``--box-mode fast``: shown the examples as reasoned is (ZT-603 phase 7b,
    D) — every ``--configs`` by default, a guided fast ask carrying the
    example beside the candidate; a model without a fast block refused in
    the tool's own sentence, and a scripted fast run whose records and
    ``summary.config`` say ``box_mode: "fast"``;
  * ``--gate``: pairing per tool (an end-to-end cell is (criterion,
    ``refine``) whatever the ``--label``; a loop-only one (criterion,
    ``refine_mode``)); a pair on one side only dropped and counted; every
    refusal; an errored run out of the accuracy rates and in the error rate;
    constructed cells that PASS / FAIL / come out INCONCLUSIVE / are NOT
    MEASURED, a loss of exactly δ (PASS, never failed by float noise), the
    same bounds from the same seed, the exit codes; the partial-yes numbers
    (a partial readout that always failed is "not read", never "off"); the
    marks fallbacks counted by template (each sentence from its real
    producer); ``fast_verify``'s finish length printed n/a; ``--context``
    files without ``box_mode`` accepted there and only printed, a loop-only
    one's configurations kept apart; ``attempt_log`` keeping
    ``marks_token_p`` for ``marks_tokens``; and the output holds no page
    name, token, filled sentence or model text.

Run with::

    UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \\
        python -m pytest unit-tests/classifier/test_grounding_experiment.py -q -p no:cacheprovider
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import pathlib

import pytest

from common.vision import PageGeometry

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "ai" / "classifier" / "bin" / \
    "grounding_experiment.py"
_spec = importlib.util.spec_from_file_location("grounding_experiment", _SCRIPT)
ge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ge)

GEOMETRY = PageGeometry(page=0, width=400, height=300, working_scale=1.0)
CHART = "the monthly usage chart"
AMOUNT = "the amount due"
LOOKALIKE = "usage look-alike"


def _write(tmp_path, data) -> pathlib.Path:
    path = tmp_path / "truth.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# The loader
# ---------------------------------------------------------------------------


def test_absent_is_loaded_beside_criteria_and_decoys(tmp_path):
    truth = ge._load_truth(_write(tmp_path, {
        "a.png": {"criteria": {AMOUNT: [10, 10, 50, 20]},
                  "decoys": {LOOKALIKE: [[100, 100, 200, 200]]},
                  "absent": [CHART, CHART]},
        "b.png": {"absent": [CHART]},                       # criteria optional with absent
        "c.png": {"criteria": {CHART: [0, 0, 10, 10]}},      # absent optional
    }))
    assert truth["a.png"]["absent"] == [CHART]               # repeats collapsed
    assert truth["a.png"]["criteria"] == {AMOUNT: [[10.0, 10.0, 50.0, 20.0]]}
    assert truth["b.png"] == {"criteria": {}, "decoys": {}, "absent": [CHART]}
    assert truth["c.png"]["absent"] == [] and truth["c.png"]["decoys"] == {}


@pytest.mark.parametrize("entry, fragment", [
    ({"criteria": {CHART: [0, 0, 10, 10]}, "absent": [CHART]},
     f"['{CHART}'] is both absent and a criterion with boxes"),
    ({"criteria": {}, "decoys": {CHART: [0, 0, 10, 10]}, "absent": [CHART]},
     f"['{CHART}'] is both absent and a decoy"),
    ({"criteria": {}, "absent": CHART}, "absent must be a list of criterion names"),
    ({"criteria": {}, "absent": [""]}, "absent must be a list of criterion names"),
    ({"criteria": {}, "absent": [3]}, "absent must be a list of criterion names"),
    ({"criteria": {}, "missing": [CHART]}, "must be {\"criteria\""),
    ({"decoys": {}}, "criteria optional with absent"),          # neither criteria nor absent
])
def test_bad_absent_entries_are_refused(tmp_path, entry, fragment):
    with pytest.raises(SystemExit) as exc:
        ge._load_truth(_write(tmp_path, {"a.png": entry}))
    assert fragment in str(exc.value)


# ---------------------------------------------------------------------------
# Scoring one run
# ---------------------------------------------------------------------------


TRUTH = {
    "criteria": {AMOUNT: [[10.0, 10.0, 60.0, 30.0]]},
    "decoys": {LOOKALIKE: [[100.0, 100.0, 300.0, 250.0]]},
    "absent": [CHART],
}


def test_an_absent_run_is_right_when_nothing_was_accepted():
    assert ge._against_truth(None, CHART, TRUTH, GEOMETRY) == {
        "expected": "absent", "correct": True, "hit": None, "truth_copy": None,
        "iou": None, "center_error_grid": None, "landed_on": None,
    }


def test_an_absent_run_is_wrong_when_a_box_was_accepted_and_says_where():
    on_lookalike = ge._against_truth([150.0, 150.0, 250.0, 200.0], CHART, TRUTH, GEOMETRY)
    assert on_lookalike == {
        "expected": "absent", "correct": False, "hit": None, "truth_copy": None,
        "iou": None, "center_error_grid": None, "landed_on": LOOKALIKE,
    }
    on_amount = ge._against_truth([20.0, 15.0, 50.0, 25.0], CHART, TRUTH, GEOMETRY)
    assert (on_amount["correct"], on_amount["landed_on"]) == (False, AMOUNT)
    nowhere = ge._against_truth([350.0, 260.0, 390.0, 290.0], CHART, TRUTH, GEOMETRY)
    assert (nowhere["correct"], nowhere["landed_on"]) == (False, None)


def test_a_present_run_is_scored_as_before():
    hit = ge._against_truth([12.0, 12.0, 58.0, 28.0], AMOUNT, TRUTH, GEOMETRY)
    assert (hit["expected"], hit["correct"], hit["hit"], hit["landed_on"]) == (
        "present", None, True, None)
    assert hit["truth_copy"] == 0 and hit["iou"] > 0.5
    miss = ge._against_truth([150.0, 150.0, 250.0, 200.0], AMOUNT, TRUTH, GEOMETRY)
    assert (miss["hit"], miss["landed_on"]) == (False, LOOKALIKE)
    assert ge._against_truth(None, AMOUNT, TRUTH, GEOMETRY)["hit"] is False
    untruthed = ge._against_truth(None, "a logo", TRUTH, GEOMETRY)
    assert untruthed["expected"] is None and untruthed["hit"] is None


# ---------------------------------------------------------------------------
# The summary and --write-failures
# ---------------------------------------------------------------------------


def _record(image, criterion, *, accepted, bbox_null=False, config="off", **truth):
    return {
        "image": image, "criterion": criterion, "config": config, "repeat": 1,
        "attempt_1_valid": accepted, "verify_scores": [9] if accepted else [],
        "accepted": accepted, "accepted_attempt": 1 if accepted else None,
        "bbox_null": bbox_null, "calls": 2, "detector_iou": None, "attempt_log": [],
        "call_log": [],
        **{"expected": None, "correct": None, "hit": None, "truth_copy": None, "iou": None,
           "center_error_grid": None, "landed_on": None, **truth},
    }


def _absent(image, *, accepted, **kw):
    return _record(image, CHART, accepted=accepted, expected="absent", correct=not accepted,
                   landed_on=LOOKALIKE if accepted else None, **kw)


def _present(image, *, hit, **kw):
    return _record(image, AMOUNT, accepted=True, expected="present", hit=hit, iou=0.5,
                   center_error_grid=5.0, **kw)


def test_the_summary_reports_absent_pairs_apart_from_the_hit_rate():
    records = [
        _present("a.png", hit=True), _present("a.png", hit=False),
        _absent("b.png", accepted=False, bbox_null=True),
        _absent("b.png", accepted=False),
        _absent("b.png", accepted=False, bbox_null=True),
        _absent("b.png", accepted=True),
    ]
    summary = ge._summarise(records, 1.0, "m", ["off"], True, "crop")
    overall = summary["configs"]["off"]["overall"]
    # The hit rate and false accepts are the PRESENT pair's alone.
    assert overall["hit_rate"] == 0.5 and overall["false_accept_rate"] == 0.5
    assert overall["absent"] == {
        "n": 4, "correct_rate": 0.75, "wrong_accept_rate": 0.25, "bbox_null_rate": 0.5,
        "landed_on_rates": {LOOKALIKE: 0.25},
    }
    per = summary["configs"]["off"]["per_criterion"]
    assert "hit_rate" not in per[CHART] and per[CHART]["absent"]["n"] == 4
    assert "absent" not in per[AMOUNT] and per[AMOUNT]["hit_rate"] == 0.5
    ge._print_summary(summary)                               # prints, never raises


def test_a_summary_without_absent_pairs_has_no_absent_block():
    summary = ge._summarise([_present("a.png", hit=True)], 1.0, "m", ["off"], True, "crop")
    assert "absent" not in summary["configs"]["off"]["overall"]


def test_write_failures_takes_an_absent_pair_right_in_under_half_its_runs():
    records = [
        # b.png: absent, right once in three → a failure.
        _absent("b.png", accepted=True), _absent("b.png", accepted=True),
        _absent("b.png", accepted=False),
        # c.png: absent, right twice in three → not.
        _absent("c.png", accepted=False), _absent("c.png", accepted=False),
        _absent("c.png", accepted=True),
        # a.png: present, hit once in two → not (50% is not under 50%).
        _present("a.png", hit=True), _present("a.png", hit=False),
        # d.png: present, never hit → a failure.
        _present("d.png", hit=False),
        # Guided runs never count.
        _absent("c.png", accepted=True, config="all"), _absent("c.png", accepted=True,
                                                                config="all"),
    ]
    failing, measured = ge._failures(records)
    assert failing == {"b.png": [CHART], "d.png": [AMOUNT]}
    assert measured == 4


# ---------------------------------------------------------------------------
# Examples are never drawn from an absent page
# ---------------------------------------------------------------------------


def test_references_from_truth_never_picks_a_page_where_it_is_absent():
    truth = {
        "cand.png": {"criteria": {}, "decoys": {}, "absent": [CHART]},
        "absent.png": {"criteria": {AMOUNT: [[0.0, 0.0, 9.0, 9.0]]}, "decoys": {},
                       "absent": [CHART]},
        "real.png": {"criteria": {CHART: [[0.0, 0.0, 9.0, 9.0]]}, "decoys": {}, "absent": []},
    }
    available = set(truth)
    picks = {ge._truth_reference("cand.png", CHART, repeat, truth, {}, available)
             for repeat in range(1, 6)}
    assert picks == {"real.png"}
    # With no page that really has it, the pair runs unguided.
    del truth["real.png"]
    assert ge._truth_reference("cand.png", CHART, 1, truth, {}, set(truth)) is None


def test_fail_from_decoys_maps_an_absent_criterion():
    truth = {
        "a.png": {"criteria": {}, "decoys": {LOOKALIKE: [[0.0, 0.0, 9.0, 9.0]]},
                  "absent": [CHART]},
    }
    assert ge._fail_map([f"{LOOKALIKE}=usage chart"], truth) == {CHART: LOOKALIKE}


# ---------------------------------------------------------------------------
# A whole run on synthetic pages
# ---------------------------------------------------------------------------


def _png(path: pathlib.Path) -> None:
    import cv2
    import numpy as np

    cv2.imwrite(str(path), np.full((300, 400, 3), 200, dtype=np.uint8))


def _args(tmp_path, truth_path, **overrides) -> argparse.Namespace:
    values = dict(
        images=str(tmp_path / "images"), truth=str(truth_path), criteria=None, subset=None,
        model=None, configs="off", reference_image=None, references=None,
        references_from_truth=False, groups=None, write_failures=None, fail_from_decoys=None,
        verify_images="crop", refine_mode="grid", reference_text=False, verify_partial=False,
        verify_min_span=0.0, repeats=2, attempts=1, out=str(tmp_path / "out.json"),
        box_mode="reasoned",
    )
    values.update(overrides)
    return argparse.Namespace(**values)


class _Model:
    """``call_model_json`` by call label: every ask answers ``bbox`` (the
    look-alike's box, or null), the refine nothing usable, the verify 9."""

    def __init__(self, bbox):
        self.bbox = bbox
        self.labels: list[str] = []

    async def __call__(self, prompt, *, label="", model=None):
        self.labels.append(label)
        if label.startswith("bbox/"):
            return {"bbox": self.bbox, "reason": "scripted"}
        if label.startswith("verify/"):
            return {"score": 9, "reason": "scripted"}
        return None


@pytest.mark.parametrize("bbox, correct", [(None, True), ([375, 333, 750, 833], False)],
                         ids=["not-found", "boxed-the-look-alike"])
def test_a_run_asks_the_absent_criterion_and_scores_it_apart(
    tmp_path, monkeypatch, bbox, correct
):
    from llm import client as llm_client
    from llm import usage as llm_usage

    (tmp_path / "images").mkdir()
    _png(tmp_path / "images" / "a.png")
    truth_path = _write(tmp_path, {
        # The look-alike fills the middle; the grid box [375, 333, 750, 833]
        # is x 150-300, y 100-250 px on this 400×300 page — inside it.
        "a.png": {"criteria": {AMOUNT: [10, 10, 60, 30]},
                  "decoys": {LOOKALIKE: [100, 90, 320, 260]},
                  "absent": [CHART]},
    })
    model = _Model(bbox)
    monkeypatch.setattr(llm_client, "call_model_json", model)
    # run() swaps the usage writer for its own log; put it back afterwards.
    monkeypatch.setattr(llm_usage, "record_call", llm_usage.record_call)
    failures = tmp_path / "failures.json"
    summary = __import__("asyncio").run(
        ge.run(_args(tmp_path, truth_path, write_failures=str(failures))))

    # The absent criterion was asked like the boxed one, twice each.
    asked = [label for label in model.labels if label.startswith("bbox/")]
    assert sorted(asked) == sorted([f"bbox/{AMOUNT}#1", f"bbox/{CHART}#1"] * 2)
    records = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["records"]
    chart = [r for r in records if r["criterion"] == CHART]
    assert [(r["expected"], r["correct"], r["hit"]) for r in chart] == [
        ("absent", correct, None)] * 2
    assert {r["landed_on"] for r in chart} == ({None} if correct else {LOOKALIKE})
    amount = [r for r in records if r["criterion"] == AMOUNT]
    assert {r["expected"] for r in amount} == {"present"}

    overall = summary["configs"]["off"]["overall"]
    assert overall["absent"]["n"] == 2
    assert overall["absent"]["correct_rate"] == (1.0 if correct else 0.0)
    assert overall["hit_rate"] == 0.0                        # the amount: never hit
    # Failures: the amount always; the chart only when it was boxed.
    expected = [AMOUNT] if correct else [AMOUNT, CHART]
    assert json.loads(failures.read_text(encoding="utf-8")) == {"a.png": expected}
    # The records say which box mode ran (--box-mode, reasoned here).
    assert {r["box_mode"] for r in records} == {"reasoned"}
    assert summary["config"]["box_mode"] == "reasoned"


# ---------------------------------------------------------------------------
# ZT-603 phase 4: the call kinds, labels and answers of both box modes
# ---------------------------------------------------------------------------


def test_the_loop_steps_and_the_loop_kinds_are_kept_apart():
    from llm import client as llm_client

    # The summary zips a configuration's three flags with LOOP_STEPS — fixed.
    assert ge.LOOP_STEPS == ("ask", "refine", "verify")
    assert tuple(ge.CONFIGS["all"]) == (True, True, True) and len(ge.LOOP_STEPS) == 3
    # The per-kind call table counts every loop kind, reasoned and fast, in
    # llm.client's order — and no scoring kind.
    assert ge.LOOP_KINDS == ("ask", "refine", "verify", "fast_ask", "fast_refine", "fast_verify")
    assert set(ge.LOOP_KINDS) <= set(llm_client.CALL_KINDS)
    assert "fast" not in ge.LOOP_KINDS and "score" not in ge.LOOP_KINDS


def test_the_label_pattern_reads_every_loop_label():
    from llm import boxes as llm_boxes

    labels = [llm_boxes._label(mode, step, "the amount: fast/x#9", 3)
              for mode, steps in llm_boxes._LABELS.items() for step in steps]
    assert len(labels) == 9
    for label in labels:
        match = ge._LABEL.match(label)
        assert match and match.group(1) == "3", label
    for other in ("fast/x#1", "score/x", "escalate/x", "resolve/x#2", "answer/x"):
        assert ge._LABEL.match(other) is None


def _fields(kind, label, *, content=None, error=None, finish="stop"):
    data = None if error is not None else {
        "choices": [{"message": {"content": content}, "finish_reason": finish}]}
    return {"kind": kind, "label": label, "attempt": 1, "data": data, "error": error}


def test_the_answers_of_the_fast_kinds():
    ask = ge._answer(_fields("fast_ask", "bbox_fast/x#2",
                             content=json.dumps({"bbox": [1, 2, 3, 4], "reason": "r"})))
    assert ask == {"kind": "fast_ask", "attempt": 2, "request": 1, "bbox": [1, 2, 3, 4],
                   "reason": "r", "ok": True}
    grid = ge._answer(_fields("fast_refine", "refine_fast/x#1",
                              content=json.dumps({"bbox": None, "reason": "r"})))
    assert grid["bbox"] is None and grid["ok"] is True
    # The fast marks answer: its written content, cut to 80 — never JSON.
    marks = ge._answer(_fields("fast_refine", "refine_marks_fast/x#1", content="12, 13" + "9" * 90))
    assert marks == {"kind": "fast_refine", "attempt": 1, "request": 1,
                     "text": ("12, 13" + "9" * 90)[:80], "reason": None, "ok": True}
    # The fast verify (and partial) readout: the token written, cut to 8.
    token = ge._answer(_fields("fast_verify", "verify_fast/x#3", content="9", finish="length"))
    assert token == {"kind": "fast_verify", "attempt": 3, "request": 1, "token": "9",
                     "reason": None, "ok": True}
    partial = ge._answer(_fields("fast_verify", "verify_partial_fast/x#1",
                                 content="Absolutely"))
    assert partial["token"] == "Absolute" and partial["ok"] is True
    # A failed request, or no content: ok false with the raw error / body.
    failed = ge._answer(_fields("fast_verify", "verify_fast/x#1", error=RuntimeError("boom")))
    assert (failed["ok"], failed["raw"]) == (False, "boom")
    empty = ge._answer(_fields("fast_refine", "refine_marks_fast/x#1", content=None))
    assert empty["ok"] is False and "text" not in empty
    # The reasoned kinds are read as before.
    verify = ge._answer(_fields("verify", "verify/x#1",
                                content=json.dumps({"score": 8, "reason": "r"})))
    assert (verify["score"], verify["ok"]) == (8, True)


def test_a_call_log_row_keeps_its_finish_reason():
    log = ge._CallLog()
    asyncio_run = __import__("asyncio").run
    asyncio_run(log.record(**_fields("fast_verify", "verify_fast/x#1", content="9",
                                     finish="length"), seconds=0.2, counts={}))
    asyncio_run(log.record(**_fields("fast_ask", "bbox_fast/x#1", error=RuntimeError("x")),
                           seconds=0.1, counts={}))
    assert [(r["kind"], r["ok"], r["finish"]) for r in log.rows] == [
        ("fast_verify", True, "length"), ("fast_ask", False, None)]


# ---------------------------------------------------------------------------
# --box-mode fast: guided like reasoned, and a scripted fast run
# ---------------------------------------------------------------------------


def test_box_mode_fast_is_shown_the_examples_by_every_configuration(tmp_path, monkeypatch):
    """ZT-603 phase 7b, D: --box-mode fast takes the examples flags and every --configs (all
    five by default, as reasoned), and a guided fast ask carries the example beside the
    candidate — reasoning still off."""
    from llm import boxes as llm_boxes
    from llm import client as llm_client
    from llm import usage as llm_usage

    (tmp_path / "images").mkdir()
    for name in ("a.png", "b.png"):
        _png(tmp_path / "images" / name)
    truth_path = _write(tmp_path, {name: {"criteria": {AMOUNT: [100, 90, 320, 260]}}
                                   for name in ("a.png", "b.png")})
    prompts: list[dict] = []

    async def send(prompt):
        prompts.append(prompt)
        if prompt.get("logprobs"):                               # the fast verify readout
            return _readout_body({"9": 0.95, "8": 0.05})
        body = {"bbox": [375, 333, 750, 833], "confidence": 90, "reason": "scripted"}
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}

    monkeypatch.setattr(llm_client, "_send", send)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_usage, "record_call", llm_usage.record_call)
    summary = __import__("asyncio").run(ge.run(_args(
        tmp_path, truth_path, model="qwen3.8-solo", box_mode="fast", configs=None, repeats=1,
        references_from_truth=True)))
    assert summary["config"]["box_mode"] == "fast" and list(summary["configs"]) == list(ge.CONFIGS)

    def images(prompt):
        return sum(1 for part in prompt["messages"][1]["content"] if part["type"] == "image_url")

    asks = [p for p in prompts if not p.get("logprobs")]
    verifies = [p for p in prompts if p.get("logprobs")]
    # Guided asks (configs ask / all) carry the other page's composite beside the candidate.
    assert {images(p) for p in asks} == {1, 2} and {images(p) for p in verifies} == {1, 2}
    guided = next(p for p in asks if images(p) == 2)
    from llm.models import get_registry
    solo = get_registry().get("qwen3.8-solo")
    assert guided["chat_template_kwargs"] == dict(solo.fast.chat_template_kwargs)


def test_stored_references_are_chosen_as_a_job_chooses_them(capsys):
    """``--references`` picks examples for the measured rating as a job does: an example that
    does not FIT a rating (a stored yes / no, even one with regions) is skipped and named, and a
    rating example is re-judged under the rating's default bands (a 8 recorded MARGINAL under its
    own pass.min 9 is shown PASS)."""
    from references.model import RECORD_FILE
    from references.store import reference_files

    regions = [{"kind": "rect", "points": [[10, 10], [60, 40]], "page": 0, "label": AMOUNT,
                "score": None, "source": "llm", "attrs": {}}]

    def entry(options, answer, verdict, score):
        return {"usable": True, "guides": True, "input": {"name": AMOUNT, "type": "llm",
                                                          "options": options},
                "expected": {"answer": answer, "verdict": verdict, "score": score,
                             "reason": None, "reason_source": None, "source": "pipeline"},
                "region_source": "pipeline", "regions": regions, "composite": "c.jpg"}

    rating, yesno = "r0000000fe001", "r0000000fe002"
    reference_files.write_json(rating, RECORD_FILE, {"page": {}, "criteria": {AMOUNT: entry(
        {"answer": {"type": "rating", "pass": {"min": 9, "marginal_min": 4}}},
        {"type": "rating", "score": 8}, "MARGINAL", 8)}})
    reference_files.write_json(yesno, RECORD_FILE, {"page": {}, "criteria": {AMOUNT: entry(
        {"answer": {"type": "label", "kind": "yesno"}},
        {"type": "label", "kind": "yesno", "label": "yes"}, "PASS", 10)}})
    by_name, _ = ge._stored_examples([rating, yesno])
    (example,) = by_name[AMOUNT.casefold()]
    assert example["reference_id"] == rating
    assert (example["polarity"], example["expected"]["verdict"]) == ("pass", "PASS")
    out = capsys.readouterr().out
    assert f"{yesno} {AMOUNT!r} skipped" in out and "it records a label yesno" in out


def test_box_mode_fast_needs_a_model_with_a_fast_block():
    from llm.models import get_registry

    with pytest.raises(SystemExit) as exc:
        ge._model(None, "fast")                                  # the default: muse-glimmer
    capable = ", ".join(get_registry().box_fast_ids())
    assert str(exc.value) == (
        f"--model: {get_registry().default.id!r} has no fast block in models.yaml; "
        f"--box-mode fast needs one of {capable}")
    assert ge._model("qwen3.8-solo", "fast").id == "qwen3.8-solo"
    assert ge._model(None).id == get_registry().default.id       # reasoned: any vision model


def _readout_body(top: dict[str, float]) -> dict:
    token = max(top, key=top.get)
    entry = {"token": token, "logprob": math.log(top[token]),
             "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
    return {"choices": [{"message": {"content": token}, "finish_reason": "length",
                         "logprobs": {"content": [entry]}}]}


def test_a_fast_run_records_its_box_mode_kinds_and_answers(tmp_path, monkeypatch):
    from llm import boxes as llm_boxes
    from llm import client as llm_client
    from llm import usage as llm_usage

    (tmp_path / "images").mkdir()
    _png(tmp_path / "images" / "a.png")
    truth_path = _write(tmp_path, {"a.png": {"criteria": {AMOUNT: [100, 90, 320, 260]}}})

    async def send(prompt):
        if prompt.get("logprobs"):                               # the fast verify readout
            return _readout_body({"9": 0.95, "8": 0.05})
        body = {"bbox": [375, 333, 750, 833], "confidence": 90, "reason": "scripted"}
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}

    monkeypatch.setattr(llm_client, "_send", send)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_usage, "record_call", llm_usage.record_call)
    summary = __import__("asyncio").run(ge.run(_args(
        tmp_path, truth_path, model="qwen3.8-solo", box_mode="fast", configs="off", repeats=1)))

    assert summary["config"]["box_mode"] == "fast" and list(summary["configs"]) == ["off"]
    (record,) = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["records"]
    assert (record["box_mode"], record["accepted"], record["hit"]) == ("fast", True, True)
    assert [(r["kind"], r["finish"]) for r in record["call_log"]] == [
        ("fast_ask", "stop"), ("fast_verify", "length")]
    ask, verify = record["answers"]
    assert (ask["kind"], ask["bbox"], ask["ok"]) == ("fast_ask", [375, 333, 750, 833], True)
    assert (verify["kind"], verify["token"], verify["ok"]) == ("fast_verify", "9", True)
    assert record["attempt_log"][0]["mode"] == "fast"
    calls = summary["configs"]["off"]["calls_per_kind"]
    assert calls["fast_ask"]["calls"] == calls["fast_verify"]["calls"] == 1
    assert calls["fast_verify"]["finish_length"] == 1 and calls["ask"]["calls"] == 0
    ge._print_summary(summary)                                   # prints, never raises


# ---------------------------------------------------------------------------
# --gate: scripted --out files
# ---------------------------------------------------------------------------


def _run(image, criterion=AMOUNT, *, mode, tool="loop", refine="grid", expected="present",
         hit=False, correct=True, accepted=None, status="ok", calls=3, attempts=None, **extra):
    """One run's record as either tool writes it (the keys the gate reads)."""
    present = expected == "present"
    record = {
        "image": image, "criterion": criterion, "box_mode": mode, "expected": expected,
        "hit": hit if present else None, "correct": None if present else correct,
        "accepted": (hit if present else not correct) if accepted is None else accepted,
        "calls": calls, "bbox_null": False, "landed_on": None, "attempt_log": attempts or [],
    }
    if tool == "loop":
        record.update(config="off", refine_mode=refine, call_log=[], answers=[])
    else:
        record.update(status=status, refine=refine, model_calls={})
    record.update(extra)
    return record


def _out(path: pathlib.Path, records, *, tool="loop", label="run", model="qwen3.8-solo"):
    if tool == "loop":
        data = {"summary": {"configs": {"off": {}}, "config": {"model": model}},
                "records": records}
    else:
        data = {"config": {"label": label, "model": model}, "complete": True, "summary": None,
                "references": [], "records": records}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _sets(n_pairs, hit, *, mode, runs=3, tool="loop", sets=2, **kw):
    """``sets`` sets of ``n_pairs`` pairs between them, ``runs`` runs a pair;
    ``hit(pair, run)`` says whether a run hits."""
    out = [[] for _ in range(sets)]
    for pair in range(n_pairs):
        out[pair % sets].extend(_run(f"p{pair}.png", mode=mode, tool=tool, hit=hit(pair, run),
                                     **kw) for run in range(runs))
    return out


def _check(result, name, cell=0):
    return next(c for c in result["cells"][cell]["checks"] if c["check"] == name)


@pytest.mark.parametrize("n, reasoned, fast, verdict", [
    (40, lambda p, r: True, lambda p, r: True, "PASS"),                    # Δ 0, tight
    (100, lambda p, r: True, lambda p, r: p % 5 != 0, "FAIL"),             # Δ −0.2, tight
    (50, lambda p, r: p < 25, lambda p, r: 25 <= p < 49, "INCONCLUSIVE"),  # Δ −0.02, wide
    (9, lambda p, r: True, lambda p, r: True, ge.NOT_MEASURED),            # 9 pairs
], ids=["pass", "fail", "inconclusive", "not-measured"])
def test_the_bootstrap_verdicts(n, reasoned, fast, verdict):
    result = ge.box_mode_gate(_sets(n, reasoned, mode="reasoned"), _sets(n, fast, mode="fast"),
                              tool="loop", max_rate_loss=0.05)
    hit = _check(result, "hit")
    assert hit["verdict"] == verdict and hit["pairs"] == n
    expected_delta = {"PASS": 0.0, "FAIL": -0.2, "INCONCLUSIVE": -0.02, ge.NOT_MEASURED: 0.0}
    assert hit["delta"] == pytest.approx(expected_delta[verdict])
    if verdict == ge.NOT_MEASURED:
        assert hit["lower"] is None and result["verdict"] == "INCONCLUSIVE"
    else:
        assert hit["lower"] <= hit["delta"] <= hit["upper"]
        # The wrong-box check: every accepted box hit on both sides.
        assert _check(result, "wrong box")["verdict"] == "PASS"
        assert result["verdict"] == verdict
    # No absent page: right "not found" measured nothing; loop-only has no error check.
    assert _check(result, 'right "not found"')["verdict"] == ge.NOT_MEASURED
    assert [c["check"] for c in result["cells"][0]["checks"]] == [
        "hit", "wrong box", 'right "not found"']


@pytest.mark.parametrize("fast_hits, verdict", [(19, "PASS"), (18, "FAIL")],
                         ids=["a-loss-of-exactly-delta", "past-delta"])
def test_a_loss_of_exactly_delta_passes(fast_hits, verdict):
    # 20 pairs x 20 runs; reasoned hits every run, fast 19 of 20 in every pair: Δ is -0.05 in
    # every draw. In floats 0.95 - 1.0 is -0.050000000000000044, which read as "past δ" would
    # FAIL a loss the rule PASSes (the 5th percentile >= -δ). The wrong-box check sits at +δ.
    reasoned = _sets(20, lambda p, r: True, mode="reasoned", runs=20, accepted=True)
    fast = _sets(20, lambda p, r: r >= 20 - fast_hits, mode="fast", runs=20, accepted=True)
    result = ge.box_mode_gate(reasoned, fast, tool="loop", max_rate_loss=0.05, draws=500)
    hit, wrong = _check(result, "hit"), _check(result, "wrong box")
    loss = (20 - fast_hits) / 20
    assert hit["delta"] == hit["lower"] == hit["upper"] == -loss
    assert wrong["delta"] == wrong["lower"] == wrong["upper"] == loss
    assert hit["verdict"] == wrong["verdict"] == verdict == result["verdict"]


def test_the_same_seed_gives_the_same_bounds_and_another_seed_others():
    reasoned = _sets(50, lambda p, r: p < 25, mode="reasoned")
    fast = _sets(50, lambda p, r: 25 <= p < 49, mode="fast")
    first = _check(ge.box_mode_gate(reasoned, fast, tool="loop"), "hit")
    again = _check(ge.box_mode_gate(reasoned, fast, tool="loop"), "hit")
    other = _check(ge.box_mode_gate(reasoned, fast, tool="loop", seed=7), "hit")
    assert (first["lower"], first["upper"]) == (again["lower"], again["upper"])
    assert (first["lower"], first["upper"]) != (other["lower"], other["upper"])


def test_the_bootstrap_is_stratified_by_set():
    # Set 1 always hits on both sides, set 2 never: a pooled resample that
    # crossed sets would move Δ; stratified, every draw keeps each set's
    # share, so Δ is 0 in every draw.
    def hit(pair, run):
        return pair % 2 == 0

    result = ge.box_mode_gate(_sets(20, hit, mode="reasoned"), _sets(20, hit, mode="fast"),
                              tool="loop")
    check = _check(result, "hit")
    assert (check["lower"], check["upper"]) == (0.0, 0.0)
    assert check["per_set"] == {0: {"pairs": 10, "reasoned": 1.0, "fast": 1.0},
                                1: {"pairs": 10, "reasoned": 0.0, "fast": 0.0}}


@pytest.mark.parametrize("verdict, exit_code", [("PASS", 0), ("FAIL", 1), ("INCONCLUSIVE", 2)])
def test_the_gate_exits_with_its_verdict(tmp_path, verdict, exit_code, capsys):
    rules = {"PASS": (lambda p, r: True, lambda p, r: True),
             "FAIL": (lambda p, r: True, lambda p, r: p % 5 != 0),
             "INCONCLUSIVE": (lambda p, r: p < 25, lambda p, r: 25 <= p < 49)}[verdict]
    n = 100 if verdict == "FAIL" else 50
    reasoned = _sets(n, rules[0], mode="reasoned", sets=1)[0]
    fast = _sets(n, rules[1], mode="fast", sets=1)[0]
    b = _out(tmp_path / "b.json", reasoned)
    c = _out(tmp_path / "c.json", fast)
    with pytest.raises(SystemExit) as exc:
        ge.main(["--gate", str(b), str(c), "--max-rate-loss", "0.05"])
    assert exc.value.code == exit_code
    out = capsys.readouterr().out
    assert f"verdict : {verdict}" in out and f"exit {exit_code}" in out


def test_two_e2e_files_pair_by_criterion_and_refine_whatever_their_labels(tmp_path):
    usage = "the usage history"
    reasoned = [_run(f"p{i}.png", c, mode="reasoned", tool="e2e", refine=refine, hit=True)
                for i in range(12) for c, refine in ((AMOUNT, "marks"), (usage, "grid"))]
    fast = [_run(f"p{i}.png", c, mode="fast", tool="e2e", refine=refine, hit=True)
            for i in range(12) for c, refine in ((AMOUNT, "marks"), (usage, "grid"))]
    side_b = ge.gate_side("reasoned", str(_out(tmp_path / "b.json", reasoned, tool="e2e",
                                               label="p4_B")))
    side_c = ge.gate_side("fast", str(_out(tmp_path / "c.json", fast, tool="e2e",
                                           label="p4_C_other_label")))
    result = ge.box_mode_gate(side_b.sets, side_c.sets, tool="e2e")
    assert [(c["criterion"], c["refine"]) for c in result["cells"]] == [
        (AMOUNT, "marks"), (usage, "grid")]
    for cell in result["cells"]:
        assert [c["check"] for c in cell["checks"]] == [
            "hit", "wrong box", 'right "not found"', "error"]
        assert _check({"cells": [cell]}, "hit")["pairs"] == 12 and cell["dropped"] == [0, 0]
    assert side_b.names == ["label 'p4_B', model qwen3.8-solo"]


def test_a_loop_only_file_pairs_by_refine_mode_and_drops_one_sided_pairs():
    reasoned = [[_run(f"p{i}.png", mode="reasoned", refine="marks", hit=True) for i in range(12)]]
    fast = [[_run(f"p{i}.png", mode="fast", refine="marks", hit=True) for i in range(10)]
            + [_run("only-fast.png", mode="fast", refine="marks", hit=True)]]
    result = ge.box_mode_gate(reasoned, fast, tool="loop")
    (cell,) = result["cells"]
    assert (cell["criterion"], cell["refine"]) == (AMOUNT, "marks")
    assert cell["dropped"] == [2, 1]                     # p10, p11 / only-fast
    assert _check(result, "hit")["pairs"] == 10
    # Another refine mode on one side is another cell: nothing pairs.
    grid = [[_run(f"p{i}.png", mode="fast", refine="grid", hit=True) for i in range(12)]]
    cells = ge.box_mode_gate(reasoned, grid, tool="loop")["cells"]
    assert [(c["refine"], c["dropped"]) for c in cells] == [("grid", [0, 12]), ("marks", [12, 0])]


def test_an_errored_run_is_out_of_the_accuracy_rates_and_in_the_error_rate():
    # The absent page: two runs right, one job that failed — its record has
    # no truth keys and must not read as "right".
    def side(mode, failed):
        runs = []
        for i in range(10):
            runs += [_run(f"a{i}.png", mode=mode, tool="e2e", expected="absent", correct=True)
                     for _ in range(2)]
            runs.append(_run(f"a{i}.png", mode=mode, tool="e2e", expected=None, accepted=False,
                             status="job_failed", hit=None, correct=None) if failed else
                        _run(f"a{i}.png", mode=mode, tool="e2e", expected="absent",
                             correct=True))
        for unit in ([] if not failed else range(10)):
            runs.append(_run(f"p{unit}.png", mode=mode, tool="e2e", hit=False, status="error",
                             error_kind="no JSON in response"))
        runs += [_run(f"p{i}.png", mode=mode, tool="e2e", hit=True) for i in range(10)]
        return [runs]

    result = ge.box_mode_gate(side("reasoned", False), side("fast", True), tool="e2e")
    right = _check(result, 'right "not found"')
    assert (right["reasoned"], right["fast"], right["runs"]) == (1.0, 1.0, [30, 20])
    hit = _check(result, "hit")                          # the unit errors are not misses
    assert (hit["reasoned"], hit["fast"], hit["runs"]) == (1.0, 1.0, [10, 10])
    error = _check(result, "error")
    assert error["reasoned"] == 0.0 and error["fast"] == pytest.approx(20 / 50)
    assert error["verdict"] == "FAIL" and result["verdict"] == "FAIL"


def _without(record: dict, *keys: str) -> dict:
    return {k: v for k, v in record.items() if k not in keys}


@pytest.mark.parametrize("make, fragment", [
    (lambda: _without(_run("p.png", mode="reasoned"), "box_mode"), "has no box_mode"),
    (lambda: _run("p.png", mode="fast"), "holds a 'fast' record"),
    (lambda: _run("p.png", mode="reasoned", config="ask"), "ran configuration 'ask'"),
], ids=["no-box-mode", "the-other-mode", "a-guided-config"])
def test_the_gate_refuses_a_bad_record(tmp_path, make, fragment):
    b = _out(tmp_path / "b.json", [make()])
    c = _out(tmp_path / "c.json", [_run("p.png", mode="fast")])
    with pytest.raises(SystemExit) as exc:
        ge.run_gate(str(b), str(c), max_rate_loss=0.05)
    assert fragment in str(exc.value)


def test_the_gate_refuses_a_criterion_under_two_refine_modes_in_one_file(tmp_path):
    b = _out(tmp_path / "b.json", [_run("p.png", mode="reasoned", refine="grid"),
                                   _run("q.png", mode="reasoned", refine="marks")])
    c = _out(tmp_path / "c.json", [_run("p.png", mode="fast")])
    with pytest.raises(SystemExit, match=r"ran under \['grid', 'marks'\]"):
        ge.run_gate(str(b), str(c), max_rate_loss=0.05)


def test_the_gate_refuses_mixed_tools_and_uneven_sides(tmp_path):
    loop_b = _out(tmp_path / "b.json", [_run("p.png", mode="reasoned")])
    e2e_c = _out(tmp_path / "c.json", [_run("p.png", mode="fast", tool="e2e")], tool="e2e")
    loop_c = _out(tmp_path / "c2.json", [_run("p.png", mode="fast")])
    e2e_b = _out(tmp_path / "b2.json", [_run("p.png", mode="reasoned", tool="e2e")], tool="e2e")
    with pytest.raises(SystemExit, match="compare files of one tool"):
        ge.run_gate(str(loop_b), str(e2e_c), max_rate_loss=0.05)
    with pytest.raises(SystemExit, match="compare files of one tool"):
        ge.run_gate(f"{loop_b},{e2e_b}", f"{loop_c},{loop_c}", max_rate_loss=0.05)
    with pytest.raises(SystemExit, match="lists 2 set"):
        ge.run_gate(f"{loop_b},{loop_b}", str(loop_c), max_rate_loss=0.05)
    junk = tmp_path / "junk.json"
    junk.write_text(json.dumps({"records": []}), encoding="utf-8")
    with pytest.raises(SystemExit, match="is not an --out file"):
        ge.run_gate(str(junk), str(loop_c), max_rate_loss=0.05)


def test_context_and_max_rate_loss_go_only_with_the_gate(capsys):
    for argv in (["--context", "x.json"], ["--max-rate-loss", "0.1"]):
        with pytest.raises(SystemExit) as exc:
            ge.main(argv)
        assert exc.value.code == 2
    assert "only go with --gate" in capsys.readouterr().err


def test_the_partial_yes_numbers():
    def attempt(n, *, valid=True, accepted=False, score=3, partial="unset"):
        out = {"attempt": n, "valid": valid, "accepted": accepted, "verify_score": score}
        if partial != "unset":
            out["verify_partial"] = partial
        return out

    runs = [
        # A partial-yes reject, then an accepted attempt: followed.
        {"attempt_log": [attempt(1, partial=True), attempt(2, accepted=True, score=9)]},
        # A partial-no reject, then a partial-yes reject that nothing follows.
        {"attempt_log": [attempt(1, partial=False), attempt(2, partial=True)]},
        # A verify that read no partial; an invalid box (no verify) is no reject.
        {"attempt_log": [attempt(1), attempt(2, valid=False, score=None, partial=True)]},
        # An accepted attempt is not a reject, partial or not.
        {"attempt_log": [attempt(1, accepted=True, score=8, partial=True)]},
    ]
    assert ge._partial_numbers(runs) == {
        "rejected_yes": 2, "rejected_no": 1, "rejected_absent": 1,
        "yes_rate": pytest.approx(2 / 3), "yes_then_accepted": 1}
    # No attempt carries verify_partial: not run.
    assert ge._partial_numbers([{"attempt_log": [attempt(1)]}]) is None
    # verify_partial on, and every fast partial readout failed (an error, maybe a readout,
    # never verify_partial): run, each reject "not read" — never reported as off.
    failed = attempt(1) | {"verify_partial_error": "readout incomplete: …"}
    refused = attempt(2) | {"verify_partial_readout": {"distribution": {}},
                            "verify_partial_error": "probability cap reached: …"}
    assert ge._partial_numbers([{"attempt_log": [failed, refused]}]) == {
        "rejected_yes": 0, "rejected_no": 0, "rejected_absent": 2, "yes_rate": None,
        "yes_then_accepted": 0}


def test_the_marks_fallbacks_are_counted_by_the_template_they_came_from():
    from config import MARKS_NO_ANSWER
    from llm import boxes as llm_boxes
    from llm.client import Written

    def fast(text, finish="stop"):
        return llm_boxes.read_fast_marks(Written(text=text, finish_reason=finish, tokens=None),
                                         40)[1]

    no_lines = __import__("asyncio").run(llm_boxes.marks_lines_in(
        (0, 0, 10, 10), native_lines=None, text_lines=[], window_lines=None))[2]
    sentences = {
        "FAST_MARKS_CEILING": fast("12, 1", "length"),
        "FAST_MARKS_EMPTY": fast("  "),
        "FAST_MARKS_NONE": fast("0"),
        "FAST_MARKS_NOT_NUMBERS": fast("Amount 12"),
        "MARKS_NO_ANSWER": llm_boxes.read_fast_marks(None, 40)[1],
        "a mark out of range": fast("45"),
        "no text line in the window": no_lines,
        "marks: null": llm_boxes.parse_marks({"marks": None}, 40)[1],
        "no 'marks' key": llm_boxes.parse_marks({}, 40)[1],
        "not a list of mark numbers": llm_boxes.parse_marks({"marks": ["x"]}, 40)[1],
    }
    assert sentences["MARKS_NO_ANSWER"] == MARKS_NO_ANSWER
    for tier in llm_boxes.MARKS_TIERS.values():
        assert ge._fallback_template(f"93 {tier} text lines lie inside the refine window, "
                                     "over the cap of 40") == "over the marks cap"
    for name, sentence in sentences.items():
        assert sentence and ge._fallback_template(sentence) == name, (name, sentence)
    assert ge._fallback_template("something the service never wrote") == "other"


MARKER = "ZZ-MODEL-WORDS-ZZ"


def _seeded(image, mode, **kw):
    """A run carrying model words and filled sentences everywhere the gate
    must never print them."""
    attempts = [
        {"attempt": 1, "valid": True, "accepted": False, "verify_score": 3,
         "verify_reason": MARKER, "verify_partial": True,
         "reject": f"the crop of your previous box did not show {MARKER}",
         "refine_mode": "grid", "marks_fallback": "mark 45 is not one of the 40 marks shown",
         "marks_tokens": [{"token": MARKER, "p": 0.5}], "verify_error": f"wrote {MARKER}"},
        {"attempt": 2, "valid": True, "accepted": True, "verify_score": 9,
         "refine_mode": "grid", "marks_fallback": f"{MARKER} was written"},
    ]
    record = _run(image, mode=mode, hit=True, attempts=attempts, **kw)
    record["answers"] = [{"kind": "fast_refine", "ok": False, "raw": MARKER, "reason": MARKER,
                          "text": MARKER, "token": MARKER}]
    record["call_log"] = [{"kind": "fast_refine", "seconds": 0.5, "ok": True, "finish": "length"}]
    return record


def test_the_gate_prints_no_page_name_token_sentence_or_model_text(tmp_path, capsys):
    b = _out(tmp_path / "sets" / "ops" / "b.json",
             [_seeded(f"{MARKER}-{i}.png", "reasoned") for i in range(12)])
    c = _out(tmp_path / "sets" / "ops" / "c.json",
             [_seeded(f"{MARKER}-{i}.png", "fast") for i in range(12)])
    code = ge.run_gate(str(b), str(c), max_rate_loss=0.05, draws=200)
    out = capsys.readouterr().out
    assert code == 0 and "verdict : PASS" in out
    assert MARKER not in out and "mark 45" not in out and "did not show" not in out
    # What it does print: the template names, the partial numbers, the kinds.
    assert "a mark out of range ×12" in out and "other ×12" in out
    assert "partial-yes rate 100%" in out and "followed by an accepted attempt" in out
    assert "fast_refine" in out and "finish length 12" in out
    assert str(b.parent) in out


def test_a_readout_kinds_finish_length_is_printed_as_not_applicable(tmp_path, capsys):
    # A readout (the scoring readout `fast`, `resolve`, the loop's `fast_verify`) is cut by its
    # max_tokens on purpose, so it ends "length": its count is kept, never printed as the
    # truncation signal it is for the other kinds.
    from llm import client as llm_client

    def runs(mode):
        out = []
        for i in range(10):
            record = _run(f"p{i}.png", mode=mode, hit=True)
            record["call_log"] = [{"kind": "fast_verify", "seconds": 0.2, "ok": True,
                                   "finish": "length"},
                                  {"kind": "fast_ask", "seconds": 1.8, "ok": True,
                                   "finish": "length"}]
            out.append(record)
        return out

    b, c = _out(tmp_path / "b.json", runs("reasoned")), _out(tmp_path / "c.json", runs("fast"))
    assert ge.run_gate(str(b), str(c), max_rate_loss=0.05, draws=200) == 0
    out = capsys.readouterr().out
    assert "finish length n/a (readout)" in out
    assert "finish length 10, failed 0" in out                  # fast_ask: a real truncation
    for kind in ("fast", "resolve", "fast_verify"):
        assert kind in llm_client.CALL_KINDS                     # the names the service logs
        assert ge._finish_length(kind, 7) == "n/a (readout)"
    for kind in ("fast_refine", "fast_ask", "score", "escalate", "ask"):
        assert ge._finish_length(kind, 7) == "7"


def test_the_attempt_log_keeps_the_marks_token_probabilities_only():
    from llm.boxes import BoxAttempt

    attempt = BoxAttempt(attempt=1, valid=True, mode="fast", coarse_bbox_grid=[1, 2, 3, 4],
                         refine_mode="grid", marks_fallback="the fast marks answer was empty",
                         marks_tokens=[{"token": "Amount", "p": 0.41}, {"token": " 12", "p": 0.9}])
    entry = ge._attempt_entry(attempt)
    assert entry["marks_token_p"] == [0.41, 0.9] and "marks_tokens" not in entry
    assert "Amount" not in json.dumps(entry)
    assert {k: v for k, v in entry.items() if k != "marks_token_p"} == {
        k: v for k, v in attempt.as_dict().items() if k != "marks_tokens"}
    # A reasoned attempt (no tokens) is its record unchanged.
    plain = BoxAttempt(attempt=1, valid=True, verify_score=8, accepted=True)
    assert ge._attempt_entry(plain) == plain.as_dict()


def test_a_loop_only_context_file_keeps_its_configurations_apart(tmp_path, capsys):
    # A grounding_experiment file of the default configurations: the guided runs ("all") and
    # the unguided ("off") are different runs, never pooled into one rate.
    records = ([_run(f"p{i}.png", mode="reasoned", hit=True) for i in range(10)]
               + [_run(f"p{i}.png", mode="reasoned", hit=i < 5, config="all") for i in range(10)])
    rates = ge.context_rates(_out(tmp_path / "ge_all.json", records))
    assert [(c["config"], c["runs"], c["hit"]) for c in rates["cells"]] == [
        ("off", 10, 1.0), ("all", 10, 0.5)]
    b = _out(tmp_path / "b.json", [_run(f"p{i}.png", mode="reasoned", hit=True)
                                   for i in range(10)])
    c = _out(tmp_path / "c.json", [_run(f"p{i}.png", mode="fast", hit=True) for i in range(10)])
    ge.run_gate(str(b), str(c), max_rate_loss=0.05, context=str(tmp_path / "ge_all.json"),
                draws=200)
    out = capsys.readouterr().out
    assert f"{AMOUNT!r}, refine grid, config off: 10 run(s); hit 100%" in out
    assert f"{AMOUNT!r}, refine grid, config all: 10 run(s); hit 50%" in out


def test_context_files_without_box_mode_are_only_printed(tmp_path, capsys):
    reasoned = _out(tmp_path / "b.json", [_run(f"p{i}.png", mode="reasoned", tool="e2e",
                                               hit=True) for i in range(10)], tool="e2e")
    fast = _out(tmp_path / "c.json", [_run(f"p{i}.png", mode="fast", tool="e2e", hit=True)
                                      for i in range(10)], tool="e2e")
    # The 2026-11-04 e2e_guided shape: no box_mode, no refine — options_used.refine.
    old = [_without(_run(f"p{i}.png", mode="x", tool="e2e", hit=i < 7), "box_mode", "refine")
           | {"options_used": {"refine": "marks"}} for i in range(10)]
    old.append(_without(_run("gone.png", mode="x", tool="e2e", expected=None, correct=None,
                             status="job_failed", accepted=False, hit=None), "box_mode", "refine"))
    guided = _out(tmp_path / "e2e_guided.json", old, tool="e2e", label="guided",
                  model=None)
    assert ge.run_gate(str(reasoned), str(fast), max_rate_loss=0.05, context=str(guided),
                       draws=200) == 0
    out = capsys.readouterr().out
    assert f"context — not gated: {guided}" in out and "label 'guided', model the default" in out
    assert f"{AMOUNT!r}, refine marks: 11 run(s); hit 70%" in out and "errors 9%" in out
    # Never a gate side.
    with pytest.raises(SystemExit, match="has no box_mode"):
        ge.run_gate(str(guided), str(fast), max_rate_loss=0.05)
