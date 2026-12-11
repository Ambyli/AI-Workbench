"""``options.answer.debias`` — a label yesno / choice read in both orders (ZT-603 phase 5, brief § 3).

A debiased fast / adaptive label answer posts TWO readouts: the labels as listed (``fast/<name>``),
then reversed (``fast_reversed/<name>``, call kind ``fast``; the same scheme, its symbols by
position — ``A`` names the last label). Each readout is mapped back to the labels RAW, and the
answer's distribution is their MEAN — what the judgement, the reason, the unit, the adaptive signal
and the box gate read. No calibration is applied to a debiased answer, on either readout or on the
mean (the user's decision after the box run, reversing the brief's F3: the kind's
``fast.calibration.label`` leaf was fitted on given-order readouts — on the reversed one it
corrects the lean twice, and calibrated-then-averaged did worse than the raw mean), so
``detail.answer.calibrated`` is false. ``detail.answer.orders`` keeps each readout's own data (D4').
A readout refused or capped in EITHER order is the readout's failure (F6): fast — the unit errors;
adaptive — it escalates.

Pinned here (the brief's § 3.4 list):

  * the 400s — debias true on a reasoned criterion (``ANSWER_DEBIAS_NEEDS_READOUT``), the key on
    levels / rating / hits (``ANSWER_DEBIAS_KIND``), a non-bool (``ANSWER_FIELD_TYPE``); false is
    accepted everywhere it is a field;
  * the resolved form (``debias`` false when unset, on yesno / choice only) and its identity;
  * the two calls — their labels, kinds and order, the shared prefix, the reversed list;
  * the symbols reassigned by position;
  * the raw mean, never calibrated — with a leaf passed (Platt and temperature, hand-computed:
    the raw mean, not the calibrated readouts' mean) and with a leaf fitted on the entry (the
    undebiased answer beside it calibrated as before) — with ``orders`` keeping each readout RAW
    (no ``calibrated`` flag: always false, so dropped) and the answer recomputed from ``orders``
    alone;
  * a first-position lean cancelled (a scripted model that always favours ``A``) — and the box
    gate reading the mean;
  * one order refused (fast: the unit error naming the order; adaptive: it escalates; a refused
    given readout posts no reversed one);
  * number codes in both orders;
  * the adaptive threshold reading the debiased confidence;
  * ``orders`` against the published schema; a mean level keeps none;
  * the round trip of ``debias`` through the payload and ``identity()``.

The reversed prompts' hashes are ``FAST_LABEL_GOLDEN`` entries in ``test_label_answers.py``.
"""

from __future__ import annotations

import asyncio
import json
import math
import statistics
import uuid
from types import SimpleNamespace

import pytest

import config
from analysis import pipeline as analysis_pipeline
from api import criterion_options
from api.schemas import AssessRequest, CriterionInput
from common.logprobs import platt, softmax_temperature
from documents import loading
from inference import naming as inference_naming
from inference import transport
from llm import answers as llm_answers
from llm.answers import rate_label, readout_scheme, resolve
from models import settings as models_settings
from models.registry import parse_registry, use_registry
from units import settings as units_settings

from test_fast_mode import _png, readout_response
from test_label_answers import (
    ALWAYS,
    E2E,
    QUICK,
    TXT_DOC,
    UTILITY_LABELS,
    Typed,
    _c,
    _choice_answer,
    _codes_reply,
    _model_entry,
    _request_error,
    _run,
    _SYMBOL,
    _user_of,
    e2e,  # noqa: F401 -- the fixture
)

YESNO = {"type": "label", "kind": "yesno", "debias": True}
CHOICE = {**_choice_answer(UTILITY_LABELS, ["utility bill"]), "debias": True}


def _accepts(kind: str) -> str:
    return llm_answers.accepts("label", kind)


# ---------------------------------------------------------------------------
# The request: the 400s, the resolved form, identity, the payload round trip
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [None, "reasoned"])
@pytest.mark.parametrize("answer, kind", [(YESNO, "yesno"), (CHOICE, "choice")])
def test_debias_true_on_a_reasoned_criterion_is_a_400(mode, answer, kind):
    options = {"answer": answer, **({"mode": mode} if mode else {})}
    message = _request_error(_c(**options))
    assert config.ANSWER_DEBIAS_NEEDS_READOUT.format(mode="reasoned", accepts=_accepts(kind)) in message


@pytest.mark.parametrize("answer, what", [
    ({"type": "label", "kind": "levels", "levels": ["low", "high"], "pass": {"labels": ["high"]},
      "debias": True}, "label levels"),
    ({"type": "label", "kind": "levels", "levels": ["low", "high"], "pass": {"labels": ["high"]},
      "debias": False}, "label levels"),
    ({"type": "rating", "debias": True}, "rating"),
    ({"type": "hits", "debias": False}, "hits"),
])
def test_debias_off_a_yesno_or_choice_is_a_400(answer, what):
    type_, kind = answer["type"], answer.get("kind")
    accepts = llm_answers.accepts(type_, kind)
    expected = config.ANSWER_DEBIAS_KIND.format(what=what, why=config.ANSWER_DEBIAS_WHY[what],
                                                accepts=accepts)
    assert expected in _request_error(_c(model="qwen3.8-solo", mode="fast", answer=answer))


def test_debias_on_a_text_criterion_is_a_400():
    message = _request_error({"name": "Total", "type": "text", "options": {"answer": {"type": "hits", "debias": True}}})
    assert config.ANSWER_DEBIAS_KIND.format(what="hits", why=config.ANSWER_DEBIAS_WHY["hits"],
                                           accepts=config.ANSWER_ACCEPTS["hits"]) in message


def test_debias_must_be_a_bool():
    message = _request_error(_c(model="qwen3.8-solo", mode="fast",
                                answer={"type": "label", "kind": "yesno", "debias": "yes"}))
    assert config.ANSWER_FIELD_TYPE.format(key="debias", expected=config.ANSWER_FIELD_EXPECTED["debias"],
                                           got="'yes'", accepts=_accepts("yesno")) in message


def test_what_the_request_accepts():
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("fast yesno", model="qwen3.8-solo", mode="fast", answer=YESNO),
        _c("adaptive choice", model="qwen3.8-solo", mode="adaptive", answer=CHOICE),
        # false is the default: accepted in every mode, reasoned included.
        _c("reasoned false", answer={"type": "label", "kind": "yesno", "debias": False}),
        _c("null", answer={"type": "label", "kind": "yesno", "debias": None}),
    ]})


def test_the_resolved_form():
    yes = resolve({"type": "label", "kind": "yesno"}, criterion_type="llm")
    assert list(yes) == ["type", "kind", "yes_means", "no_means", "pass", "debias"] and yes["debias"] is False
    assert resolve(YESNO, criterion_type="llm")["debias"] is True
    choice = resolve(CHOICE, criterion_type="llm")
    assert list(choice) == ["type", "kind", "labels", "pass", "debias"] and choice["debias"] is True
    levels = resolve({"type": "label", "kind": "levels", "levels": ["a1", "b1"]}, criterion_type="llm")
    assert "debias" not in levels
    for answer in (yes, choice):                   # the resolved form is a valid input
        assert resolve(answer, criterion_type="llm")["debias"] is answer["debias"]
    assert llm_answers.is_debiased(choice) and not llm_answers.is_debiased(yes)
    assert not llm_answers.is_debiased(levels) and not llm_answers.is_debiased(None)


def _identity(answer: dict, mode="fast") -> dict:
    c = CriterionInput.model_validate(_c(model="qwen3.8-solo", mode=mode, answer=answer))
    return criterion_options.identity(c.resolved_options(), "llm")


def test_debias_is_part_of_the_identity_and_false_equals_unset():
    unset = {"type": "label", "kind": "yesno"}
    assert _identity(unset) == _identity({**unset, "debias": False})
    assert _identity(unset) != _identity({**unset, "debias": True})
    assert _identity(unset)["answer"]["debias"] is False


def test_debias_round_trips_through_the_payload():
    request = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("on", model="qwen3.8-solo", mode="fast", answer=YESNO),
        _c("unset", model="qwen3.8-solo", mode="fast", answer={"type": "label", "kind": "choice",
                                                               "labels": ["a1", "b1"], "pass": {"labels": ["a1"]}}),
    ]})
    for c in request.criteria:
        dumped = json.loads(json.dumps(c.model_dump()))
        again = CriterionInput.model_validate(dumped)
        assert again.resolved_options() == c.resolved_options()
        assert criterion_options.identity(again.resolved_options(), "llm") == \
            criterion_options.identity(c.resolved_options(), "llm")
    on, unset = request.criteria
    assert on.model_dump()["options"]["answer"]["debias"] is True
    assert unset.model_dump()["options"]["answer"]["debias"] is None       # filled in by resolve() only
    assert unset.resolved_options()["answer"]["debias"] is False


# ---------------------------------------------------------------------------
# The pure layer: symbols by position, the raw mean
# ---------------------------------------------------------------------------


def _readout(probs: dict[str, float], *, coverage=1.0, unseen=0.0):
    return SimpleNamespace(probs=dict(probs), coverage=coverage, unseen_bound=unseen,
                           logprobs={k: math.log(v) for k, v in probs.items() if v > 0})


FAST52 = SimpleNamespace(
    alphabet=models_settings.FAST_DEFAULT_ALPHABET, label_cap=52, strip_markers=[],
)


def test_label_probs_reads_a_reversed_readout_by_position():
    answer = resolve(CHOICE, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    assert scheme.symbols == ("A", "B", "C")            # the same symbols in both orders
    readout = _readout({"A": 0.6, "B": 0.3, "C": 0.1})
    given, _ = llm_answers.label_probs(readout, scheme, "choice")
    reversed_, _ = llm_answers.label_probs(readout, scheme, "choice", reverse=True)
    assert given == [0.6, 0.3, 0.1]                      # A = utility bill
    assert reversed_ == [0.1, 0.3, 0.6]                  # A = other (the last label)


def test_debiased_distribution_is_the_plain_mean():
    assert llm_answers.debiased_distribution([0.8, 0.2], [0.6, 0.4]) == pytest.approx([0.7, 0.3])
    assert llm_answers.debiased_distribution([0.5, 0.3, 0.2], [0.7, 0.2, 0.1]) == pytest.approx([0.6, 0.25, 0.15])
    with pytest.raises(ValueError):
        llm_answers.debiased_distribution([0.5, 0.5], [0.2, 0.3, 0.5])


def test_a_debiased_yesno_is_the_raw_mean_even_with_a_platt_leaf():
    answer = resolve({"type": "label", "kind": "yesno", "debias": True}, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    calibration = SimpleNamespace(temperature=2.0, bias=-0.5)
    given = _readout({"A": 0.8, "B": 0.2})               # P(yes) 0.8
    reversed_ = _readout({"A": 0.4, "B": 0.6})           # reversed: A = no, so P(yes) 0.6
    rated = rate_label(given, scheme, answer, judged=True, calibration=calibration, reversed_readout=reversed_)
    # The raw mean: P(yes) (0.8 + 0.6) / 2 = 0.7 — a PASS at 70. The leaf passed in is not applied.
    assert float(rated["unit"].p_pass) == pytest.approx(0.7)     # the unit is the raw mean's
    detail = rated["detail"]
    assert detail["calibrated"] is False and detail["label"] == "yes" and rated["verdict"] == "PASS"
    assert rated["confidence"] == detail["confidence"] == 70
    assert rated["reason"] == config.FAST_LABEL_REASON.format(
        top="'yes' 0.7000, 'no' 0.3000", p=0.7, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    # NOT the mean of the calibrated readouts (how debias was first built): by hand, logit(0.8) =
    # 1.3863 → /2 - 0.5 = 0.1931 → 0.5481; logit(0.6) = 0.4055 → -0.2973 → 0.4262; their mean 0.4872
    # would have FAILED this unit.
    p_given, p_reversed = platt(0.8, 2.0, -0.5), platt(0.6, 2.0, -0.5)
    assert round(p_given, 4) == 0.5481 and round(p_reversed, 4) == 0.4262
    assert round((p_given + p_reversed) / 2, 4) == 0.4872
    # `orders` keeps each readout RAW, in label order (the reversed one mapped back: P(yes) 0.6),
    # and carries no `calibrated` flag (a debiased readout is never calibrated).
    assert detail["orders"] == [
        {"order": "given", "distribution": {"yes": 0.8, "no": 0.2}, "coverage": 1.0, "unseen_bound": 0.0},
        {"order": "reversed", "distribution": {"yes": 0.6, "no": 0.4}, "coverage": 1.0, "unseen_bound": 0.0},
    ]
    assert list(detail) == list(llm_answers.LABEL_DETAIL)         # every key, `orders` last
    # The same leaf on the same given readout WITHOUT debias is applied, as before.
    plain = rate_label(given, scheme, resolve({"type": "label", "kind": "yesno"}, criterion_type="llm"),
                       judged=True, calibration=calibration)
    assert plain["detail"]["calibrated"] is True
    assert float(plain["unit"].p_pass) == pytest.approx(p_given)


def test_a_debiased_choice_is_the_raw_mean_even_with_a_temperature_leaf():
    answer = resolve(CHOICE, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    calibration = SimpleNamespace(temperature=0.5)
    given = _readout({"A": 0.5, "B": 0.3, "C": 0.2})
    reversed_ = _readout({"A": 0.1, "B": 0.2, "C": 0.7})        # A = other, C = utility bill
    rated = rate_label(given, scheme, answer, judged=False, calibration=calibration, reversed_readout=reversed_)
    # The raw mean in label order: (0.5 + 0.7) / 2, (0.3 + 0.2) / 2, (0.2 + 0.1) / 2.
    assert rated["label"] == "utility bill" and rated["confidence"] == 60
    assert rated["detail"]["calibrated"] is False
    assert rated["reason"] == config.FAST_LABEL_REASON_UNJUDGED.format(
        top="'utility bill' 0.6000, 'permit' 0.2500, 'other' 0.1500")
    # NOT the mean of the calibrated readouts: by hand at T 0.5 (each p squared, renormalised),
    # given 25/38, 9/38, 4/38 and reversed (mapped back) 49/54, 4/54, 1/54 — 'utility bill' at 78.
    g = softmax_temperature({"A": math.log(0.5), "B": math.log(0.3), "C": math.log(0.2)}, 0.5)
    r = softmax_temperature({"A": math.log(0.1), "B": math.log(0.2), "C": math.log(0.7)}, 0.5)
    assert (round(g["A"], 4), round(r["C"], 4)) == (0.6579, 0.9074)
    assert round(100 * (g["A"] + r["C"]) / 2) == 78
    # `orders` keeps each readout RAW in label order.
    assert [o["distribution"] for o in rated["detail"]["orders"]] == [
        {"utility bill": 0.5, "permit": 0.3, "other": 0.2},
        {"utility bill": 0.7, "permit": 0.2, "other": 0.1},
    ]


def test_an_undebiased_rate_label_is_unchanged():
    answer = resolve({"type": "label", "kind": "yesno"}, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    rated = rate_label(_readout({"A": 0.7, "B": 0.3}), scheme, answer, judged=True)
    assert "orders" not in rated["detail"] and list(rated["detail"]) == ALWAYS
    assert rated["detail"]["tokens"] == 1 and rated["confidence"] == 70


def test_coverage_unseen_and_tokens_of_a_debiased_answer():
    answer = resolve(YESNO, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    rated = rate_label(_readout({"A": 0.9, "B": 0.1}, coverage=0.95, unseen=0.001), scheme, answer,
                       judged=True, reversed_readout=_readout({"A": 0.2, "B": 0.8}, coverage=0.8, unseen=0.004))
    detail = rated["detail"]
    assert (detail["coverage"], detail["unseen_bound"], detail["tokens"]) == (0.8, 0.004, 2)
    assert detail["calibrated"] is False
    assert [list(o) for o in detail["orders"]] == [["order", "distribution", "coverage", "unseen_bound"]] * 2
    assert [(o["coverage"], o["unseen_bound"]) for o in detail["orders"]] == [(0.95, 0.001), (0.8, 0.004)]


# ---------------------------------------------------------------------------
# End to end: the two calls, the lean, refusals, codes, adaptive, the schema
# ---------------------------------------------------------------------------


class Leaning:
    """A scripted model with NO opinion and a pure first-position lean: every readout puts
    ``first`` on ``A`` and the rest on ``B`` — whatever the labels are."""

    def __init__(self, first=0.7):
        self.first = first
        self.calls: list[dict] = []

    async def __call__(self, prompt):
        self.calls.append(prompt)
        return readout_response({"A": self.first, "B": round(1 - self.first, 6)})


def test_the_two_calls_their_labels_kinds_and_order(e2e, monkeypatch):
    model = Typed(tops={"q": {"yes": 0.9, "no": 0.1}})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", mode="fast", answer=YESNO)])["q"]
    assert entry["status"] == "ok"
    assert [(r["kind"], r["label"]) for r in e2e] == [("fast", "fast/q"), ("fast", "fast_reversed/q")]
    assert inference_naming.call_kind("fast_reversed/q") == "fast"
    # A criterion NAMED "reversed/x" is a plain fast readout, never the reversed prefix.
    assert inference_naming.call_kind("fast/reversed/x") == "fast"
    first, second = (p for _, p in model.calls)
    assert "  A = yes" in _user_of(first) and "  B = no" in _user_of(first)
    assert "  A = no" in _user_of(second) and "  B = yes" in _user_of(second)
    # The same prefix: the system prompt, the image, and the user text up to the list.
    assert first["messages"][0] == second["messages"][0]
    assert first["messages"][1]["content"][0] == second["messages"][1]["content"][0]
    head = _user_of(first).split(config.LABEL_HEADINGS["yesno"])[0]
    assert _user_of(second).startswith(head) and head.rstrip().endswith("CRITERION: q")
    assert first["max_tokens"] == second["max_tokens"] == 1
    # A model with no position bias: both orders agree, and the mean is the readout.
    answer = entry["detail"]["answer"]
    assert answer["label"] == "yes" and entry["confidence"] == 90
    assert [o["order"] for o in answer["orders"]] == list(config.DEBIAS_ORDERS)
    assert [o["distribution"] for o in answer["orders"]] == [{"yes": 0.9, "no": 0.1}] * 2
    assert entry["options_used"]["answer"]["debias"] is True


def test_the_symbols_are_reassigned_by_position(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.15, "permit": 0.8, "other": 0.05}})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(score=False, model="quick", mode="fast", answer={**_choice_answer(UTILITY_LABELS), "debias": True})])["q"]
    first, second = (_SYMBOL.findall(_user_of(p)) for _, p in model.calls)
    assert first == [("A", "utility bill"), ("B", "permit"), ("C", "other")]
    assert second == [("A", "other"), ("B", "permit"), ("C", "utility bill")]
    assert entry["detail"]["answer"]["label"] == "permit" and entry["detail"]["answer"]["confidence"] == 80


def test_a_first_position_lean_is_cancelled_and_the_box_gate_reads_the_mean(e2e, monkeypatch):
    model = Leaning(0.7)
    monkeypatch.setattr(transport, "_send", model)
    entries = _run([_c("plain", model="quick", mode="fast", boxes=True, answer={"type": "label", "kind": "yesno"}),
                    _c("debiased", model="quick", mode="fast", boxes=True, answer=YESNO)])
    plain, debiased = entries["plain"], entries["debiased"]
    # Biased: the lean alone answers yes, 70.
    assert (plain["verdict"], plain["detail"]["answer"]["label"], plain["confidence"]) == ("PASS", "yes", 70)
    assert plain["localization"]["calls"] > 0                    # a yes: the loop ran
    # Debiased: given P(yes) 0.7, reversed P(yes) 0.3 — the mean 0.5, a tie, which FAILS.
    orders = debiased["detail"]["answer"]["orders"]
    assert [o["distribution"]["yes"] for o in orders] == [0.7, 0.3]
    assert debiased["detail"]["unit"]["distribution"] == {"yes": 0.5, "no": 0.5}
    assert (debiased["verdict"], debiased["detail"]["answer"]["label"]) == ("FAIL", "no")
    assert debiased["localization"]["calls"] == 0                # the gate read the mean: no
    assert debiased["reason"] == config.FAST_LABEL_REASON.format(
        top="'yes' 0.5000, 'no' 0.5000", p=0.5, decimals=units_settings.DETAIL_FLOAT_DECIMALS)


def _refusing(order_to_refuse: str):
    """A model whose readout in one order puts most of its mass on no label (coverage 0.1,
    under fast.min_coverage) and answers yes otherwise."""
    async def send(prompt):
        reversed_ = "  A = no" in _user_of(prompt)
        if (order_to_refuse == "reversed") == reversed_:
            return readout_response({"I": 0.9, "A": 0.06, "B": 0.04})
        return readout_response({"A": 0.9, "B": 0.1} if not reversed_ else {"A": 0.1, "B": 0.9})
    return send


@pytest.mark.parametrize("order, readouts", [("given", 1), ("reversed", 2)])
def test_one_order_refused_fails_a_fast_unit(e2e, monkeypatch, order, readouts):
    monkeypatch.setattr(transport, "_send", _refusing(order))
    entry = _run([_c(model="quick", mode="fast", answer=YESNO)])["q"]
    assert entry["status"] == "error"
    assert entry["error"].startswith("readout incomplete: coverage 0.10 < 0.5")
    assert entry["error"].endswith(f" (the {order}-order readout of a debiased answer){config.FAST_UNIT_ERROR_FIX}")
    # A refused given readout posts no reversed one: a readout is posted once, never retried.
    assert len(e2e) == readouts


@pytest.mark.parametrize("order", ["given", "reversed"])
def test_one_order_refused_escalates_an_adaptive_unit(e2e, monkeypatch, order):
    reply = _refusing(order)
    reasoned = Typed(answers={"q": ("yes", 85, "a logo")})

    async def send(prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            return await reply(prompt)
        return await reasoned(prompt)

    monkeypatch.setattr(transport, "_send", send)
    entry = _run([_c(model="quick", mode="adaptive", answer=YESNO)])["q"]
    escalation = entry["detail"]["escalation"]
    assert entry["status"] == "ok" and escalation["escalated"] is True and escalation["signal"] is None
    assert escalation["why"].endswith(f" (the {order}-order readout of a debiased answer)")
    assert escalation["fast"]["coverage"] == 0.1                  # the refused readout's
    assert entry["detail"]["answer"]["source"] == "stated" and "orders" not in entry["detail"]["answer"]
    assert [r["kind"] for r in e2e][-1] == "escalate_answer"


def test_adaptive_reads_the_debiased_confidence(e2e, monkeypatch):
    async def send(prompt):
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            reversed_ = "  A = no" in _user_of(prompt)
            # given: P(yes) 0.9; reversed: P(yes) 0.6 (A = no 0.4) — the mean 0.75, under 80.
            return readout_response({"A": 0.4, "B": 0.6} if reversed_ else {"A": 0.9, "B": 0.1})
        return await Typed(answers={"q": ("yes", 88, "a logo")})(prompt)

    monkeypatch.setattr(transport, "_send", send)
    entries = _run([_c("q", model="quick", mode="adaptive", answer=YESNO),
                    _c("plain", model="quick", mode="adaptive", answer={"type": "label", "kind": "yesno"})])
    escalation = entries["q"]["detail"]["escalation"]
    assert (escalation["signal"], escalation["escalated"]) == (75, True)
    assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=75, threshold=80)
    assert escalation["fast"]["label"] == "yes" and escalation["fast"]["confidence"] == 75
    # Without debias the given readout alone stands at 90.
    assert entries["plain"]["detail"]["escalation"]["escalated"] is False
    assert entries["plain"]["detail"]["escalation"]["signal"] == 90


def test_a_debiased_adaptive_readout_that_stands_keeps_its_orders(e2e, monkeypatch):
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"utility bill": 0.9, "permit": 0.05, "other": 0.05}}))
    entry = _run([_c(model="quick", mode="adaptive", answer=CHOICE)])["q"]
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["escalation"]["escalated"] is False
    assert len(entry["detail"]["answer"]["orders"]) == 2


def test_number_codes_in_both_orders(e2e, monkeypatch):
    labels = [f"utility {i}" for i in range(25)]             # quick: label_cap 19 → codes 10-34
    calls: list[dict] = []

    async def send(prompt):
        calls.append(prompt)
        code = dict((label, symbol) for symbol, label in _SYMBOL.findall(_user_of(prompt)))["utility 17"]
        return _codes_reply([(code[0], 0.995), ("9", 0.005)], [(code[1], 0.99), ("0", 0.01)])

    monkeypatch.setattr(transport, "_send", send)
    entry = _run([_c(model="quick", mode="fast", answer={**_choice_answer(labels, ["utility 17"]), "debias": True})])["q"]
    first, second = (dict((label, symbol) for symbol, label in _SYMBOL.findall(_user_of(p))) for p in calls)
    assert (first["utility 0"], first["utility 17"]) == ("10", "27")
    assert (second["utility 24"], second["utility 17"]) == ("10", "17")      # the codes by position
    answer = entry["detail"]["answer"]
    assert (entry["verdict"], answer["label"], answer["readout"], answer["calibrated"]) == (
        "PASS", "utility 17", "codes", False)
    assert answer["tokens"] == 4                                  # 2 + 2 positions read
    assert [o["distribution"]["utility 17"] for o in answer["orders"]] == [0.99, 0.99]   # "20" took 0.01
    assert calls[0]["max_tokens"] == calls[1]["max_tokens"]


def test_a_calibrated_entry_answers_a_debiased_criterion_with_the_raw_mean(monkeypatch):
    """With fast.calibration.label.yesno set: a debiased answer is still the mean of the two RAW
    readouts — `calibrated: false`, the leaf applied to neither readout nor to the mean — and
    recomputable from `orders` alone; the undebiased criterion beside it on the same entry is
    calibrated, as before."""
    t, bias = 2.0, -0.5
    fast = {**QUICK, "calibration": {"label": {"yesno": {"temperature": t, "bias": bias}}}}
    reg = parse_registry({**E2E, "models": {**E2E["models"], "cal": _model_entry("cal", fast=fast)}},
                         env={models_settings.ESCALATION_MODEL_ENV: "reasoner"})

    async def send(prompt):
        # Given: P(yes) 0.9; reversed (A = no): P(yes) 0.6 — an asymmetric pair.
        if "  A = no" in _user_of(prompt):
            return readout_response({"A": 0.4, "B": 0.6})
        return readout_response({"A": 0.9, "B": 0.1})

    previous = use_registry(reg)
    try:
        monkeypatch.setattr(transport, "_send", send)
        from usage import ledger

        class Store:
            async def record(self, row):
                pass

        monkeypatch.setattr(ledger, "usage_store", Store())
        entries = _run([_c("q", model="cal", mode="fast", answer=YESNO),
                        _c("plain", model="cal", mode="fast", answer={"type": "label", "kind": "yesno"})])
    finally:
        use_registry(previous)
    entry = entries["q"]
    answer = entry["detail"]["answer"]
    orders = answer["orders"]
    # Each readout RAW, as the model gave it, mapped back to label order.
    assert [o["distribution"] for o in orders] == [{"yes": 0.9, "no": 0.1}, {"yes": 0.6, "no": 0.4}]
    assert answer["calibrated"] is False and all("calibrated" not in o for o in orders)
    # The answer: the raw mean, 0.75 — the leaf applied to nothing.
    assert entry["detail"]["unit"]["distribution"] == {"yes": 0.75, "no": 0.25}
    assert (entry["verdict"], answer["label"], entry["confidence"], answer["confidence"]) == ("PASS", "yes", 75, 75)
    calibrated_mean = (platt(0.9, t, bias) + platt(0.6, t, bias)) / 2
    assert round(calibrated_mean, 4) != 0.75 and round(platt(0.75, t, bias), 4) != 0.75
    # Recomputable from the record alone.
    assert statistics.fmean(o["distribution"]["yes"] for o in orders) == pytest.approx(0.75)
    # The entry's leaf is in force on the undebiased answer: Platt on its one readout.
    plain = entries["plain"]["detail"]
    assert plain["answer"]["calibrated"] is True and "orders" not in plain["answer"]
    assert plain["unit"]["distribution"]["yes"] == round(platt(0.9, t, bias), 4)


def test_an_uncalibrated_entry_answers_the_same_raw_mean(e2e, monkeypatch):
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"yes": 0.8, "no": 0.2}}))
    entry = _run([_c(model="quick", mode="fast", answer=YESNO)])["q"]
    answer = entry["detail"]["answer"]
    assert answer["calibrated"] is False and all("calibrated" not in o for o in answer["orders"])
    assert [o["distribution"] for o in answer["orders"]] == [{"yes": 0.8, "no": 0.2}] * 2
    assert entry["detail"]["unit"]["distribution"] == {"yes": 0.8, "no": 0.2}


def test_a_debiased_result_validates_against_the_published_schema(e2e, monkeypatch):
    from common.apidocs import schemas as apidocs_schemas

    root = __import__("pathlib").Path(__file__).resolve().parents[2]
    schema_file = apidocs_schemas.load_schemas(root / "ai" / "classifier" / "classifier.schemas.json")
    monkeypatch.setattr(transport, "_send", Typed(tops={"yesno": {"yes": 0.7, "no": 0.3},
                                                        "choice": {"utility bill": 0.9, "permit": 0.05, "other": 0.05}}))
    doc = loading.load_document_bytes(_png(), "p.png", None, keep_source=True)
    criteria = [CriterionInput.model_validate(c) for c in (
        _c("yesno", model="quick", mode="fast", boxes=True, answer=YESNO),
        _c("choice", score=False, model="quick", mode="adaptive", answer={**_choice_answer(UTILITY_LABELS), "debias": True}),
    )]
    result = asyncio.run(
        analysis_pipeline.analyze_document(doc, criteria, job_id=uuid.uuid4().hex[:12]),
    )
    errors = apidocs_schemas.validate(
        apidocs_schemas.standalone({"$ref": "#/$defs/assess_result"}, schema_file.defs), result)
    assert errors == [], errors
    values = apidocs_schemas.standalone({"allOf": [{"$ref": "#/$defs/answer_detail"},
                                                   {"$ref": "#/$defs/answer_detail_values"}]}, schema_file.defs)
    for entry in result["assessment"]["per_criterion_scores"].values():
        answer = entry["detail"]["answer"]
        assert list(answer) == list(llm_answers.LABEL_DETAIL)
        assert apidocs_schemas.validate(values, answer) == []
        # The values rules close each order and fix their order; a debiased answer is never
        # calibrated, and an order carries no `calibrated` flag.
        for broken in ({**answer, "orders": answer["orders"][::-1]},
                       {**answer, "orders": answer["orders"][:1]},
                       {**answer, "orders": [{**answer["orders"][0], "extra": 1}, answer["orders"][1]]},
                       {**answer, "orders": [{**answer["orders"][0], "calibrated": False}, answer["orders"][1]]},
                       {**answer, "calibrated": True}):
            assert apidocs_schemas.validate(values, broken) != []


def test_a_mean_level_keeps_no_orders_and_any_keeps_the_member_whole():
    from test_label_answers import _combined

    answer = resolve(YESNO, criterion_type="llm")
    scheme = readout_scheme(answer, FAST52)
    members = [rate_label(_readout({"A": a, "B": 1 - a}), scheme, answer, judged=True,
                          reversed_readout=_readout({"A": 1 - a, "B": a})) for a in (0.9, 0.2)]
    details = [m["detail"] for m in members]
    unit, chosen = _combined(members, "any", answer, True)
    picked = llm_answers.combine(details, rule="any", answer=answer, judged=True, unit=unit, chosen=chosen)
    assert picked == details[chosen] and len(picked["orders"]) == 2
    unit, _ = _combined(members, "mean", answer, True)
    mean = llm_answers.combine(details, rule="mean", answer=answer, judged=True, unit=unit)
    assert "orders" not in mean and list(mean) == ALWAYS
