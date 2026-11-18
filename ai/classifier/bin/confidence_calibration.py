"""Measure which confidence signal predicts a right answer — then calibrate it.

An ``llm`` result carries ``detail.confidence`` (``llm/confidence.py``): the
model's stated 0-100, and — for an entry whose ``models.yaml``
``confidence.method`` is ``logprobs`` or ``sampling`` — the probability of its
own verdict, the score distribution's certainty, the samples' agreement.
Which of them is worth trusting is an empirical, per-model question, so this
script answers it on real documents before anything is flipped:

  1. **Fast pass.** Every (criterion, page) unit runs through
     ``analysis.pipeline.analyze_document`` in-process (no job id, nothing
     written) on the model exactly as configured — what production runs.
  2. **Label.** The same unit re-runs on a DELIBERATE copy of the entry,
     ``<id>@deliberate``: ``dataclasses.replace`` of the spec with the
     reasoning value ``--deliberate-reasoning`` (xhigh; only for an entry
     whose reasoning is a ``chat_template_kwargs`` variable — any other entry
     differs only in budget and time), ``max_tokens.score``
     ``--deliberate-max-tokens``, ``timeout_s`` ``--deliberate-timeout``, its
     own limit of ``--concurrency`` and no confidence measurement. Its
     verdict (the majority of ``--samples K`` runs) is the label — a
     label-free check: "would the model, thinking hard, agree with its fast
     self?". Human labels (``--labels``) override it wherever present.
  3. **Score the signals.** For ``stated / 100``, ``verdict_probability``,
     ``certainty`` (``1 - entropy / log2(10)``) and, for sampling,
     ``agreement``: the rate the fast verdict matched the label, AUROC for
     "fast verdict == label", ECE (10 bins), Brier, and a 10-bin histogram.
     Plus, per model id, the seconds per call and the response bytes (the
     size / latency check for logprobs).
  4. **Fit.** Isotonic regression (``llm.confidence.fit_isotonic``) of
     correctness on the best signal by AUROC, printed as a ready-to-paste
     ``confidence.calibration`` block. Paste it only when that signal beats
     ``stated`` on AUROC; flipping ``headline: calibrated`` is a separate,
     later edit.

**This has to run where the model is** — in the classifier container
(``bin/`` ships in the image), off-hours: its calls come ON TOP of
production's slots (the harness is its own process with its own limits;
``--concurrency`` bounds both passes)::

    docker exec classifier uv run --no-sync python bin/confidence_calibration.py \\
        --docs /data/calibration/docs --criteria /data/calibration/criteria.json \\
        --model muse-glimmer --concurrency 1 --out /data/calibration.json

(``--no-sync`` is required in the container: a plain ``uv run`` would try to
sync the image's environment.)

``--criteria`` is grounding_experiment's shape: a JSON object mapping a file
name to its criteria, or a bare list applied to every file. A criterion is a
name (an ``llm`` criterion, hint ``auto``) or ``{"name", "options"}`` — llm
options (``hint``, ``ocr``, …); ``boxes`` is always off::

    {"bill-01.pdf": ["shows an account number", {"name": "is signed",
                                                  "options": {"hint": "presence"}}]}

``--labels labels.json`` = ``{file: {criterion: "PASS" | "MARGINAL" | "FAIL"}}``
(a verdict for every page of that file) or ``{file: {criterion: {"<item>":
verdict}}}`` per page. ``--export-labels out.csv`` writes file, item, page,
criterion, the fast verdict / score / reason, the deliberate label and an
empty ``expected`` column for a person to fill in (then turn it into
``--labels``). Its ``fast_reason`` column (and a record's ``fast.reason`` in
``--out``) is MODEL OUTPUT — the model's own words, which can quote the page
or the criterion.

Re-run after a model, prompt or reasoning change: a calibration describes one
model answering one prompt at one reasoning depth.

**``--mode fast``** (ZT-603: the fast readout and adaptive's threshold). The
default above (``--mode reasoned``) is unchanged. For every LABELLED
(criterion, page) — ``--labels`` is required: a person's verdicts, or the
``--export-labels`` CSV's deliberate labels turned into that JSON — it runs:

  1. **The readout**: ``analyze_document`` with the criterion's
     ``options.mode`` "fast" on ``--model`` (which needs a ``fast:`` block),
     capturing each unit's raw ``common.logprobs.OptionReadout`` (an
     incomplete / capped readout is recorded as such — adaptive would
     escalate it — and keeps its logprobs, coverage and ``unseen_bound``
     whenever the readout was read at all);
  2. **The reasoned answer**: the same criteria reasoned on the escalation
     model — ``--escalation-model``, else the registry's
     (``CLASSIFIER_ESCALATION_MODEL``, else the default) — what adaptive
     would escalate to.

Then it fits a TEMPERATURE for the ``rating`` answer type — the one that
minimises the log loss of the labelled verdict's band under ``p ∝
exp(logprob / T)``, a stdlib grid search over ``TEMPERATURE_GRID`` — and
prints accuracy / AUROC / ECE / Brier / seconds per unit for the raw readout,
the calibrated one and the reasoned baseline (the signal: each answer's
headline confidence / 100; over the units that answer answered, ``n``) —
and ``acc/all``, each one's accuracy over EVERY labelled unit with an
unanswered one counted wrong — and an **escalation curve**: for each
threshold 50..95 (step 5), the share of units adaptive would escalate
(calibrated readout confidence under it, or an incomplete / capped readout),
the accuracy of the adaptive result over every labelled unit (the readout at
or over the threshold, else the reasoned answer — a reasoned call that
failed keeps a complete readout's; a readout whose own request failed is
not escalated, the unit errors and counts wrong, as in production) and the
model-seconds per unit (the readout, plus the reasoned call when escalated).
The suggested ``escalate_below`` is the lowest threshold whose accuracy is
within ``--max-accuracy-loss`` (0.01) of the reasoned ``acc/all`` (else the
highest), printed with the calibration as a block to merge under the
entry's ``fast:``::

    docker exec classifier uv run --no-sync python bin/confidence_calibration.py --mode fast \\
        --docs /data/calibration/docs --criteria /data/calibration/criteria.json \\
        --labels /data/calibration/labels.json --model qwen3.8-solo \\
        --concurrency 1 --out /data/calibration-fast.json

**A fixed temperature — the holdout run.** ``--temperature T`` (a finite
number in [0.01, 100]) uses T and fits nothing; ``--no-fit`` uses the
readout model's own ``fast.calibration.rating`` temperature (1.0, the raw
readout, when it has none). Every calibrated number — the calibrated row,
the curve, ``suggested_escalate_below`` and the printed block — is then at
that temperature. The summary's ``temperature_source`` says where it came
from: ``fitted`` (the default), ``given`` (``--temperature``),
``configured`` (``--no-fit``, the entry's) or ``identity`` (1.0: ``--no-fit``
on an entry without one, or nothing to fit). The two flags exclude each
other. Fit on the evaluation set's ``tune`` split (no flag), then run
``holdout`` ONCE with ``--temperature T --escalate-below N`` (the tune
run's T and suggested ``escalate_below``) AND the tune run's
``--max-unseen-mass X`` if it had one (the cap decides which readouts are
rated and which escalate, so T and the curve depend on it) — or, with the
tune block (which carries that cap) pasted and the container restarted,
``--no-fit``; never refit on holdout. A fixed-temperature run prints its
block as a holdout CHECK, never one to paste (its ``escalate_below`` was
picked on holdout), naming the T and the cap it was measured under.

**The holdout answer — ``--escalate-below N``** (an integer in [0, 100];
only with ``--temperature`` or ``--no-fit``, else an argument error;
``--no-fit`` without it checks the entry's own
``fast.escalate_below.rating``). The run reads the curve at N (on the 50..95
grid or not: ``_curve_point``, the same units and temperature) and records
``checked_escalate_below``: ``threshold``, ``source`` (``given`` |
``configured``), ``escalation_rate``, ``accuracy``,
``model_seconds_per_item``, ``reasoned_accuracy_all``, ``floor`` (that
minus ``--max-accuracy-loss``) and ``verdict`` — PASS iff ``accuracy`` >=
``floor``, else FAIL; null with no labelled unit or no reasoned answer (no
baseline). The summary's last printed line is that answer (``at
escalate_below 80 (given, from tune): accuracy 0.912 vs reasoned 0.918 -
0.01 = 0.908 -> PASS; escalated 23.0%, 1.40 model-s/item``), followed only
by ``wrote <out>`` when ``--out`` is given. A fitted run has neither. With
no complete labelled readout there is no block in any mode (the answer is
still printed). The records carry the raw logprobs either way.

**The probability cap.** A capped or incomplete readout's record keeps its
probabilities as an ``ok`` one's does, so ``fast.max_unseen_mass`` can be
re-measured from the records' ``unseen_bound`` distribution.
``--max-unseen-mass X`` runs the readouts under that cap instead of the
entry's (a copy of the entry for this run, dropped when ``run`` returns;
``models.yaml`` is never edited); the summary records ``max_unseen_mass``
and ``max_unseen_mass_source`` (``given`` | ``configured``), and the printed
block carries the cap the curve was measured under.

``--samples``, the ``--deliberate-*`` knobs and ``--export-labels`` belong to
the default mode; ``--temperature``, ``--no-fit``, ``--max-unseen-mass`` and
``--escalate-below`` to ``--mode fast`` (without it they are an argument
error).

**Errors never quote their message** (either mode). Every criterion is
validated as each pass sends it BEFORE any model call; an invalid one stops
the run, named by its position, field path and pydantic error type
(``criteria.json: 1 invalid criterion, nothing was run …`` over
``criterion 3 of the list (as the fast readout): name string_too_long``; an
undeclared key as ``<key>``) — never pydantic's message or input, which
quote it; a malformed ``--criteria`` shape is named by its position and
type. A file that fails while running
prints its basename and the exception TYPE only — a model error can quote a
criterion name, which is customer text — and the service's own warnings
during the run are printed with every argument redacted (an exception as
its type, a number as itself, anything else as ``<type>``), prefixed with
the file and, inside a unit, its item (the scheduler's unit-failure line
included).

Process flow position: none — a standalone operator tool. It runs the same
``analyze_document`` the worker runs, so what it measures is what production
does, not a reimplementation of it.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import dataclasses
import datetime as dt
import functools
import json
import logging
import math
import numbers
import pathlib
import statistics
import sys
import time
import types
from collections import Counter
from contextvars import ContextVar
from typing import Any, Iterator, Optional

# The classifier's modules import each other by bare name (the container's
# WORKDIR). Running this from `bin/` needs the parent on the path.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pydantic import ValidationError  # noqa: E402

import analysis  # noqa: E402
from analysis import scheduler as analysis_scheduler  # noqa: E402
from api.criterion_options import OPTIONS_MODELS  # noqa: E402
from api.schemas import CriterionInput  # noqa: E402
from common.logprobs import OptionReadout, softmax_temperature  # noqa: E402
from config import (  # noqa: E402
    DEFAULT_ANSWER_TYPE_BY_CRITERION,
    DEFAULT_RATING_PASS,
    ESCALATE_BELOW_MAX,
    ESCALATE_BELOW_MIN,
    FAST_DIGITS,
    FAST_SCORE_OFFSET,
)
from llm import client as llm_client  # noqa: E402
from llm import confidence as llm_confidence  # noqa: E402
from llm import usage as llm_usage  # noqa: E402
from llm.models import ConfidenceConfig, ModelSpec, Registry, get_registry, use_registry  # noqa: E402
from utils import verdict_from_score  # noqa: E402

VERDICTS = ("PASS", "MARGINAL", "FAIL")
SIGNALS = ("stated", "verdict_probability", "certainty", "agreement")
# The answer type this tool fits: the llm default, the 1-10 rating — its fast.calibration.rating
# and fast.escalate_below.rating (the hits and label keys are phase 5's).
RATING = DEFAULT_ANSWER_TYPE_BY_CRITERION["llm"]
BINS = 10

# --mode fast: the temperatures the log-loss fit tries (log-spaced from MIN to
# MAX; 1.0 — the raw readout — is one of them), the floor on a probability
# whose log is taken, and the escalation curve's thresholds.
TEMPERATURE_MIN = 0.25
TEMPERATURE_MAX = 8.0
TEMPERATURE_STEPS = 81
TEMPERATURE_GRID: tuple[float, ...] = tuple(
    round(TEMPERATURE_MIN * (TEMPERATURE_MAX / TEMPERATURE_MIN) ** (i / (TEMPERATURE_STEPS - 1)), 4)
    for i in range(TEMPERATURE_STEPS)
)
LOG_LOSS_FLOOR = 1e-12
CURVE_THRESHOLDS: tuple[int, ...] = tuple(range(50, 100, 5))
DEFAULT_MAX_ACCURACY_LOSS = 0.01
# --temperature's accepted range: the fit grid's [0.25, 8] widened 25-fold and
# 12.5-fold. Outside it is a typo — and a non-finite or subnormal one would
# only fail in softmax_temperature, AFTER every model call of the run.
TEMPERATURE_GIVEN_MIN = 0.01
TEMPERATURE_GIVEN_MAX = 100.0
# The flags that belong to --mode fast: (the argparse dest, the flag).
FAST_ONLY_FLAGS = (("temperature", "--temperature"), ("no_fit", "--no-fit"),
                   ("max_unseen_mass", "--max-unseen-mass"),
                   ("escalate_below", "--escalate-below"))
# The threshold a fixed-temperature (holdout) run checks — the summary's
# `checked_escalate_below.source` — and its printed wording.
ESCALATE_BELOW_SOURCES = {
    "given": "given, from tune",
    "configured": "configured, the entry's",
}
# The floor (the reasoned acc/all, 4 decimals, minus the operator's
# --max-accuracy-loss) is rounded to this many decimals — for the suggested
# escalate_below and for checked_escalate_below alike: float noise rounded
# away, so an accuracy exactly at the floor is within it / a PASS.
FLOOR_DIGITS = 10
# Where the temperature in use came from (the summary's `temperature_source`)
# — the printed wording of each one that was not fitted on this run.
TEMPERATURE_SOURCES = {
    "given": "given (--temperature)",
    "configured": "the entry's fast.calibration.rating (--no-fit)",
    "identity": "the raw readout (--no-fit: the entry has no fast.calibration.rating)",
}


# ---------------------------------------------------------------------------
# Error text: never a message, never a criterion
# ---------------------------------------------------------------------------

# The document file being run, for the redacted log lines' prefix.
_LOG_FILE: ContextVar[Optional[str]] = ContextVar("confidence_calibration_file", default=None)
# The item of the unit the scheduler is evaluating, for the same prefix: the
# scheduler logs a unit's failure (analysis.scheduler._failed) after that
# unit's llm.usage.unit_scope has ended, so unit_var no longer names it there.
_LOG_ITEM: ContextVar[Optional[int]] = ContextVar("confidence_calibration_item", default=None)


def _redacted_arg(value: Any) -> Any:
    """A log argument as it may be printed: an exception as its TYPE, a
    number (or None) as itself, anything else as ``<type>`` — a string can
    be a criterion name (customer text) or a model's answer."""
    if isinstance(value, BaseException):
        return type(value).__name__
    if value is None or isinstance(value, numbers.Number):
        return value
    return f"<{type(value).__name__}>"


def _redacted(record: logging.LogRecord) -> str:
    """A record's message with every argument redacted (its format string is
    the service's own constant). With no arguments to redact — or a format
    that refuses the redacted ones — only the call site."""
    args = record.args
    if isinstance(record.msg, str) and isinstance(args, tuple) and args:
        try:
            text = record.msg % tuple(_redacted_arg(a) for a in args)
        except Exception:  # noqa: BLE001 — never logging's handleError, which prints the args
            text = f"{record.module}:{record.lineno}"
    else:
        text = f"{record.module}:{record.lineno}"
    if record.exc_info and record.exc_info[0] is not None:
        text += f" [{record.exc_info[0].__name__}]"
    return text


class _RedactedLog(logging.Handler):
    """Prints the service's WARNING-and-above records (what Python's last-
    resort handler would print to stderr) redacted (``_redacted``), prefixed
    with the file being run and, inside a unit, its item."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)

    def emit(self, record: logging.LogRecord) -> None:
        # No exception may leave: logging.Handler.handleError would print the
        # record's message and arguments.
        try:
            where = []
            if _LOG_FILE.get():
                where.append(_LOG_FILE.get())
            item = (llm_usage.unit_var.get() or {}).get("item")
            if item is None:
                item = _LOG_ITEM.get()
            if item is not None:
                where.append(f"item {item}")
            prefix = f"{' '.join(where)}: " if where else ""
            print(f"{prefix}{record.levelname.lower()}: {_redacted(record)}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


@contextlib.contextmanager
def _redacted_logs() -> Iterator[None]:
    """For the run: every log record reaching the root logger is printed by
    ``_RedactedLog`` (so never by the last-resort handler, which prints the
    message); removed afterwards."""
    handler = _RedactedLog()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)


@contextlib.contextmanager
def _file_scope(name: str) -> Iterator[None]:
    token = _LOG_FILE.set(name)
    try:
        yield
    finally:
        _LOG_FILE.reset(token)


def _item_scoped(evaluate):
    """``analysis.scheduler._evaluate`` with ``_LOG_ITEM`` set to the unit's
    item for the whole call — its failure line (``_failed``) included."""

    async def evaluate_in_scope(c, ctx):
        token = _LOG_ITEM.set(ctx.item)
        try:
            return await evaluate(c, ctx)
        finally:
            _LOG_ITEM.reset(token)

    return evaluate_in_scope


@contextlib.contextmanager
def _service_patched() -> Iterator[None]:
    """For the run: the scheduler's ``_evaluate`` item-scoped
    (``_item_scoped``). Afterwards everything a run swaps process-wide is put
    back — the registry (the run's copy, which holds any
    ``--max-unseen-mass``), ``llm.client._send`` / ``call_readout``,
    ``llm.usage.usage_store`` and ``_evaluate`` — so a later run in the same
    process (a direct caller; the CLI is one run per process) starts from the
    service's own, never from an earlier run's cap."""
    registry = use_registry(None)        # read without loading: None stays None
    use_registry(registry)
    saved = [(owner, name, getattr(owner, name)) for owner, name in (
        (llm_client, "_send"), (llm_client, "call_readout"), (llm_usage, "usage_store"),
        (analysis_scheduler, "_evaluate"),
    )]
    analysis_scheduler._evaluate = _item_scoped(analysis_scheduler._evaluate)
    try:
        yield
    finally:
        for owner, name, value in saved:
            setattr(owner, name, value)
        use_registry(registry)


def _skipped(path: pathlib.Path, exc: BaseException) -> None:
    """One file that failed: its basename and the exception TYPE only — a
    validation error or a model error can quote a criterion name."""
    print(f"{path.name}: skipped — {type(exc).__name__}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def _criteria(path: pathlib.Path, names: list[str], passes=()) -> dict[str, list[dict]]:
    """file → [{name, options}] from ``--criteria``. A malformed shape is
    refused by its position and type, never quoted (it can hold a criterion
    name). ``passes`` — ``(label, items → the items that pass sends)`` — are
    the run's passes: every criterion is validated as each one sends it
    BEFORE any model call, and an invalid one stops the run
    (``_invalid_criteria``)."""
    data = json.loads(path.read_text(encoding="utf-8"))

    def norm(items, where: str) -> list[dict]:
        if items is None:
            return []
        if not isinstance(items, list):
            raise SystemExit(f"{path.name}: the criteria of {where} are of type "
                             f"{type(items).__name__}, not a list")
        out = []
        for index, item in enumerate(items):
            if isinstance(item, str):
                out.append({"name": item, "options": {}})
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                options = item.get("options")
                if options is not None and not isinstance(options, dict):
                    raise SystemExit(
                        f"{path.name}: criterion {index} of {where} has options of type "
                        f"{type(options).__name__} — options are an object"
                    )
                out.append({"name": item["name"], "options": dict(options or {})})
            else:
                # Never the item itself: it can hold a criterion name.
                raise SystemExit(
                    f"{path.name}: criterion {index} of {where} is of type "
                    f"{type(item).__name__} — a criterion is a name or {{name, options}}"
                )
        return out

    if isinstance(data, list):
        out = {name: norm(data, "the list") for name in names}
        checked = [("the list", norm(data, "the list"))]
    elif isinstance(data, dict):
        out = {name: norm(data.get(name), name) for name in names}
        checked = [(name, out[name]) for name in names if out[name]]
    else:
        raise SystemExit(f"{path.name}: expected {{file: [criterion, ...]}} or a bare list")
    problems = [p for where, items in checked for p in _invalid_criteria(items, where, passes)]
    if problems:
        raise SystemExit(
            f"{path.name}: {len(problems)} invalid criteri{'on' if len(problems) == 1 else 'a'}, "
            "nothing was run (field path and pydantic error type only — the message can quote "
            "the criterion):\n  " + "\n  ".join(problems)
        )
    return out


@functools.lru_cache(maxsize=1)
def _schema_keys() -> frozenset[str]:
    """Every property name the criterion's schemas declare (``CriterionInput``
    and each type's options model): the field-path segments that are code,
    not input."""
    names: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("properties"), dict):
                names.update(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for model in (CriterionInput, *OPTIONS_MODELS.values()):
        walk(model.model_json_schema())
    return frozenset(names)


def _loc(loc: tuple) -> str:
    """A pydantic error's field path, each segment the schema does not name
    (an unknown key — input) as ``<key>``; the criterion itself as
    ``(criterion)``."""
    parts = [str(p) if isinstance(p, int) or p in _schema_keys() else "<key>" for p in loc]
    return ".".join(parts) or "(criterion)"


def _validation_errors(raw: dict) -> list[str]:
    """``raw`` (a criterion as a pass validates it) → ``"<field path> <error
    type>"`` per pydantic error, or ``[]`` when it is valid — never pydantic's
    message, input or context, which can quote the criterion. An options
    error is reported by its own path: ``CriterionInput`` re-raises it as one
    message (a ``value_error`` on the criterion)."""
    try:
        CriterionInput.model_validate(raw)
        return []
    except ValidationError as exc:
        errors = [(tuple(e["loc"]), e["type"]) for e in exc.errors()]
    except Exception as exc:  # noqa: BLE001 — its type only, never its message
        return [f"(criterion) {type(exc).__name__}"]
    try:
        OPTIONS_MODELS[raw["type"]].model_validate(raw["options"])
    except ValidationError as exc:
        errors = [(("options", *e["loc"]), e["type"]) for e in exc.errors()]
    except Exception:  # noqa: BLE001 — a diagnostic only: keep the criterion's errors
        pass
    return [f"{_loc(loc)} {kind}" for loc, kind in errors]


def _invalid_criteria(items: list[dict], where: str, passes) -> list[str]:
    """One line per invalid criterion of ``items``: its position, the pass
    that refused it (when the run has several) and ``_validation_errors``."""
    out = []
    for index, c in enumerate(items):
        for label, sent in passes:
            errors = _validation_errors(_criterion_dict(sent([c])[0]))
            if errors:
                how = f" ({label})" if label else ""
                out.append(f"criterion {index} of {where}{how}: {'; '.join(errors)}")
                break
    return out


def _labels(path: Optional[str]) -> dict:
    if not path:
        return {}
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{pathlib.Path(path).name}: expected {{file: {{criterion: verdict}}}}")
    return data


def _human_label(labels: dict, file: str, criterion: str, item: int) -> Optional[str]:
    entry = (labels.get(file) or {}).get(criterion)
    if isinstance(entry, dict):
        entry = entry.get(str(item))
    if isinstance(entry, str) and entry.upper() in VERDICTS:
        return entry.upper()
    return None


def _criterion_dict(c: dict) -> dict:
    """A ``{name, options}`` as the run sends it: an ``llm`` criterion, ``boxes`` off."""
    return {"name": c["name"], "type": "llm", "options": {**c["options"], "boxes": False}}


def _criterion_inputs(items: list[dict]) -> list[CriterionInput]:
    return [CriterionInput.model_validate(_criterion_dict(c)) for c in items]


# ---------------------------------------------------------------------------
# The two specs: production's, and the deliberate copy
# ---------------------------------------------------------------------------


def _specs(args) -> tuple[ModelSpec, ModelSpec]:
    """``(fast, deliberate)`` registered in a COPY of the registry."""
    registry = get_registry()
    try:
        spec = registry.check_selectable(args.model) if args.model else registry.default
    except ValueError as exc:
        raise SystemExit(f"--model: {exc}")
    # The fast pass: the entry as configured, but with this process's own
    # limit (production's slots are the container's, not ours).
    fast = dataclasses.replace(
        spec, max_concurrent=max(args.concurrency, spec.confidence.slots),
    )
    reasoning = dict(spec.reasoning)
    if reasoning.get("style") == "chat_template_kwargs":
        reasoning["value"] = args.deliberate_reasoning
    else:
        print(f"note: {spec.id} has no reasoning variable (style "
              f"{reasoning.get('style')!r}); the deliberate pass differs only in budget "
              "and time", file=sys.stderr)
    deliberate = dataclasses.replace(
        spec,
        id=f"{spec.id}@deliberate",
        reasoning=reasoning,
        max_tokens={**spec.max_tokens, "score": args.deliberate_max_tokens},
        timeout_s=float(args.deliberate_timeout),
        max_concurrent=args.concurrency,
        confidence=ConfidenceConfig(),
    )
    models = {**registry.models, fast.id: fast, deliberate.id: deliberate}
    use_registry(Registry(models, registry.default_id, path=registry.path))
    return fast, deliberate


class _NoStore:
    """llm_calls rows are production's accounting; the harness writes none."""

    async def record(self, row: dict) -> bool:
        return True


class _Meter:
    """Wraps ``llm.client._send``: seconds and response bytes per model id."""

    def __init__(self, send):
        self._send = send
        self.calls: dict[str, list[tuple[float, int, bool]]] = {}

    async def __call__(self, prompt: dict) -> dict:
        spec = llm_client._target.get()
        t0 = time.monotonic()
        data = await self._send(prompt)
        size = len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        has_lp = any(isinstance(c, dict) and c.get("logprobs")
                     for c in (data.get("choices") or []))
        self.calls.setdefault(spec.id if spec else "?", []).append(
            (time.monotonic() - t0, size, has_lp))
        return data

    def summary(self) -> dict[str, dict]:
        out = {}
        for model_id, rows in self.calls.items():
            secs = [r[0] for r in rows]
            sizes = [r[1] for r in rows]
            out[model_id] = {
                "calls": len(rows),
                "seconds_mean": round(statistics.fmean(secs), 2),
                "seconds_p50": round(statistics.median(secs), 2),
                "response_bytes_mean": int(statistics.fmean(sizes)),
                "with_logprobs": sum(1 for r in rows if r[2]),
            }
        return out


# ---------------------------------------------------------------------------
# Running one file
# ---------------------------------------------------------------------------


def _units(result: dict) -> dict[tuple[str, int], dict]:
    """(criterion, item) → the item entry, for every ok unit."""
    out = {}
    for name, entry in result["assessment"]["per_criterion_scores"].items():
        for unit in entry.get("items") or []:
            if unit.get("status") == "ok" and unit.get("item") is not None:
                out[(name, unit["item"])] = unit
    return out


def _majority(verdicts: list[str]) -> Optional[str]:
    if not verdicts:
        return None
    counts = Counter(verdicts)
    best = max(counts.values())
    return next(v for v in verdicts if counts[v] == best)  # ties: the first run's


async def _run_file(path: pathlib.Path, criteria: list[CriterionInput], fast: ModelSpec,
                    deliberate: ModelSpec, args, labels: dict) -> list[dict]:
    raw = path.read_bytes()
    doc = analysis.load_document_bytes(raw, path.name, None, keep_source=True)
    t0 = time.monotonic()
    fast_result = await analysis.analyze_document(doc, criteria, default_model=fast.id)
    fast_seconds = time.monotonic() - t0
    slow_units: list[dict] = []
    for _ in range(args.samples):
        slow = await analysis.analyze_document(doc, criteria, default_model=deliberate.id)
        slow_units.append(_units(slow))

    records = []
    for (name, item), unit in _units(fast_result).items():
        block = (unit.get("detail") or {}).get("confidence") or {}
        slow_verdicts = [u[(name, item)]["verdict"] for u in slow_units if (name, item) in u]
        deliberate_label = _majority(slow_verdicts)
        human = _human_label(labels, path.name, name, item)
        label = human or deliberate_label
        samples = block.get("samples") or {}
        records.append({
            "file": path.name,
            "item": item,
            "page": unit.get("page"),
            "criterion": name,
            "fast": {"score": unit["score"], "verdict": unit["verdict"],
                     "confidence": unit["confidence"], "reason": unit.get("reason")},
            "deliberate_verdicts": slow_verdicts,
            "deliberate_label": deliberate_label,
            "human_label": human,
            "label": label,
            "label_source": "human" if human else ("deliberate" if deliberate_label else None),
            "correct": (unit["verdict"] == label) if label else None,
            "source": block.get("source"),
            "signals": {
                "stated": (block["stated"] / 100.0) if block.get("stated") is not None else None,
                "verdict_probability": block.get("verdict_probability"),
                "certainty": block.get("certainty"),
                "agreement": samples.get("agreement"),
            },
            "coverage": block.get("coverage"),
        })
    mark = sum(1 for r in records if r["correct"])
    print(f"{path.name}: {len(records)} unit(s), fast {fast_seconds:.1f}s, "
          f"{mark}/{sum(1 for r in records if r['correct'] is not None)} agree with the label")
    return records


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _auroc(xs: list[float], ys: list[bool]) -> Optional[float]:
    """P(x of a right answer > x of a wrong one), ties counted half."""
    pos = sum(1 for y in ys if y)
    neg = len(ys) - pos
    if not pos or not neg:
        return None
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    rank_sum = sum(r for r, y in zip(ranks, ys) if y)
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg)


def _bin(x: float) -> int:
    return min(BINS - 1, max(0, int(x * BINS)))


def _metrics(xs: list[float], ys: list[bool]) -> dict[str, Any]:
    n = len(xs)
    if not n:
        return {"n": 0}
    correct = [1.0 if y else 0.0 for y in ys]
    bins: dict[int, list[int]] = {}
    for i, x in enumerate(xs):
        bins.setdefault(_bin(x), []).append(i)
    ece = sum(
        len(idx) / n * abs(statistics.fmean(correct[i] for i in idx)
                           - statistics.fmean(xs[i] for i in idx))
        for idx in bins.values()
    )
    auroc = _auroc(xs, ys)
    return {
        "n": n,
        "accuracy": round(statistics.fmean(correct), 4),
        "auroc": round(auroc, 4) if auroc is not None else None,
        "ece": round(ece, 4),
        "brier": round(statistics.fmean((x - c) ** 2 for x, c in zip(xs, correct)), 4),
        "mean_signal": round(statistics.fmean(xs), 4),
        "histogram": [len(bins.get(b, [])) for b in range(BINS)],
    }


def _summarise(records: list[dict], fast: ModelSpec, meter: _Meter, elapsed: float) -> dict:
    labelled = [r for r in records if r["correct"] is not None]
    per_signal = {}
    for signal in SIGNALS:
        rows = [r for r in labelled if r["signals"][signal] is not None]
        per_signal[signal] = _metrics([float(r["signals"][signal]) for r in rows],
                                      [bool(r["correct"]) for r in rows])
    candidates = [s for s in SIGNALS
                  if per_signal[s].get("auroc") is not None
                  and s in _produced(fast.confidence.method)]
    best = max(candidates, key=lambda s: per_signal[s]["auroc"]) if candidates else None
    fit = None
    if best is not None:
        rows = [r for r in labelled if r["signals"][best] is not None]
        points = llm_confidence.fit_isotonic(
            [float(r["signals"][best]) for r in rows],
            [100.0 if r["correct"] else 0.0 for r in rows],
        )
        sources = {r["label_source"] for r in rows}
        fit = {
            "signal": best,
            "points": points,
            "n": len(rows),
            "fitted_on": dt.date.today().isoformat(),
            "ground_truth": "mixed" if len(sources) > 1 else next(iter(sources)),
        }
    return {
        "model": fast.id,
        "method": fast.confidence.method,
        "units": len(records),
        "labelled": len(labelled),
        "label_sources": dict(Counter(r["label_source"] for r in labelled)),
        "sources": dict(Counter(r["source"] for r in records)),
        "signals": per_signal,
        "best_signal": best,
        "beats_stated": (
            best is not None and best != "stated"
            and per_signal["stated"].get("auroc") is not None
            and per_signal[best]["auroc"] > per_signal["stated"]["auroc"]
        ),
        "calibration": fit,
        "calls": meter.summary(),
        "elapsed_seconds": round(elapsed, 1),
    }


def _produced(method: str) -> tuple[str, ...]:
    from llm.models import SIGNALS_BY_METHOD

    return SIGNALS_BY_METHOD.get(method, ("stated",))


def _fmt(value, spec: str) -> str:
    return "n/a" if value is None else format(value, spec)


def _print_summary(summary: dict) -> None:
    header = f"{'signal':<22}{'n':>6}{'acc':>8}{'auroc':>8}{'ece':>8}{'brier':>8}  histogram (0..1)"
    print()
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    for signal, row in summary["signals"].items():
        if not row.get("n"):
            print(f"{signal:<22}{0:>6}")
            continue
        hist = " ".join(str(c) for c in row["histogram"])
        print(f"{signal:<22}{row['n']:>6}{_fmt(row['accuracy'], '.3f'):>8}"
              f"{_fmt(row['auroc'], '.3f'):>8}{_fmt(row['ece'], '.3f'):>8}"
              f"{_fmt(row['brier'], '.3f'):>8}  {hist}")
    print("=" * len(header))
    print(f"units {summary['units']}, labelled {summary['labelled']} "
          f"({summary['label_sources']}), sources {summary['sources']}, "
          f"{summary['elapsed_seconds']}s")
    for model_id, row in summary["calls"].items():
        print(f"  {model_id}: {row['calls']} calls, p50 {row['seconds_p50']}s, "
              f"mean {row['seconds_mean']}s, {row['response_bytes_mean']} bytes/response, "
              f"{row['with_logprobs']} with logprobs")
    fit = summary["calibration"]
    if fit is None:
        print("\nNo calibration: no signal had both right and wrong answers to rank.")
        return
    if summary["beats_stated"]:
        verdict = f"{fit['signal']} beats stated on AUROC — the block below is worth pasting"
    elif fit["signal"] == "stated":
        verdict = ("stated ranks best: the measured signals add nothing here; a stated "
                   "calibration only corrects the level")
    else:
        verdict = (f"{fit['signal']} does NOT beat stated on AUROC — keep the stated "
                   "headline; the block is printed for the record")
    print(f"\n{verdict}. Under the entry in models.yaml (shadow: leave headline: stated "
          "until you decide to flip it):\n")
    points = ", ".join(f"[{x}, {y}]" for x, y in fit["points"])
    print("    confidence:")
    print(f"      method: {summary['method']}")
    print("      calibration:")
    print(f"        signal: {fit['signal']}")
    print(f"        points: [{points}]")
    print(f"        n: {fit['n']}")
    print(f"        fitted_on: \"{fit['fitted_on']}\"")
    print(f"        ground_truth: {fit['ground_truth']}")


def _export(path: str, records: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["file", "item", "page", "criterion", "fast_verdict", "fast_score",
                         "fast_reason", "deliberate_label", "expected"])
        for r in records:
            writer.writerow([r["file"], r["item"], r["page"], r["criterion"],
                             r["fast"]["verdict"], r["fast"]["score"], r["fast"]["reason"],
                             r["deliberate_label"] or "", ""])
    print(f"wrote {path} — fill in `expected`, then pass it back as --labels JSON")


# ---------------------------------------------------------------------------
# --mode fast: the readout's temperature and adaptive's escalation curve
# ---------------------------------------------------------------------------


def _fast_specs(args) -> tuple[ModelSpec, ModelSpec]:
    """``(readout model, escalation model)`` registered in a COPY of the
    registry, each with this process's own limit (production's slots are the
    container's). The escalation model is ``--escalation-model``, else the
    registry's (``CLASSIFIER_ESCALATION_MODEL``, else the default).
    ``--max-unseen-mass`` replaces the readout model's ``fast.max_unseen_mass``
    in its copy — for this run only; ``models.yaml`` is never edited."""
    registry = get_registry()
    try:
        spec = registry.check_selectable(args.model) if args.model else registry.default
    except ValueError as exc:
        raise SystemExit(f"--model: {exc}")
    if spec.fast is None:
        raise SystemExit(
            f"--mode fast: model {spec.id!r} has no fast block in models.yaml "
            f"(fast-capable: {registry.fast_ids()}); pass --model"
        )
    try:
        escalation = registry.check_selectable(args.escalation_model or registry.escalation_id)
    except ValueError as exc:
        raise SystemExit(f"--escalation-model: {exc}")
    readout_block = spec.fast
    cap = getattr(args, "max_unseen_mass", None)
    if cap is not None:
        readout_block = spec.fast.model_copy(update={"max_unseen_mass": float(cap)})
    fast = dataclasses.replace(spec, max_concurrent=max(args.concurrency, spec.confidence.slots),
                               fast=readout_block)
    reasoned = fast if escalation.id == spec.id else dataclasses.replace(
        escalation, max_concurrent=max(args.concurrency, escalation.confidence.slots),
    )
    models = {**registry.models, fast.id: fast, reasoned.id: reasoned}
    use_registry(Registry(models, registry.default_id, path=registry.path, escalation=reasoned.id))
    return fast, reasoned


class _UnitMeter(_Meter):
    """``_Meter``, plus the request seconds per (criterion, item) and pass
    (``phase``: "fast" | "reasoned", set by the caller around each pass) —
    the unit is the one ``analysis.scheduler`` scoped the call to."""

    def __init__(self, send):
        super().__init__(send)
        self.phase = "fast"
        self.unit_seconds: dict[tuple[str, int, str], float] = {}

    async def __call__(self, prompt: dict) -> dict:
        unit = llm_usage.unit_var.get() or {}
        t0 = time.monotonic()
        try:
            return await super().__call__(prompt)
        finally:
            key = (unit.get("criterion"), unit.get("item"), self.phase)
            self.unit_seconds[key] = self.unit_seconds.get(key, 0.0) + time.monotonic() - t0


class _ReadoutCapture:
    """Wraps ``llm.client.call_readout``: each unit's raw readout (an
    ``OptionReadout``), or the ``ReadoutIncomplete`` it raised, by
    (criterion, item)."""

    def __init__(self, call):
        self._call = call
        self.seen: dict[tuple[str, int], Any] = {}

    async def __call__(self, *args, **kwargs):
        unit = llm_usage.unit_var.get() or {}
        key = (unit.get("criterion"), unit.get("item"))
        try:
            readout = await self._call(*args, **kwargs)
        except llm_client.ReadoutIncomplete as exc:
            self.seen[key] = exc
            raise
        self.seen[key] = readout
        return readout


def _all_units(result: dict) -> dict[tuple[str, int], dict]:
    """(criterion, item) → the item entry, whatever its status."""
    out = {}
    for name, entry in result["assessment"]["per_criterion_scores"].items():
        for unit in entry.get("items") or []:
            if unit.get("item") is not None:
                out[(name, unit["item"])] = unit
    return out


def _fast_items(items: list[dict], mode: Optional[str]) -> list[dict]:
    """The ``{name, options}`` one pass sends: their own options without
    ``model`` / ``mode`` / ``escalate_below`` (each pass sets the model and
    the mode), ``mode`` set when given."""
    out = []
    for c in items:
        options = {k: v for k, v in c["options"].items()
                   if k not in ("model", "mode", "escalate_below")}
        if mode is not None:
            options["mode"] = mode
        out.append({"name": c["name"], "options": options})
    return out


def _fast_criteria(items: list[dict], mode: Optional[str]) -> list[CriterionInput]:
    """The criteria for one pass (``_fast_items``), ``boxes`` off."""
    return _criterion_inputs(_fast_items(items, mode))


# --mode fast's two passes, as _criteria validates them before any model call.
FAST_PASSES = (
    ("as the fast readout", lambda items: _fast_items(items, "fast")),
    ("as the escalation's reasoned call", lambda items: _fast_items(items, None)),
)


def _bands(logprobs: dict[str, float], temperature: float) -> dict[str, float]:
    """The verdict bands' probabilities of a readout under ``temperature``
    (``p ∝ exp(logprob / T)`` over the digits it saw — the scaling
    ``llm.confidence.rate_readout`` applies), unrounded for the log loss."""
    probs = softmax_temperature(logprobs, temperature)
    bands = dict.fromkeys(VERDICTS, 0.0)
    for digit in FAST_DIGITS:
        bands[verdict_from_score(int(digit) + FAST_SCORE_OFFSET, DEFAULT_RATING_PASS)] += probs.get(digit, 0.0)
    return bands


def _rate(row: dict, temperature: float) -> dict:
    """``{verdict, confidence}`` of a recorded readout under ``temperature`` —
    ``llm.confidence.rate_readout``, so it is what production would report
    with that calibration fitted."""
    readout = types.SimpleNamespace(
        logprobs=row["logprobs"], probs={}, coverage=row["coverage"],
        unseen_bound=row.get("unseen_bound") or 0.0,
    )
    rated = llm_confidence.rate_readout(readout, DEFAULT_RATING_PASS, types.SimpleNamespace(temperature=temperature))
    return {"verdict": rated["verdict"], "confidence": rated["confidence"]}


def _log_loss(rows: list[dict], temperature: float) -> float:
    """Mean −log P(the labelled verdict's band) under ``temperature``."""
    return statistics.fmean(
        -math.log(max(LOG_LOSS_FLOOR, _bands(r["logprobs"], temperature)[r["label"]]))
        for r in rows
    )


def _fit_temperature(rows: list[dict]) -> Optional[dict]:
    """The ``TEMPERATURE_GRID`` value with the least log loss on ``rows``
    (labelled, complete readouts); a tie goes to the one nearest 1. None
    without rows."""
    if not rows:
        return None
    losses = {t: _log_loss(rows, t) for t in TEMPERATURE_GRID}
    best = min(TEMPERATURE_GRID, key=lambda t: (round(losses[t], 12), abs(math.log(t))))
    return {"temperature": best, "log_loss": round(losses[best], 4),
            "log_loss_raw": round(_log_loss(rows, 1.0), 4), "n": len(rows)}


async def _run_file_fast(path: pathlib.Path, items: list[dict], fast: ModelSpec,
                         reasoned: ModelSpec, labels: dict, meter: _UnitMeter,
                         capture: _ReadoutCapture) -> list[dict]:
    raw = path.read_bytes()
    doc = analysis.load_document_bytes(raw, path.name, None, keep_source=True)
    # Both are keyed by (criterion, item), and item indices restart at 0 in
    # every file: cleared per file, or a criterion name shared by several
    # files would carry the earlier files' readouts and seconds.
    capture.seen.clear()
    meter.unit_seconds.clear()
    meter.phase = "fast"
    fast_result = await analysis.analyze_document(
        doc, _fast_criteria(items, "fast"), default_model=fast.id)
    readouts = dict(capture.seen)
    meter.phase = "reasoned"
    reasoned_units = _units(await analysis.analyze_document(
        doc, _fast_criteria(items, None), default_model=reasoned.id))

    records = []
    for (name, item), unit in _all_units(fast_result).items():
        label = _human_label(labels, path.name, name, item)
        seen = readouts.get((name, item))
        complete = isinstance(seen, OptionReadout)
        # A refused (incomplete / capped) readout that was read keeps its
        # probabilities as a complete one does: `unseen_bound`'s distribution
        # is what fast.max_unseen_mass is set from.
        readout = seen if complete else getattr(seen, "readout", None)
        answer = reasoned_units.get((name, item))
        records.append({
            "file": path.name,
            "item": item,
            "page": unit.get("page"),
            "criterion": name,
            "label": label,
            "readout": ("ok" if complete else "cap" if isinstance(seen, llm_client.ReadoutCapped)
                        else "incomplete" if seen is not None else "error"),
            "logprobs": dict(readout.logprobs) if readout is not None else None,
            "coverage": round(float(readout.coverage), 4) if readout is not None else None,
            "unseen_bound": round(float(readout.unseen_bound), 6) if readout is not None else None,
            "fast": ({"verdict": unit["verdict"], "confidence": unit["confidence"]}
                     if unit.get("status") == "ok" else None),
            "fast_seconds": round(meter.unit_seconds.get((name, item, "fast"), 0.0), 4),
            "reasoned": ({"verdict": answer["verdict"], "confidence": answer["confidence"]}
                         if answer is not None else None),
            "reasoned_seconds": round(meter.unit_seconds.get((name, item, "reasoned"), 0.0), 4),
        })
    labelled = [r for r in records if r["label"]]
    print(f"{path.name}: {len(records)} unit(s), {len(labelled)} labelled, "
          f"{sum(1 for r in labelled if r['readout'] != 'ok')} unreadable readout(s)")
    return records


def _curve(rows: list[dict], temperature: float) -> list[dict]:
    """The escalation curve over ``rows`` (labelled): per threshold, the
    escalation rate, adaptive's accuracy and model-seconds per unit, with
    the readout calibrated at ``temperature`` — what production's
    ``analysis.llm_eval._adaptive`` would do with each unit: a readout at or
    over the threshold stands; an unsure or unreadable (incomplete / capped)
    one escalates, and a failed escalation keeps a complete readout's
    answer; a readout whose own request failed, or a unit that failed before
    it (``readout`` "error"), is NOT escalated — the unit errors, so it
    counts wrong. Every row is in the denominator, as in the reasoned
    baseline's ``accuracy_all``."""
    return [_curve_point(rows, temperature, threshold) for threshold in CURVE_THRESHOLDS]


def _curve_point(rows: list[dict], temperature: float, threshold: int) -> dict:
    """One row of ``_curve``, at any threshold."""
    escalated = correct = 0
    seconds = 0.0
    for r in rows:
        seconds += r["fast_seconds"]
        if r["readout"] == "error":
            continue
        rated = _rate(r, temperature) if r["readout"] == "ok" else None
        if rated is not None and rated["confidence"] >= threshold:
            correct += rated["verdict"] == r["label"]
            continue
        escalated += 1
        seconds += r["reasoned_seconds"]
        if r["reasoned"] is not None:
            correct += r["reasoned"]["verdict"] == r["label"]
        elif rated is not None:
            # A failed escalation keeps a complete readout's answer.
            correct += rated["verdict"] == r["label"]
    n = len(rows)
    return {
        "threshold": threshold,
        "escalation_rate": round(escalated / n, 4) if n else None,
        "accuracy": round(correct / n, 4) if n else None,
        "model_seconds_per_item": round(seconds / n, 4) if n else None,
    }


def _accuracy_all(right: list[bool], labelled: list[dict]) -> Optional[float]:
    """The share of EVERY labelled unit answered right — a unit with no
    answer (an unreadable readout in mode fast, a failed reasoned call)
    counts wrong — so the rows and the curve compare like for like."""
    return round(sum(right) / len(labelled), 4) if labelled else None


def _temperature(args, fast: ModelSpec, complete: list[dict]) -> tuple[float, str, Optional[dict]]:
    """``(temperature, temperature_source, fit)``: ``--temperature T`` → T,
    ``given``; ``--no-fit`` → the readout model's ``fast.calibration.rating``
    (``configured``), else 1.0 (``identity``); neither → the fit on
    ``complete`` (``fitted``), else 1.0 (``identity``: nothing to fit).
    ``fit`` is None unless fitted here."""
    given = getattr(args, "temperature", None)
    if given is not None:
        return float(given), "given", None
    if getattr(args, "no_fit", False):
        configured = fast.fast.calibration_for(RATING)
        if configured is not None:
            return float(configured.temperature), "configured", None
        return 1.0, "identity", None
    fit = _fit_temperature(complete)
    return (fit["temperature"], "fitted", fit) if fit else (1.0, "identity", None)


def _block_calibration(source: str, temperature: float, fit: Optional[dict], fast: ModelSpec,
                       args) -> Optional[dict]:
    """The printed block's ``calibration.rating``: a fit's (with its ``n`` and
    today), a given temperature alone (its ``n`` / ``fitted_on`` are the run
    that fitted it), the entry's own as configured — or None: ``identity``,
    the raw readout (``calibration: {}``)."""
    if source == "fitted":
        return {"temperature": temperature, "n": fit["n"],
                "fitted_on": dt.date.today().isoformat(), "ground_truth": args.ground_truth}
    if source == "given":
        return {"temperature": temperature}
    if source == "configured":
        return fast.fast.calibration_for(RATING).model_dump(exclude_defaults=True)
    return None


def _checked_threshold(args, fast: ModelSpec) -> tuple[Optional[int], Optional[str]]:
    """``(threshold, source)`` a fixed-temperature run checks:
    ``--escalate-below N`` (``given`` — the tune run's suggestion; refused
    without a fixed temperature by ``_check_fast_args``), else under
    ``--no-fit`` the readout model's own ``fast.escalate_below.rating``
    (``configured``); else ``(None, None)`` — nothing checked, no key."""
    given = getattr(args, "escalate_below", None)
    if given is not None:
        return given, "given"
    if getattr(args, "no_fit", False):
        configured = fast.fast.escalate_below_for(RATING)
        if configured is not None:
            return configured, "configured"
    return None, None


def _threshold_check(rows: list[dict], temperature: float, threshold: int, source: str,
                     baseline: Optional[float], max_accuracy_loss: float) -> dict:
    """``checked_escalate_below``: the curve's row at ``threshold``
    (``_curve_point`` over ``rows``, the labelled units, at ``temperature``
    — on the 50..95 grid or not) and its verdict: PASS iff that accuracy is
    at least ``floor`` = the reasoned ``acc/all`` (``baseline``) minus
    ``max_accuracy_loss``. ``baseline`` None (no reasoned answer) or no
    labelled unit → floor / verdict None: nothing to compare."""
    point = _curve_point(rows, temperature, threshold)
    floor = round(baseline - max_accuracy_loss, FLOOR_DIGITS) if baseline is not None else None
    verdict = None
    if point["accuracy"] is not None and floor is not None:
        verdict = "PASS" if point["accuracy"] >= floor else "FAIL"
    return {
        "threshold": threshold,
        "source": source,
        "escalation_rate": point["escalation_rate"],
        "accuracy": point["accuracy"],
        "model_seconds_per_item": point["model_seconds_per_item"],
        "reasoned_accuracy_all": baseline,
        "floor": floor,
        "verdict": verdict,
    }


def _summarise_fast(records: list[dict], fast: ModelSpec, reasoned: ModelSpec, args,
                    meter: _UnitMeter, elapsed: float) -> dict:
    """Each row's metrics are over the units it answered (``n``; AUROC / ECE /
    Brier need its confidence), plus ``accuracy_all`` over every labelled
    unit. The curve's accuracy is over every labelled unit too, so the
    suggested threshold is compared with the reasoned ``accuracy_all``. The
    calibrated row, the curve and the block are at ``_temperature``'s; there
    is no block without a complete labelled readout. A fixed-temperature run
    with a threshold to check (``_checked_threshold``: ``--escalate-below``,
    else ``--no-fit``'s entry's) adds ``checked_escalate_below``
    (``_threshold_check``) — a fitted run never has it."""
    labelled = [r for r in records if r["label"]]
    complete = [r for r in labelled if r["readout"] == "ok"]
    temperature, source, fit = _temperature(args, fast, complete)
    rows = {}
    for row_name, t in (("fast_raw", 1.0), ("fast_calibrated", temperature)):
        rated = [(_rate(r, t), r) for r in complete]
        right = [x["verdict"] == r["label"] for x, r in rated]
        rows[row_name] = {
            **_metrics([x["confidence"] / 100.0 for x, _ in rated], right),
            "accuracy_all": _accuracy_all(right, labelled),
            "temperature": t,
            "seconds_mean": (round(statistics.fmean(r["fast_seconds"] for r in complete), 4)
                             if complete else None),
        }
    answered = [r for r in labelled if r["reasoned"] is not None]
    right = [r["reasoned"]["verdict"] == r["label"] for r in answered]
    rows["reasoned"] = {
        **_metrics([r["reasoned"]["confidence"] / 100.0 for r in answered], right),
        "accuracy_all": _accuracy_all(right, labelled),
        "model": reasoned.id,
        "seconds_mean": (round(statistics.fmean(r["reasoned_seconds"] for r in answered), 4)
                         if answered else None),
    }
    curve = _curve(labelled, temperature)
    baseline = rows["reasoned"]["accuracy_all"]
    suggested = None
    if curve and baseline is not None:
        # The same floor as checked_escalate_below's (FLOOR_DIGITS), so a
        # threshold whose check would PASS is never skipped on float noise.
        floor = round(baseline - args.max_accuracy_loss, FLOOR_DIGITS)
        within = [c for c in curve if c["accuracy"] is not None and c["accuracy"] >= floor]
        suggested = within[0]["threshold"] if within else curve[-1]["threshold"]
    cap_given = getattr(args, "max_unseen_mass", None) is not None
    block = None
    # No block without a complete labelled readout: nothing was rated, so
    # every curve row is the same and the "suggested" threshold is just the
    # lowest. (The default mode has nothing fitted then either.)
    if complete:
        calibration = _block_calibration(source, temperature, fit, fast, args)
        block = {
            "calibration": {RATING: calibration} if calibration else {},
            "escalate_below": {RATING: suggested} if suggested is not None else {},
        }
        if cap_given:
            # The curve was measured under this cap: it goes with the threshold.
            block["max_unseen_mass"] = fast.fast.max_unseen_mass
    summary = {
        "mode": "fast",
        "model": fast.id,
        "escalation_model": reasoned.id,
        "units": len(records),
        "labelled": len(labelled),
        "unreadable": dict(Counter(r["readout"] for r in labelled if r["readout"] != "ok")),
        "reasoned_failed": len(labelled) - len(answered),
        "max_unseen_mass": fast.fast.max_unseen_mass,
        "max_unseen_mass_source": "given" if cap_given else "configured",
        "temperature_fit": fit,
        "temperature_source": source,
        "rows": rows,
        "curve": curve,
        "max_accuracy_loss": args.max_accuracy_loss,
        "suggested_escalate_below": suggested,
    }
    threshold, threshold_source = _checked_threshold(args, fast)
    if threshold is not None:
        # The holdout run's answer: the tune run's threshold (or the entry's)
        # read on this run's curve, PASS / FAIL against the reasoned acc/all
        # — no reasoned answer at all is no baseline, not a 0.0 one.
        summary["checked_escalate_below"] = _threshold_check(
            labelled, temperature, threshold, threshold_source,
            baseline if answered else None, args.max_accuracy_loss)
    summary.update({
        "fast_block": block,
        "calls": meter.summary(),
        "elapsed_seconds": round(elapsed, 1),
    })
    return summary


def _print_fast_summary(summary: dict) -> None:
    header = (f"{'answer':<26}{'n':>6}{'acc':>8}{'acc/all':>9}{'auroc':>8}{'ece':>8}"
              f"{'brier':>8}{'s/unit':>9}")
    print()
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    names = {
        "fast_raw": "fast readout (raw)",
        "fast_calibrated": f"fast readout (T={summary['rows']['fast_calibrated']['temperature']})",
        "reasoned": f"reasoned ({summary['escalation_model']})",
    }
    for key, title in names.items():
        row = summary["rows"][key]
        if not row.get("n"):
            print(f"{title:<26}{0:>6}{_fmt(None, ''):>8}"
                  f"{_fmt(row.get('accuracy_all'), '.3f'):>9}")
            continue
        print(f"{title:<26}{row['n']:>6}{_fmt(row['accuracy'], '.3f'):>8}"
              f"{_fmt(row['accuracy_all'], '.3f'):>9}"
              f"{_fmt(row['auroc'], '.3f'):>8}{_fmt(row['ece'], '.3f'):>8}"
              f"{_fmt(row['brier'], '.3f'):>8}{_fmt(row['seconds_mean'], '.2f'):>9}")
    print("=" * len(header))
    print(f"n / acc / auroc / ece / brier: the units each answer answered; acc/all: all "
          f"{summary['labelled']} labelled units, an unanswered one counted wrong (as the "
          "curve below)")
    print(f"units {summary['units']}, labelled {summary['labelled']}, unreadable readouts "
          f"{summary['unreadable'] or 0} (adaptive escalates incomplete / cap; error: the "
          f"readout's request failed — the unit errors), failed reasoned calls "
          f"{summary['reasoned_failed']}, {summary['elapsed_seconds']}s")
    fit = summary["temperature_fit"]
    block = summary["fast_block"]
    if block is None:
        print("\nNo calibration: no labelled unit had a complete readout.")
        _print_threshold_check(summary)
        return
    if fit is not None:
        print(f"temperature {fit['temperature']}: log loss {fit['log_loss']} "
              f"(raw {fit['log_loss_raw']}) on {fit['n']} readouts")
    else:
        print(f"temperature {summary['rows']['fast_calibrated']['temperature']}: "
              f"{TEMPERATURE_SOURCES[summary['temperature_source']]}, not fitted on this run")
    print("\nEscalation curve (the calibrated readout's confidence under the threshold — or "
          "an incomplete / capped readout — escalates; accuracy over all labelled units):")
    print(f"  {'below':>5}  {'escalated':>9}  {'accuracy':>8}  {'model-s/item':>12}")
    for c in summary["curve"]:
        print(f"  {c['threshold']:>5}  {_fmt(c['escalation_rate'], '.1%'):>9}  "
              f"{_fmt(c['accuracy'], '.3f'):>8}  {_fmt(c['model_seconds_per_item'], '.2f'):>12}")
    suggested = summary["suggested_escalate_below"]
    baseline = summary["rows"]["reasoned"].get("accuracy_all")
    if suggested is not None:
        print(f"\nsuggested escalate_below: {suggested} (the lowest threshold within "
              f"{summary['max_accuracy_loss']} of the reasoned acc/all {baseline})")
    if summary["temperature_source"] == "fitted":
        print(f"\nMerge under the {summary['model']} entry's `fast:` block in models.yaml "
              "(then `docker restart classifier`):\n")
    else:
        # A fixed temperature is the holdout run: its threshold was picked on
        # this run's data, so pasting the block would refit on holdout.
        cap_source = ("--max-unseen-mass" if summary["max_unseen_mass_source"] == "given"
                      else "the entry's")
        print(f"\nHoldout check — compare with the tune run's block; do NOT paste this one (its "
              f"escalate_below was chosen on this run's data: pasting it refits on holdout). "
              f"Measured at T={summary['rows']['fast_calibrated']['temperature']} under "
              f"max_unseen_mass {summary['max_unseen_mass']} ({cap_source}) — the tune run's "
              "cap must be the same:\n")
    cal = block["calibration"].get(RATING)
    if cal is None:
        print("      calibration: {}")
    else:
        fields = ", ".join(f'{k}: "{v}"' if k == "fitted_on" else f"{k}: {v}"
                           for k, v in cal.items())
        print("      calibration:")
        print(f"        {RATING}: {{{fields}}}")
    if block["escalate_below"]:
        print(f"      escalate_below: {{{RATING}: "
              f"{block['escalate_below'][RATING]}}}")
    if "max_unseen_mass" in block:
        print(f"      max_unseen_mass: {block['max_unseen_mass']}")
    _print_threshold_check(summary)


def _print_threshold_check(summary: dict) -> None:
    """A fixed-temperature run's summary's last line (``run_fast`` prints
    only ``wrote <out>`` after it, with ``--out``): PASS / FAIL at the
    threshold it checks (``checked_escalate_below``), or no verdict and why;
    a ``--temperature`` run without ``--escalate-below`` says how to get one.
    A fitted run prints nothing here."""
    check = summary.get("checked_escalate_below")
    if check is None:
        if summary["temperature_source"] == "given":
            print("\nNo PASS / FAIL: pass --escalate-below <the tune run's suggested "
                  "escalate_below> to check it.")
        return
    where = f"at escalate_below {check['threshold']} ({ESCALATE_BELOW_SOURCES[check['source']]})"
    if check["verdict"] is not None:
        result = (f"accuracy {check['accuracy']} vs reasoned {check['reasoned_accuracy_all']} - "
                  f"{summary['max_accuracy_loss']} = {check['floor']} -> {check['verdict']}")
    else:
        why = ("no labelled unit" if check["accuracy"] is None
               else "no reasoned answer to compare with")
        result = f"accuracy {_fmt(check['accuracy'], '')} -> no verdict ({why})"
    print(f"\n{where}: {result}; escalated {_fmt(check['escalation_rate'], '.1%')}, "
          f"{_fmt(check['model_seconds_per_item'], '.2f')} model-s/item")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _temperature_problem(value: Any) -> Optional[str]:
    """Why ``--temperature`` is refused, or None: it must be a finite number
    in [TEMPERATURE_GIVEN_MIN, TEMPERATURE_GIVEN_MAX] (an infinite or
    subnormal one would fail ``softmax_temperature`` only after every model
    call)."""
    if (_number(value) and math.isfinite(value)
            and TEMPERATURE_GIVEN_MIN <= value <= TEMPERATURE_GIVEN_MAX):
        return None
    return (f"--temperature must be a finite number in [{TEMPERATURE_GIVEN_MIN}, "
            f"{TEMPERATURE_GIVEN_MAX}], got {value}")


def _cap_problem(value: Any) -> Optional[str]:
    """Why ``--max-unseen-mass`` is refused, or None: in (0, 1], as
    ``fast.max_unseen_mass`` (NaN and infinity fail the comparison)."""
    if _number(value) and 0 < value <= 1:
        return None
    return f"--max-unseen-mass must be in (0, 1], got {value}"


def _escalate_below_problem(value: Any, fixed: bool) -> Optional[str]:
    """Why ``--escalate-below`` is refused, or None: only on a
    fixed-temperature run (``fixed``: ``--temperature`` / ``--no-fit``) — it
    checks the tune run's threshold on holdout, where a fitted run picks its
    own — and an integer in [ESCALATE_BELOW_MIN, ESCALATE_BELOW_MAX], as
    ``fast.escalate_below.rating``."""
    if not fixed:
        return ("--escalate-below needs a fixed temperature (--temperature or --no-fit): it "
                "checks the tune run's threshold on a holdout run")
    if (isinstance(value, int) and not isinstance(value, bool)
            and ESCALATE_BELOW_MIN <= value <= ESCALATE_BELOW_MAX):
        return None
    return (f"--escalate-below must be an integer in [{ESCALATE_BELOW_MIN}, "
            f"{ESCALATE_BELOW_MAX}], got {value}")


def _fast_only_flags(args) -> list[str]:
    """The ``FAST_ONLY_FLAGS`` set on ``args`` (by identity: a 0 is set —
    ``--escalate-below 0`` — though ``0 == False``)."""
    return [flag for dest, flag in FAST_ONLY_FLAGS
            if getattr(args, dest, None) is not None and getattr(args, dest) is not False]


def _check_fast_args(args) -> None:
    """The fast-only flags, refused before any model call (``main`` makes
    --temperature / --no-fit exclusive and checks the same; this is for a
    direct caller)."""
    temperature = getattr(args, "temperature", None)
    no_fit = getattr(args, "no_fit", False)
    if temperature is not None and no_fit:
        raise SystemExit("--temperature and --no-fit exclude each other")
    if temperature is not None and (problem := _temperature_problem(temperature)):
        raise SystemExit(problem)
    cap = getattr(args, "max_unseen_mass", None)
    if cap is not None and (problem := _cap_problem(cap)):
        raise SystemExit(problem)
    below = getattr(args, "escalate_below", None)
    if below is not None and (problem := _escalate_below_problem(
            below, temperature is not None or bool(no_fit))):
        raise SystemExit(problem)


async def run_fast(args) -> dict:
    """``--mode fast`` (the module docstring): the readout and the reasoned
    answer on every labelled unit, the temperature, the curve, the block."""
    _check_fast_args(args)
    directory = pathlib.Path(args.docs).resolve()
    files = sorted(p for p in directory.rglob("*") if p.is_file())
    criteria_map = _criteria(pathlib.Path(args.criteria).resolve(), [p.name for p in files],
                             FAST_PASSES)
    labels = _labels(args.labels)
    if not labels:
        raise SystemExit(
            "--mode fast needs --labels: {file: {criterion: verdict}} (fill the --export-labels "
            "CSV of the default mode, or a person's verdicts)"
        )
    fast, reasoned = _fast_specs(args)
    llm_usage.usage_store = _NoStore()
    meter = _UnitMeter(llm_client._send)
    llm_client._send = meter
    capture = _ReadoutCapture(llm_client.call_readout)
    llm_client.call_readout = capture

    cap = ""
    if getattr(args, "max_unseen_mass", None) is not None:
        cap = f", max_unseen_mass {fast.fast.max_unseen_mass} (--max-unseen-mass)"
    print(f"readout    : {fast.id} ({fast.served_name}) at {fast.url}, top_logprobs "
          f"{fast.fast.top_logprobs}{cap}")
    print(f"escalation : {reasoned.id} ({reasoned.served_name}) at {reasoned.url}, "
          f"confidence {reasoned.confidence.method}/{reasoned.confidence.headline}")
    print(f"concurrency: {args.concurrency}; documents under {directory}\n")

    started = time.monotonic()
    records: list[dict] = []
    for path in files:
        items = criteria_map.get(path.name) or []
        if not items:
            continue
        try:
            with _file_scope(path.name):
                records += await _run_file_fast(path, items, fast, reasoned, labels, meter,
                                                capture)
        except Exception as exc:  # noqa: BLE001 — one bad file must not end the run
            _skipped(path, exc)

    summary = _summarise_fast(records, fast, reasoned, args, meter, time.monotonic() - started)
    _print_fast_summary(summary)
    if args.out:
        out = pathlib.Path(args.out)
        out.write_text(json.dumps({"summary": summary, "records": records}, indent=2),
                       encoding="utf-8")
        print(f"\nwrote {out}")
    return summary


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def run(args) -> dict:
    """Either mode, with the service's log lines redacted for the run
    (``_redacted_logs``: a warning can quote a criterion name) and whatever
    the run swaps process-wide put back afterwards (``_service_patched``)."""
    with _redacted_logs(), _service_patched():
        if getattr(args, "mode", "reasoned") == "fast":
            return await run_fast(args)
        return await run_reasoned(args)


async def run_reasoned(args) -> dict:
    """The default mode (the module docstring)."""
    fast_only = _fast_only_flags(args)
    if fast_only:
        raise SystemExit(f"{' / '.join(fast_only)}: --mode fast only")
    directory = pathlib.Path(args.docs).resolve()
    files = sorted(p for p in directory.rglob("*") if p.is_file())
    criteria_map = _criteria(pathlib.Path(args.criteria).resolve(), [p.name for p in files],
                             ((None, lambda items: items),))
    labels = _labels(args.labels)
    fast, deliberate = _specs(args)
    llm_usage.usage_store = _NoStore()
    meter = _Meter(llm_client._send)
    llm_client._send = meter

    print(f"model      : {fast.id} ({fast.served_name}) at {fast.url}, "
          f"confidence {fast.confidence.method}/{fast.confidence.headline}")
    print(f"deliberate : {deliberate.id} reasoning={deliberate.reasoning} "
          f"max_tokens.score={deliberate.max_tokens['score']} timeout={deliberate.timeout_s:g}s "
          f"x{args.samples}")
    print(f"concurrency: {args.concurrency}; documents under {directory}\n")

    started = time.monotonic()
    records: list[dict] = []
    for path in files:
        items = criteria_map.get(path.name) or []
        if not items:
            continue
        try:
            with _file_scope(path.name):
                records += await _run_file(path, _criterion_inputs(items), fast, deliberate,
                                           args, labels)
        except Exception as exc:  # noqa: BLE001 — one bad file must not end the run
            _skipped(path, exc)

    summary = _summarise(records, fast, meter, time.monotonic() - started)
    _print_summary(summary)
    if args.export_labels:
        _export(args.export_labels, records)
    if args.out:
        out = pathlib.Path(args.out)
        out.write_text(json.dumps({"summary": summary, "records": records}, indent=2),
                       encoding="utf-8")
        print(f"\nwrote {out}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure and calibrate an llm model's confidence signals.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--docs", required=True, help="directory of documents (recursive)")
    parser.add_argument("--criteria", required=True,
                        help='JSON: {"file": [criterion, ...]} or a bare list for every file')
    parser.add_argument("--model", default=None,
                        help="registry model id (GET /models; default: the registry default)")
    parser.add_argument("--concurrency", type=int, default=1,
                        help="model requests at once in each pass (default 1)")
    parser.add_argument("--samples", type=int, default=1,
                        help="deliberate runs per unit; the label is their majority (default 1)")
    parser.add_argument("--labels", default=None,
                        help="human labels JSON {file: {criterion: verdict}}; overrides")
    parser.add_argument("--export-labels", default=None,
                        help="write a CSV of the units for a person to label; its fast_reason "
                             "column is MODEL OUTPUT (the model's own words, which can quote "
                             "the page or the criterion)")
    parser.add_argument("--deliberate-reasoning", default="xhigh",
                        help="the deliberate pass's reasoning value (default xhigh)")
    parser.add_argument("--deliberate-max-tokens", type=int, default=32768,
                        help="the deliberate pass's max_tokens.score (default 32768)")
    parser.add_argument("--deliberate-timeout", type=float, default=900,
                        help="the deliberate pass's timeout_s (default 900)")
    parser.add_argument("--out", default=None, help="write the full JSON report here")
    parser.add_argument("--mode", choices=("reasoned", "fast"), default="reasoned",
                        help="reasoned (default): the scoring call's confidence signals; fast: "
                             "the readout's temperature and adaptive's escalation curve")
    parser.add_argument("--escalation-model", default=None,
                        help="--mode fast: the reasoned model (default: the registry's "
                             "escalation model, CLASSIFIER_ESCALATION_MODEL, else the default)")
    parser.add_argument("--max-accuracy-loss", type=float, default=DEFAULT_MAX_ACCURACY_LOSS,
                        help="--mode fast: the suggested escalate_below is the lowest threshold "
                             "whose accuracy is within this of the reasoned baseline's "
                             f"(default {DEFAULT_MAX_ACCURACY_LOSS})")
    parser.add_argument("--ground-truth", default="human",
                        help="--mode fast: the calibration's ground_truth (default human)")
    fixed = parser.add_mutually_exclusive_group()
    fixed.add_argument("--temperature", type=float, default=None,
                       help="--mode fast: use this temperature and fit none (a holdout run: "
                            "the tune run's T, with the tune run's --max-unseen-mass if it had "
                            f"one; a finite number in [{TEMPERATURE_GIVEN_MIN}, "
                            f"{TEMPERATURE_GIVEN_MAX}]); summary temperature_source given")
    fixed.add_argument("--no-fit", action="store_true",
                       help="--mode fast: use the readout model's fast.calibration.rating "
                            "temperature, else 1.0, and fit none; temperature_source "
                            "configured | identity")
    parser.add_argument("--max-unseen-mass", type=float, default=None,
                        help="--mode fast: the probability cap for this run instead of the "
                             "readout model's fast.max_unseen_mass, in (0, 1] (models.yaml is "
                             "not edited); a holdout run passes the tune run's")
    parser.add_argument("--escalate-below", type=int, default=None,
                        help="--mode fast, with --temperature or --no-fit only (a holdout "
                             "run): the tune run's suggested escalate_below, an integer in "
                             f"[{ESCALATE_BELOW_MIN}, {ESCALATE_BELOW_MAX}]; the summary ends with "
                             "PASS or FAIL for it (its accuracy >= the reasoned acc/all - "
                             "--max-accuracy-loss), summary checked_escalate_below. --no-fit "
                             "without it checks the entry's fast.escalate_below.rating")
    args = parser.parse_args()
    if args.concurrency < 1 or args.samples < 1:
        parser.error("--concurrency and --samples must be >= 1")
    if args.mode == "fast" and not args.labels:
        parser.error("--mode fast needs --labels")
    fast_only = _fast_only_flags(args)
    if args.mode != "fast" and fast_only:
        parser.error(f"{' / '.join(fast_only)}: --mode fast only")
    if args.temperature is not None and (problem := _temperature_problem(args.temperature)):
        parser.error(problem)
    if args.max_unseen_mass is not None and (problem := _cap_problem(args.max_unseen_mass)):
        parser.error(problem)
    if args.escalate_below is not None and (problem := _escalate_below_problem(
            args.escalate_below, args.temperature is not None or args.no_fit)):
        parser.error(problem)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
