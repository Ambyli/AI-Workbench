"""ZT-603 phase 3b: ``analyze_document`` results captured on 41be786 (phase 3, before
any 3b edit), compared to today's through ONE projection.

Each scenario runs the real pipeline with a scripted model (a test registry, no network): the
page text carries markers the model reads — ``MARK-<n>`` a reasoned 1-10 score, ``LBL-<i>``
a reasoned label (index ``i`` modulo the labels), ``TOP-<k>`` a readout's probabilities
(``FAST_RATING_TOPS`` / ``LABEL_TOPS``). The goldens are ``golden/units_<scenario>.json``:
the result's ``assessment``, ``items`` and ``verdict`` as 41be786 produced them.

**The projection** (:func:`project`, applied to BOTH sides, so it is idempotent) maps a 3b
result back onto 41be786's shape: it drops ``detail.unit``, ``detail.aggregate.units`` and
``options_used.answer`` (a text criterion's resolved ``answer.pass.min`` becomes
``options_used.min_count`` first; none → 1); maps an llm ``options_used.boxes`` object
(ZT-603 phase 4: the loop's resolved settings, null when off) back to 41be786's bool beside
its top-level ``max_attempts`` / ``refine`` / ``verify_partial`` / ``verify_min_span``;
renames the text record's ``pass_min`` back to ``min_count`` (null → 1); maps a label
``detail.answer`` back from ``detail.unit`` (``probabilities`` = the unit's distribution — a unit's own, the kept member's under any /
worst, the mixture under mean; null for a stated answer and a level that kept one, as phase 3
reported it — ``pass_probability`` = its ``bands.PASS``; ``type`` = its kind); and rewrites
the two recorded reason changes (the absent reason's ``min N`` → ``min_count=N``; a
shortfall's ``under min N`` → 41be786's sentence). A label level is phase 3's (any /
worst keep the picked member's own probability and confidence, a mean is the mixture), so its
numbers compare as they are. The golden side then gets the recorded cv clamp movers (
:data:`CV_MOVERS`, by detector and measured value), the text hits any / worst picks by
count (:data:`KEPT_MOVERS`, rebuilt from the golden's own kept item), the
unrounded rating means (:func:`_apply_unrounded_means`: a mean's score is its exact
mean — the golden's own ``detail.value``), and its overall scores recomputed from its own
per-criterion scores with TODAY's weighting (``analysis.weighting.compute_weighted_score``:
unrounded, band-normalised). Everything else — every score, verdict, confidence, reason and detail — is
JSON-equal.

**score: false only leaves the overall** (ZT-603; 41be786 withheld the judgement under it). A
scenario whose request differs from another's ONLY by ``score: false`` expects THAT scenario's
golden, with ``scored`` false and the overall recomputed (:data:`SCORE_FALSE_TWINS`: a yesno
has its verdict either way; its own 41be786 golden, the withheld record, stays on disk unused);
and a label without a verdict (a choice / levels without ``pass.labels``) reports its answer's
confidence — the ``detail.answer.confidence`` 41be786 computed and withheld — on the entry and
every ok item (:func:`_apply_verdictless_confidence`).

Capture (41be786 only — the scratch script of the build): ``UNITS_GOLDENS_CAPTURE=1``.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import pathlib
import re

import pytest

from common import exactness

import config
from analysis import pipeline as analysis_pipeline
from analysis.weighting import compute_weighted_score
from api.schemas import CriterionInput
from documents import loading
from inference import transport
from models.registry import parse_registry, use_registry
from results.evaluation import Outcome
from scoring import banding
from scoring import settings as scoring_settings
from units import judging as units_judging
from units import rounding

HERE = pathlib.Path(__file__).resolve().parent
GOLDEN_DIR = HERE / "golden"
CAPTURE = os.environ.get("UNITS_GOLDENS_CAPTURE") == "1"

# ---------------------------------------------------------------------------------------------
# The scripted model
# ---------------------------------------------------------------------------------------------

_ENTRY = {
    "description": "units goldens", "url": "http://quick:8000/v1/chat/completions",
    "served_name": "quick", "vision": True, "max_images_per_prompt": 3,
    "reasoning": {"style": "none"},
    "max_tokens": {"score": 100, "box": 50, "select": 60, "describe": 70},
    "timeout_s": 5, "max_concurrent": 3, "text_char_budget": 1000,
    "fast": {"chat_template_kwargs": {"enable_thinking": False}, "top_logprobs": 20},
}
REGISTRY = {"default": "quick", "models": {"quick": _ENTRY}}

# A fast rating readout per TOP-<k>: digit -> p (score = digit + 1).
FAST_RATING_TOPS = {
    0: {"7": 0.7, "8": 0.2, "5": 0.1},
    1: {"2": 0.5, "3": 0.3, "6": 0.2},
    2: {"8": 0.4, "9": 0.35, "4": 0.25},
    3: {"4": 0.45, "5": 0.2, "7": 0.35},
}
# A label readout per TOP-<k>, by label index; yesno (two labels) has its own.
LABEL_TOPS = {
    3: {0: [0.9, 0.08, 0.02], 1: [0.3, 0.6, 0.1], 2: [0.55, 0.15, 0.30], 3: [0.05, 0.25, 0.70]},
    2: {0: [0.9, 0.1], 1: [0.35, 0.65], 2: [0.55, 0.45], 3: [0.2, 0.8]},
}

_MARK = re.compile(r"MARK-(\d+)")
_LBL = re.compile(r"LBL-(\d+)")
_TOP = re.compile(r"TOP-(\d+)")
_SYMBOL = re.compile(r"^  (\S+) = (.*?)(?: — .*)?$", re.M)
_LISTED = re.compile(r'^  - (".*?")(?: — .*)?$', re.M)


def _user_text(prompt: dict) -> str:
    content = prompt["messages"][-1]["content"]
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))


def _readout(top: dict) -> dict:
    token = max(top, key=top.get)
    entry = {"token": token, "logprob": math.log(top[token]),
             "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
    return {"model": "quick",
            "choices": [{"message": {"content": token}, "finish_reason": "length",
                         "logprobs": {"content": [entry]}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 1}}


def _reply(body: dict) -> dict:
    return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 30}}


async def _send(prompt: dict) -> dict:
    system = prompt["messages"][0]["content"]
    system = system if isinstance(system, str) else json.dumps(system)
    user = _user_text(prompt)
    if "You locate features" in system:
        return _reply({"bbox": [100, 200, 300, 400], "confidence": 90, "reason": "it is there"})
    if "image crop" in system:
        return _reply({"score": 9, "reason": "it is there"})
    mark = int(_MARK.search(user).group(1)) if _MARK.search(user) else 5
    if prompt.get("logprobs") is True and "response_format" not in prompt:
        k = int(_TOP.search(user).group(1)) if _TOP.search(user) else 0
        # A label readout ends "Answer with the one letter / digit / number of your answer…";
        # the rating one lists its rubric's digits ("  9 = clearly present"), not labels.
        symbols = _SYMBOL.findall(user) if "of your answer" in user else []
        if not symbols:
            return _readout(FAST_RATING_TOPS[k])
        probs = LABEL_TOPS[len(symbols)][k]
        return _readout({symbol: probs[i] for i, (symbol, _label) in enumerate(symbols)})
    listed = _LISTED.findall(user)
    if listed:
        i = int(_LBL.search(user).group(1)) if _LBL.search(user) else 0
        label = json.loads(listed[i % len(listed)])
        return _reply({"answer": label, "confidence": 60 + 5 * (mark % 5), "reason": f"read {label}"})
    return _reply({"score": mark, "verdict": "PASS", "confidence": 60 + 5 * (mark % 5),
                   "reason": f"I see a {mark}."})


@pytest.fixture
def scripted(monkeypatch):
    from common.vision import Region
    from detector import client as detector_client
    from detector import settings as detector_settings
    from llm import boxes as llm_boxes

    reg = parse_registry(REGISTRY, env={})
    previous = use_registry(reg)
    monkeypatch.setattr(transport, "_send", _send)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    monkeypatch.setattr(detector_settings, "DETECTOR_URL", "http://stub")

    async def detect_page(image, labels, geometry, *, min_score, stats):
        stats.calls += 1
        return {label: ([Region(page=geometry.page if geometry else 0, kind="box", points=[(1, 1), (50, 50)],
                                label=label, score=0.8, source="detector")] if label == "has bicycle" else [])
                for label in labels}

    monkeypatch.setattr(detector_client, "detect_page", detect_page)
    yield
    use_registry(previous)


# ---------------------------------------------------------------------------------------------
# The documents (generated PDFs: native text, and gray / green fills for the cv detectors)
# ---------------------------------------------------------------------------------------------


def _pdf(pages: list) -> bytes:
    """A PDF, one page per entry: a str (text), or ``(gray 0-255, text, green share)``."""
    import pymupdf

    doc = pymupdf.open()
    for spec in pages:
        gray, text, green = (None, spec, 0.0) if isinstance(spec, str) else spec
        page = doc.new_page(width=400, height=300)
        if gray is not None:
            page.draw_rect(page.rect, color=None, fill=(gray / 255,) * 3)
        if green:
            page.draw_rect(pymupdf.Rect(0, 0, 400 * green, 300), color=None, fill=(0.1, 0.6, 0.1))
        page.insert_text((40, 60), text, fontsize=14)
        page.insert_text((40, 120), "The quick brown fox jumps over the lazy dog.", fontsize=11)
    return doc.tobytes()


DOC_A = ["Payment Terms: Net 30 MARK-8 LBL-0 TOP-0", "Notice to Owner MARK-3 LBL-1 TOP-1"]
DOC_B = ["Net 30 and Net 30 again MARK-9 LBL-0 TOP-2", "Terms Net 30 MARK-6 LBL-2 TOP-3"]
DOC_F1 = ["Nodice ov Komplition MARK-7", "Nothing to see here MARK-4"]
DOC_F2 = ["Notification of Completeness MARK-5", "Something else MARK-2"]
# The cv pages are ordered so that the cv clamp (into its verdict's band) never changes which member an
# any / worst level keeps: every PASS scored under 7 clamps to 7, so the member a level kept on
# 41be786 must still be the FIRST of the members it ties with after the clamp. Then each mover
# shows at the unit (and in the aggregate that keeps it) and nowhere else.
DOC_EXPOSURE = ([(200, "Bright", 0.0), (25, "Too dark", 0.0)], [(60, "Dim", 0.0), (128, "Mid gray", 0.0)])
DOC_SHARPNESS = ([(200, "Bright", 0.0), (60, "Dim", 0.0)], [(25, "Too dark", 0.0), (128, "Mid gray", 0.0)])
DOC_GREEN = ([(200, "Green strip", 0.1), (128, "Plain", 0.0)], [(128, "Plain", 0.0), (180, "Green strip", 0.12)])
DOC_ONE = [(128, "Payment Terms: Net 30 MARK-7 LBL-0 TOP-0", 0.0)]


def _docs(*pages_lists) -> list:
    return [loading.load_document_bytes(_pdf(pages), f"d{i}.pdf", None, keep_source=True)
            for i, pages in enumerate(pages_lists)]


# ---------------------------------------------------------------------------------------------
# The scenarios
# ---------------------------------------------------------------------------------------------

RULES = ("any", "worst", "all", "mean")
# The label criteria in the 3b request shape ({type: label, kind, pass: {labels}}) — the
# same questions the goldens were captured with in phase 3's shape.
CHOICE = {"type": "label", "kind": "choice",
          "labels": ["utility bill", "permit", {"label": "other", "means": "anything else"}],
          "pass": {"labels": ["utility bill"]}}
LEVELS = {"type": "label", "kind": "levels", "levels": ["unreadable", "readable", "crisp"],
          "pass": {"labels": ["readable", "crisp"]}}
YESNO = {"type": "label", "kind": "yesno"}
LABEL_KINDS = {"yesno": ("has a meter", YESNO, {"boxes": True}),
               "choice": ("which document", CHOICE, {}),
               "levels": ("how legible", LEVELS, {})}


def _hits_min(n: int) -> dict:
    """A text criterion's threshold in the 3b shape (41be786 sent ``options.min_count``)."""
    return {"type": "hits", "pass": {"min": n}}


def _label_criteria(kind: str, scored: bool, mode) -> list[dict]:
    """Every pages x documents pairing of the 41be786 rule matrix for one label kind, one
    criterion each, named by its pairing. ``scored`` false sends ``score: false`` and drops
    ``pass`` (a choice / levels then has no verdict, and a choice takes mean only; a yesno keeps
    its default pass labels)."""
    name, answer, extra = LABEL_KINDS[kind]
    if not scored:
        answer = {k: v for k, v in answer.items() if k != "pass"}
    rules = ("mean",) if (kind == "choice" and not scored) else RULES
    out = []
    for pages in rules:
        for documents in rules:
            options = {**extra, "answer": answer, "aggregate": {"pages": pages, "documents": documents}}
            if mode:
                options["mode"] = mode
            out.append({"name": f"{name} {pages} {documents}", "type": "llm", "score": scored,
                        "options": options})
    return out


def _scenarios() -> dict:
    s = {
        "text_sum_min1": ((DOC_A, DOC_B), [{"name": "Net 30", "type": "text"}]),
        # The 3b request shape: a text threshold is answer.pass.min (min_count is a 400).
        "text_sum_min3": ((DOC_A, DOC_B), [
            {"name": "Net 30", "type": "text", "options": {"answer": _hits_min(3)}},
            {"name": "Net 30 twice", "type": "text", "options": {"pattern": "Net 30", "answer": _hits_min(2),
                                                                  "aggregate": {"pages": "any",
                                                                                "documents": "sum"}}}]),
        "text_fuzzy_near_miss": ((DOC_F1, DOC_F2), [
            {"name": "Notice of Completion", "type": "text", "options": {"match": "fuzzy"}}]),
        "text_document_scope": ((DOC_A, DOC_B), [
            {"name": "Net 30", "type": "text", "options": {"scope": "document"}},
            {"name": "Net 30 min 2", "type": "text",
             "options": {"pattern": "Net 30", "scope": "document", "answer": _hits_min(2)}},
            {"name": "Net 30 any", "type": "text",
             "options": {"pattern": "Net 30", "aggregate": {"pages": "any", "documents": "any"}}}]),
        "llm_rating": ((DOC_A, DOC_B), [
            {"name": "has a meter", "type": "llm", "options": {"hint": "presence"}},
            {"name": "is legible", "type": "llm", "weight": 2, "options": {"hint": "quality"}},
            {"name": "mean quality", "type": "llm", "weight": 1.5, "options": {"aggregate": "mean"}},
            {"name": "mean then worst", "type": "llm", "options": {"aggregate": {"pages": "mean",
                                                                                 "documents": "worst"}}}]),
        "llm_fast_rating": ((DOC_A, DOC_B), [
            {"name": "has a meter", "type": "llm", "options": {"hint": "presence", "mode": "fast"}},
            {"name": "is legible", "type": "llm", "options": {"hint": "quality", "mode": "fast"}},
            {"name": "mean quality", "type": "llm", "options": {"aggregate": "mean", "mode": "fast"}}]),
        "cv_exposure_worst": (DOC_EXPOSURE, [{"name": "exposure", "type": "cv"},
                                             {"name": "has text", "type": "cv"}]),
        "cv_sharpness_worst": (DOC_SHARPNESS, [{"name": "sharpness", "type": "cv"}]),
        "cv_vegetation_worst": (DOC_GREEN, [{"name": "has vegetation", "type": "cv"}]),
        "single_page": ((DOC_ONE,), [
            {"name": "has a meter", "type": "llm", "options": {"hint": "presence"}},
            {"name": "Net 30", "type": "text"},
            {"name": "exposure", "type": "cv"}, {"name": "sharpness", "type": "cv"},
            {"name": "has bicycle", "type": "detector"},
            {"name": "is it a bill", "type": "llm", "options": {"answer": CHOICE}}]),
    }
    for mode in (None, "fast"):
        for kind in LABEL_KINDS:
            for scored in (True, False):
                key = f"labels_{mode or 'reasoned'}_{kind}_{'judged' if scored else 'unjudged'}"
                s[key] = ((DOC_A, DOC_B), _label_criteria(kind, scored, mode))
    return s


SCENARIOS = _scenarios()

# scenario -> the scenario whose golden it expects: its request is that one's with `score: false`
# (checked by test_a_score_false_twin_differs_only_by_score).
SCORE_FALSE_TWINS = {f"labels_{mode}_yesno_unjudged": f"labels_{mode}_yesno_judged"
                     for mode in ("reasoned", "fast")}


def _criteria(raw: list[dict]) -> list[CriterionInput]:
    return [CriterionInput.model_validate(copy.deepcopy(c)) for c in raw]


def run_scenario(name: str) -> dict:
    """The scenario's result: ``{"assessment", "items", "verdict"}``."""
    pages_lists, raw = SCENARIOS[name]
    result = asyncio.run(analysis_pipeline.analyze_document(_docs(*pages_lists), _criteria(raw)))
    return {"assessment": result["assessment"], "items": result["items"], "verdict": result["verdict"]}


# ---------------------------------------------------------------------------------------------
# The projection (3b → 41be786's shape), the cv movers and the overall recompute
# ---------------------------------------------------------------------------------------------

# The cv clamp: (detector, measured detail.value, 41be786 score, clamped score) — every cv
# score in these goldens that the clamp into its verdict's band moved. Verdicts never move.
CV_MOVERS: list[tuple[str, float, int, int]] = [
    ("check_blur", 139.489, 4, 7),             # sharpness PASS under 7
    ("check_blur", 162.4522, 5, 7),
    ("check_blur", 185.4228, 6, 7),
    ("check_exposure", 59.8875, 2, 7),         # exposure PASS at the dim end of the normal range
    ("check_exposure", 126.7355, 5, 7),
    ("check_exposure", 127.4144, 5, 7),
    ("detect_vegetation", 0.1007, 9, 6),       # vegetation MARGINAL above 6 (green ratio 8-15%)
    ("detect_vegetation", 0.1199, 10, 6),
]

_ABSENT_TAIL = re.compile(r"\((\w+) match, min (\d+)\)\.")
_SHORTFALL = re.compile(r"Found (\d+(?:\.\d+)?)x via (\w+) match(?: \(best ratio (\d\.\d\d)\))?, under min (\d+)\.")


def _shortfall_as_head(detail: dict):
    """41be786's sentence for a shortfall (0 < count < min_count): the absent reason
    (contains / exact / regex), or the near-miss one (fuzzy)."""
    def head(m: re.Match) -> str:
        count, match, ratio, need = m.groups()
        if match == "fuzzy":
            return (f"Best fuzzy match scored {float(ratio):.2f}, below the "
                    f"{detail['fuzzy_threshold']:.2f} threshold.")
        return (f"'{detail['pattern']}' not found in {detail['searched_chars']} characters of document "
                f"text ({match} match, min_count={need}).")
    return head


def _project_reason(reason, detail):
    if not isinstance(reason, str):
        return reason
    reason = _ABSENT_TAIL.sub(lambda m: f"({m.group(1)} match, min_count={m.group(2)}).", reason)
    if isinstance(detail, dict) and _SHORTFALL.search(reason):
        reason = _SHORTFALL.sub(_shortfall_as_head(detail), reason)
    return reason


def _a_mixture(unit: dict, aggregate) -> bool:
    """Whether a label level's distribution is a mixture: its own rule is a mean, or it kept
    (any / worst) a member that is one (``aggregate.units[from]``; a kept pages-level member is
    a unit)."""
    rule = unit.get("rule")
    if rule == "mean":
        return True
    if rule is None or not isinstance(aggregate, dict):
        return False
    kept = (aggregate.get("units") or {}).get(aggregate.get("from"))
    return isinstance(kept, dict) and kept.get("rule") == "mean"


def _project_detail(detail):
    if not isinstance(detail, dict):
        return detail
    unit = detail.pop("unit", None)
    aggregate = detail.get("aggregate")
    mixture = isinstance(unit, dict) and _a_mixture(unit, aggregate)
    if isinstance(aggregate, dict):
        aggregate.pop("units", None)
    if "pass_min" in detail:
        need = detail.pop("pass_min")
        detail["min_count"] = 1 if need is None else need
    answer = detail.get("answer")
    if isinstance(answer, dict) and answer.get("type") == "label":
        answer["type"] = answer.pop("kind")
        if isinstance(unit, dict):
            # A stated answer reported no probabilities in phase 3 (its one-hot is detail.unit's
            # distribution now), and neither did a level that kept one (any / worst keep the
            # member's answer whole); a mean of stated answers reported their mixture.
            stated = answer.get("source") == "stated" and not mixture
            answer["probabilities"] = None if stated else unit.get("distribution")
            bands = unit.get("bands")
            answer["pass_probability"] = bands.get("PASS") if isinstance(bands, dict) else None
    return detail


# The box loop's settings as 41be786 echoed them for an llm criterion whose loop was off: the
# service defaults (the goldens' container ran with none set).
_LOOP_DEFAULTS = {"max_attempts": config.LLM_BBOX_MAX_ATTEMPTS, "refine": "grid",
                  "verify_partial": False, "verify_min_span": 0.0}


def _project_hint(options: dict) -> None:
    """ZT-603 (the value answer's change): ``options.hint`` belongs to the rating alone, so a
    hits / label answer's ``options_used`` carries no ``hint``; 41be786 echoed the stored default
    ``"auto"`` on every llm criterion (``ocr`` without a text ``pattern``). Idempotent."""
    if "ocr" in options and "pattern" not in options and "hint" not in options:
        options["hint"] = "auto"


def _project_boxes(options: dict) -> None:
    """ZT-603 phase 4: an llm ``options_used.boxes`` is the loop's resolved object (null =
    off); 41be786 echoed ``boxes`` as a bool beside the loop's top-level settings (their
    service defaults when off). A golden's bool is left as it is (idempotent)."""
    if "hint" not in options or isinstance(options.get("boxes"), bool):
        return
    boxes = options["boxes"]
    loop = boxes if isinstance(boxes, dict) else _LOOP_DEFAULTS
    options["boxes"] = boxes is not None
    options.update({key: loop[key] for key in _LOOP_DEFAULTS})


def _project_entry(entry: dict) -> None:
    entry["detail"] = _project_detail(entry.get("detail"))
    entry["reason"] = _project_reason(entry.get("reason"), entry.get("detail"))
    options = entry.get("options_used")
    if isinstance(options, dict):
        _project_hint(options)
        _project_boxes(options)
        answer = options.pop("answer", None)
        if "pattern" in options and isinstance(answer, dict) and answer.get("type") == "hits":
            # A text criterion's threshold: 41be786 echoed options.min_count.
            options["min_count"] = (answer.get("pass") or {}).get("min") or 1
    for item in entry.get("items") or []:
        item["detail"] = _project_detail(item.get("detail"))
        item["reason"] = _project_reason(item.get("reason"), item.get("detail"))


def project(result: dict) -> dict:
    """``result`` (a 3b result, or a golden: idempotent) in 41be786's shape."""
    out = copy.deepcopy(result)
    for entry in out["assessment"]["per_criterion_scores"].values():
        _project_entry(entry)
    return out


def _apply_cv_movers(result: dict) -> dict:
    """Every cv unit (and any / worst aggregate, which keeps its chosen unit's detail) whose
    detector and measured value are a recorded mover gets the clamped score."""
    for entry in result["assessment"]["per_criterion_scores"].values():
        if entry.get("method") != "cv":
            continue
        for e in [entry, *(entry.get("items") or [])]:
            detail = e.get("detail") or {}
            for detector, value, old, new in CV_MOVERS:
                if detail.get("detector") == detector and detail.get("value") == value and e.get("score") == old:
                    e["score"] = new
    return result


# (scenario, criterion) -> (the document a text hits any / worst now keeps, its kept item): a
# text hits level ranks by (count, best ratio); 41be786 kept the FIRST of equal
# scores. The expected entry is rebuilt from the golden's own item (its detail whole, the reason
# chain to it, its judgement) — the score and verdict cannot move (the monotone rubric).
KEPT_MOVERS: dict[tuple[str, str], tuple[str, int]] = {
    ("text_document_scope", "Net 30 any"): ("document 1", 2),
}


def _apply_kept_movers(name: str, result: dict) -> dict:
    for (scenario, cname), (document, item) in KEPT_MOVERS.items():
        if scenario != name:
            continue
        entry = result["assessment"]["per_criterion_scores"][cname]
        kept = next(u for u in entry["items"] if u["item"] == item)
        pages = sum(1 for u in entry["items"] if u["document"] == kept["document"])
        block = {**entry["detail"]["aggregate"], "from": document}
        entry["detail"] = {**kept["detail"], "aggregate": block}
        used = entry["aggregate_used"]
        entry["reason"] = (f"{used['documents']} of {len(block['values'])} document(s) → {document}: "
                           f"{used['pages']} of {pages} item(s) → item {item}: {kept['reason']}")
        for key in ("score", "verdict", "confidence"):
            entry[key] = kept[key]
    return result


_MEAN_NUMBER = re.compile(r"score\(s\) = \d+\.\d\d")


def _apply_unrounded_means(result: dict) -> dict:
    """A rating mean is its EXACT mean, judged unrounded (41be786 rounded it). The golden's
    own ``detail.value`` of a stable-keys llm rating detail IS that mean (the members' values
    are their scores), so the expected score, verdict and the reason's number come from it —
    for the mean's own entry and for a documents any / worst that kept one whole."""
    for entry in result["assessment"]["per_criterion_scores"].values():
        for e in [entry, *(entry.get("items") or [])]:
            detail = e.get("detail")
            if (e.get("method", entry.get("method")) != "llm" or not isinstance(detail, dict)
                    or "aggregate" not in detail or "answer" in detail or "text_sent" in detail
                    or e.get("score") is None or detail.get("value") is None):
                continue
            mean = exactness.exact(detail["value"])
            e["score"] = rounding.as_number(
                mean, banding.rating_lines(scoring_settings.DEFAULT_RATING_PASS),
            )
            e["verdict"] = units_judging.judge_rating(mean, scoring_settings.DEFAULT_RATING_PASS)
            e["reason"] = _MEAN_NUMBER.sub(f"score(s) = {rounding.score_text(mean)}", e["reason"])
    return result


def _apply_verdictless_confidence(result: dict, criteria: list[CriterionInput]) -> dict:
    """A label without a verdict reports its answer's confidence on the entry and every ok item
    (41be786 computed it — ``detail.answer.confidence`` — and withheld it under ``score: false``)."""
    entries = result["assessment"]["per_criterion_scores"]
    for c in criteria:
        if c.has_verdict():
            continue
        entry = entries[c.name]
        for e in [entry, *(entry.get("items") or [])]:
            if e.get("status") == "ok":
                e["confidence"] = e["detail"]["answer"]["confidence"]
    return result


def _apply_score_false(result: dict, criteria: list[CriterionInput]) -> dict:
    """Each entry's ``scored`` is its criterion's ``score`` (a twin's golden was captured scored)."""
    entries = result["assessment"]["per_criterion_scores"]
    for c in criteria:
        entries[c.name]["scored"] = c.score
    return result


def _outcome(entry: dict) -> Outcome:
    return Outcome(status=entry["status"], score=entry.get("score"), verdict=entry.get("verdict"),
                   complete=entry.get("complete", True))


def _recompute_overall(result: dict, criteria: list[CriterionInput]) -> dict:
    """The golden's overall scores from its own per-criterion (and per-item) scores, with
    41be786's weighting — the rule 3b changes (unrounded, band-normalised)."""
    entries = result["assessment"]["per_criterion_scores"]
    scored = compute_weighted_score(criteria, {c.name: _outcome(entries[c.name]) for c in criteria})
    result["assessment"].update(scored)
    doc_scope = {c.name: "scope: document" for c in criteria
                 if (c.resolved_options() or {}).get("scope") == "document"}
    for row in result["items"]:
        outcomes = {}
        for c in criteria:
            if c.name in doc_scope:
                continue
            item = next(i for i in entries[c.name]["items"] if i["item"] == row["item"])
            outcomes[c.name] = _outcome(item)
        per_item = compute_weighted_score(criteria, outcomes, not_applicable=doc_scope)
        row.update(overall_score=per_item["overall_score"], overall_verdict=per_item["overall_verdict"],
                   complete=per_item["complete"])
    result["verdict"] = result["assessment"]["overall_verdict"] if "verdict" in result else None
    return result


def expected_of(name: str, golden: dict) -> dict:
    """``golden`` is the golden of ``SCORE_FALSE_TWINS.get(name, name)``."""
    _, raw = SCENARIOS[name]
    criteria = _criteria(raw)
    moved = _apply_unrounded_means(_apply_kept_movers(name, _apply_cv_movers(project(golden))))
    moved = _apply_score_false(_apply_verdictless_confidence(moved, criteria), criteria)
    return _recompute_overall(moved, criteria)


def _golden_path(name: str) -> pathlib.Path:
    return GOLDEN_DIR / f"units_{name}.json"


def _dump(value) -> bytes:
    return (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_units_golden(scripted, name):
    got = run_scenario(name)
    path = _golden_path(name)
    if CAPTURE:
        # A twin has no golden of its own: it expects its scored scenario's.
        if name not in SCORE_FALSE_TWINS:
            GOLDEN_DIR.mkdir(exist_ok=True)
            path.write_bytes(_dump(got))
        return
    golden = json.loads(_golden_path(SCORE_FALSE_TWINS.get(name, name)).read_text(encoding="utf-8"))
    expected = expected_of(name, golden)
    actual = project(got)
    if actual != expected:
        # A readable first difference.
        for cname, entry in expected["assessment"]["per_criterion_scores"].items():
            other = actual["assessment"]["per_criterion_scores"].get(cname)
            assert other == entry, f"{name} / {cname}"
    assert actual == expected


@pytest.mark.parametrize("name", list(SCORE_FALSE_TWINS))
def test_a_score_false_twin_differs_only_by_score(name):
    """A twin's request is its golden scenario's with ``score: false`` — nothing else — so
    today's result must be that golden's, the overall aside (score: false only leaves it)."""
    pages, raw = SCENARIOS[name]
    twin_pages, twin_raw = SCENARIOS[SCORE_FALSE_TWINS[name]]
    assert pages == twin_pages
    assert all(c["score"] is False for c in raw) and all(c["score"] is True for c in twin_raw)
    as_scored = [_criteria([{**c, "score": True}])[0].model_dump() for c in raw]
    assert as_scored == [c.model_dump() for c in _criteria(twin_raw)]


def test_every_scenario_has_a_golden():
    if CAPTURE:
        pytest.skip("capturing")
    on_disk = {p.name for p in GOLDEN_DIR.glob("units_*.json")}
    assert on_disk == {_golden_path(n).name for n in SCENARIOS if n not in SCORE_FALSE_TWINS}


def test_the_projection_is_idempotent():
    if CAPTURE:
        pytest.skip("capturing")
    for name in SCENARIOS:
        if name in SCORE_FALSE_TWINS:
            continue
        golden = json.loads(_golden_path(name).read_text(encoding="utf-8"))
        assert project(project(golden)) == project(golden)
