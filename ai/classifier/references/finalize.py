"""What was observed (and supplied) → the reference's record.

The creation job (``jobs.runners.run_reference``) runs the pipeline on the
example page for whatever was not supplied, then hands this module plain data
— the stored criteria, what the submit supplied (a ``from_job``'s
observations and regions, the caller's regions), what the pipeline observed —
and gets back the per-criterion record and its warnings. The rules, all here:

  * **Observed.** A criterion's ``observed`` is the WHOLE result for the page
    (:func:`observed_on`: the result's unit entry for the item, plus the
    answering ``method`` and the ``job_id``) — never edited. A ``from_job``
    observation that has an answer wins (the reviewed job's answer is what was
    saved; the creation run then only locates it); otherwise this creation
    run's; otherwise the ``from_job``'s (an errored one) or None.
  * **Expected answer** (the answer key — what an example teaches) is written
    from the observed answer (:func:`observed_expected`, ``source:
    "pipeline"``): ``answer`` in its type's own fields (a rating's score, a
    hits count and whether it is a lower bound, a label, a value and whether
    it was found), the observed ``verdict`` and ``score`` (under the
    criterion's own pass block, as recorded), and the ``reason`` only when
    the MODEL wrote it (``reason_source: "model"``): a readout's service
    sentence ("Fast readout (no reasoning): …"), and a text / cv / detector
    reason, stay in ``observed`` and leave ``reason`` null (a cv criterion's
    llm fallback keeps the model's words only, never the service's note
    before them) — a caption never quotes the service. No answer (the unit
    errored) is None, with a warning.
    ``PATCH answers`` replaces it (``source: "caller"``, ``api.references``).
  * **Regions.** Supplied regions win (``region_source: "caller"`` — drawn
    with the ``manual`` stroke — or ``"pipeline"`` for a job's regions);
    ``[]`` supplied means "the whole page is the example"; otherwise the
    pipeline's ACCEPTED regions; otherwise ``whole_page``.
  * **Usable.** A criterion is an example only when the model answers it
    (``references.model.guides``) and it has an expected answer. Text /
    detector / OpenCV criteria are stored all the same — a reference's
    criteria are inherited by an /assess that lists it — but get no composite.
  * **Warnings, not failures**: no expected answer for a criterion, and no
    region located for one that could have been (:func:`could_locate`). The
    one hard failure is a reference where NO criterion ended with an expected
    answer — every model call failed and ``from_job`` supplied none, so there
    is nothing to keep.

Process flow position: called by ``jobs.runners.run_reference`` after the
pipeline, before ``references.render``; :func:`observed_on`,
:func:`observed_expected`, :func:`could_locate` and :func:`stored_regions` are
also read by ``api.references`` (``from_job``, PATCH) and the runner. Pure: no
I/O.
"""

from __future__ import annotations

from typing import Any, Optional

from common.vision import PageGeometry, Region, clamp_points, slugify_criterion

from api.schemas import CriterionInput
from config import (
    CV_FALLBACK_NOTE,
    REFERENCE_INCOMPLETE,
    REFERENCE_INCOMPLETE_SEE_JOB,
    REFERENCE_NO_EXPECTED,
    REFERENCE_WHOLE_PAGE,
)
from references.model import composite_name, guides
from units import rounding


class ReferenceIncomplete(ValueError):
    """Nothing answered the reference's criteria — the reference fails."""


def observed_on(entry: Optional[dict[str, Any]], item: int, job_id: Optional[str]) -> Optional[dict]:
    """A result's per-criterion ``entry`` → its WHOLE result for page ``item``: the unit
    entry for that item (``items[]`` — status, score, verdict, confidence, reason, its whole
    ``detail``, error, …) as the result has it, after ``job_id`` (the job that answered) and
    ``method`` (the path that answered — the criterion entry's; a unit entry has none). A
    document-scope text unit is the page's only when it searched that page alone. None when
    the entry has no unit for the page."""
    if not entry:
        return None
    for unit in entry.get("items") or []:
        if unit.get("item") == item or (unit.get("item") is None and unit.get("items") == [item]):
            return {"job_id": job_id, "method": entry.get("method"), **unit}
    return None


def _observed_answer(c: CriterionInput, obs: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The observed answer in its type's own fields — ``detail.answer``'s vocabulary — or
    None when it has none. A rating's is its score; an llm hits / label / value answer's its
    ``detail.answer``; a text hits answer's its ``detail.unit`` (a text record has no
    ``detail.answer``)."""
    type_ = c.answer_type()
    detail = obs.get("detail") or {}
    if type_ == "rating":
        score = obs.get("score")
        return None if score is None else {"type": "rating", "score": rounding.as_number(score)}
    answer = detail.get("answer")
    if type_ == "hits":
        if isinstance(answer, dict) and answer.get("count") is not None:
            return {"type": "hits", "count": answer["count"], "censored": bool(answer.get("censored"))}
        unit = detail.get("unit")
        if isinstance(unit, dict) and unit.get("point") is not None:
            return {"type": "hits", "count": unit["point"], "censored": bool(unit.get("censored"))}
        return None
    if not isinstance(answer, dict):
        return None
    if type_ == "label" and answer.get("label") is not None:
        return {"type": "label", "kind": answer.get("kind"), "label": answer["label"]}
    if type_ == "value" and "found" in answer:
        return {"type": "value", "format": answer.get("format"), "value": answer.get("value"),
                "found": bool(answer["found"])}
    return None


def observed_expected(c: CriterionInput, obs: Optional[dict[str, Any]]) -> Optional[dict]:
    """The expected answer written from an observation (``source: "pipeline"``), or None when
    it holds no answer (no observation, a status other than ``ok``, no readable answer).

    ``reason`` is kept only when the model wrote it: the answering ``method`` is the llm and
    the answer is not a readout's (``detail.mode`` ``fast`` — a fast criterion, or an
    adaptive one whose readout stood) — and a cv criterion's llm fallback keeps only the
    model's words, after the service's ``config.CV_FALLBACK_NOTE`` (:func:`_model_words`).
    Otherwise it is None, ``reason_source`` with it."""
    if not obs or obs.get("status") != "ok":
        return None
    answer = _observed_answer(c, obs)
    if answer is None:
        return None
    reason = _model_words(c, obs.get("reason") or None)
    readout = (obs.get("detail") or {}).get("mode") == "fast"
    by_model = reason is not None and obs.get("method") == "llm" and not readout
    return {
        "answer": answer,
        "verdict": obs.get("verdict"),
        "score": rounding.as_number(obs.get("score")),
        "reason": reason if by_model else None,
        "reason_source": "model" if by_model else None,
        "source": "pipeline",
    }


def _model_words(c: CriterionInput, reason: Optional[str]) -> Optional[str]:
    """``reason`` without the service's note a cv criterion answered by its llm fallback opens
    with (``config.CV_FALLBACK_NOTE``, ``analysis.cv_eval``) — the model's own words, None when
    nothing follows the note; any other reason unchanged."""
    if reason is None or c.type != "cv":
        return reason
    note = CV_FALLBACK_NOTE.format(name=c.name, fallback="llm")
    if reason.startswith(note):
        return reason[len(note):].strip() or None
    return reason


def could_locate(c: CriterionInput) -> bool:
    """Whether the box loop can locate ``c`` — the criteria the creation job forces the loop
    on when it has no regions (``jobs.runners``), and for which "located nothing" is worth a
    warning: an ``llm`` criterion answering a rating under a RESOLVED hint of presence or auto
    (unset is auto), a label yesno, or a value. Hits, choice and levels refuse ``boxes``; a
    quality rating has no location; a cv fallback never runs the loop."""
    if c.type != "llm":
        return False
    opts = c.resolved_options()
    answer = opts.get("answer") or {}
    type_ = answer.get("type")
    if type_ == "rating":
        return opts.get("hint") in ("presence", "auto")
    if type_ == "label":
        return answer.get("kind") == "yesno"
    return type_ == "value"


def stored_regions(
    supplied: list[dict[str, Any]], name: str, source: str, geometry: PageGeometry
) -> list[dict[str, Any]]:
    """Supplied region dicts (``kind`` + ``points`` in page pixels) → the record's region
    dicts: labelled with the criterion, on page 0, a caller's drawn with the ``manual``
    stroke, clamped to the page — submit already refused anything more than a pixel outside
    it, and that pixel of rounding (a PDF page's render size) must not survive into the
    stored geometry."""
    out = []
    for data in supplied:
        region = Region.from_dict({**data, "page": 0, "label": name})
        if source == "caller":
            region.source = "manual"
        region.points = clamp_points(region.points, geometry.width, geometry.height)
        out.append(region.as_dict())
    return out


def merge(
    criteria: list[CriterionInput],
    supplied: dict[str, dict[str, Any]],
    observed: dict[str, dict[str, Any]],
    observed_regions: dict[str, list[Region]],
    geometry: PageGeometry,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The record's ``criteria`` block and the warnings.

    Args:
        criteria:         The reference's criteria, as stored (depends_on and
                          all — not the copies the pipeline ran).
        supplied:         ``{name: {"observed": {...} | absent, "regions":
                          [region dict] | absent, "regions_source": "caller" |
                          "pipeline"}}`` — what the submit resolved: a
                          ``from_job``'s observation (:func:`observed_on`) and
                          its accepted regions, the caller's regions over them.
        observed:         ``{name: observation}`` (:func:`observed_on`) from THIS
                          creation job's pipeline run (absent for a criterion
                          that did not run).
        observed_regions: ``{name: [Region]}`` — the run's ACCEPTED regions,
                          in page pixels.
        geometry:         The example page's frame (page 0).

    Raises:
        ReferenceIncomplete: No criterion has an expected answer.
    """
    out: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for c in criteria:
        name = c.name
        sup = supplied.get(name) or {}
        theirs = sup.get("observed")
        # A from_job answer is the answer the reviewer saved; the run, if any, only located it.
        obs = theirs if observed_expected(c, theirs) is not None else (observed.get(name) or theirs)
        model = guides(c)

        # ── The expected answer ───────────────────────────────────────────
        expected = observed_expected(c, obs)
        if expected is None and obs is not None:
            warnings.append(REFERENCE_NO_EXPECTED.format(
                name=name, status=obs.get("status"),
                error=f" ({obs['error']})" if obs.get("error") else "",
            ))

        # ── Where ─────────────────────────────────────────────────────────
        if "regions" in sup and sup["regions"] is not None:
            source = sup.get("regions_source", "caller")
            regions = stored_regions(sup["regions"], name, source, geometry)
            region_source = source if regions else "whole_page"
        else:
            regions = [_relabel(r, name).as_dict() for r in observed_regions.get(name, [])]
            region_source = "pipeline" if regions else "whole_page"

        if (
            model and expected is not None and expected["verdict"] == "PASS"
            and region_source == "whole_page" and "regions" not in sup
            and could_locate(c)
        ):
            warnings.append(REFERENCE_WHOLE_PAGE.format(name=name))

        out[name] = {
            "input": c.model_dump(mode="json"),
            "slug": slugify_criterion(name),
            "guides": model,
            "composite": composite_name(name) if model else None,
            "regions": regions,
            "region_source": region_source,
            "expected": expected,
            "observed": obs,
            "usable": bool(model and expected is not None),
        }

    if out and all(entry["expected"] is None for entry in out.values()):
        raise ReferenceIncomplete(REFERENCE_INCOMPLETE.format(
            why="; ".join(warnings or [REFERENCE_INCOMPLETE_SEE_JOB])))
    return out, warnings


def _relabel(region: Region, name: str) -> Region:
    copy = Region.from_dict(region.as_dict())
    copy.page = 0
    copy.label = name
    return copy
