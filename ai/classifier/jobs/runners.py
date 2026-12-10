"""The job runners — the classifier's actual work, decoupled from queueing.

One runner per job type. Each takes the JSON-safe payload ``jobs.payloads``
built at enqueue time and returns the result dict that ends up in
``GET /jobs/{id}``'s ``result`` field. Nothing here knows about the job
registry or the worker pool — that is ``jobs.queue``.

    run_assess()    — decode each document's bytes, re-validate the criteria,
                      load every page of every document, run
                      ``analysis.pipeline.analyze_document``.
    run_reference() — build one reference (POST /references): load its page,
                      run the pipeline on its criteria as sent (all but those
                      the ``from_job`` it was saved from fully supplied),
                      merge (``references.finalize``), describe the page when no
                      description was given (``analysis.references``), render
                      its files (``references.render``), mark it ``ready``.
    _load()         — one document's base64 → Document, run in a worker thread.

Progress (``common.jobs.progress``, the gauge ``jobs.queue.handle_job`` runs
the runner under): ``run_assess`` plans one "load" step per document and each
``_load`` credits its own from the worker thread; ``_build`` has one "load"
step, then plans "finalize" as two — the description, then the files — with
the pipeline's "units" / "artifacts" in between (``analysis.scheduler`` /
``analysis.pipeline``). With no gauge (a test calling a runner directly)
every progress call is a no-op.

Loading is off the event loop: a PDF renders every page at
CLASSIFIER_PDF_RENDER_DPI and an image is decoded and EXIF-rotated, which is
seconds of CPU for a large upload — and on the loop, every other job's model
calls and OCR passes would sit waiting behind it. The documents of one job
load concurrently (image decodes overlap; PDF renders take turns on
common.documents' PyMuPDF lock, per page).

Each uploaded file may be a JPEG/PNG/HEIC/HEIF/AVIF photo, a PDF of any page
count (the total is capped at submit), an SVG, a .txt, or a .docx — the bytes
are stored verbatim
(an SVG's external images already inlined at submit, when that is on) and the
kind is detected when the worker loads them. A document entry's ``warnings``
(what the submit noticed) are handed to the loader, which puts them ahead of
its own on ``Document.warnings``.

How ``run_reference`` treats the pipeline — every criterion runs AS SENT (a
fast criterion fast, an adaptive one adaptive, any answer type), so the
answer the reference records is the answer that criterion gives:

  1. Drop only the criteria ``from_job`` fully supplied — an observation
     that has an answer (``references.finalize.observed_expected``) AND
     either regions (the job's, or the caller's over them; ``[]`` counts: it
     means "the whole page") or no way to get any (it cannot locate —
     ``references.finalize.could_locate``: the run's answer would be
     discarded, the job's wins, and it would locate nothing). Regions alone
     (the caller's) never drop one: its answer is what the run observes.
  2. Strip ``depends_on`` from the rest, so every one is evaluated on the
     example — a dependency gate would otherwise SKIP what the reference
     exists to record. The stored criteria keep theirs.
  3. Force the box loop on criteria that can locate
     (``references.finalize.could_locate``: an ``llm`` rating under hint
     presence / auto, a label yesno, a value) and have no supplied regions,
     so the example is located when the model sees it: a sent
     ``options.boxes`` object is kept (a reference criterion with
     ``boxes.mode: "fast"`` locates with the fast loop, on a fast-capable
     model), an unset one becomes ``{}`` — every default. The loop's own
     gate still decides (a yesno answered yes, a value found, a rating over
     its presence line).
  4. ``analyze_document`` with the creation job's id, so the run writes an
     ordinary artifact directory a reviewer can open while the job lives.
     The reference copies what it needs — each criterion's whole result for
     the page (``_observations``); when the job expires on JOB_TTL_HOURS the
     reference is untouched.

A failure raises — ``jobs.queue.handle_job`` then marks the reference
``failed`` — after removing any half-written reference files. A cancel (a
shutdown mid-job) leaves the reference ``pending`` for the requeued job to
finish. A reference already ``ready`` (a requeue after the reference was
readied but before the job row was) is returned as-is.

Process flow position: called by ``jobs.queue.ClassifierQueue.handle_job``
after a WorkerPool worker has claimed the job.
"""

import asyncio
import base64
from dataclasses import replace
from typing import Any, Optional

from common.jobs import progress
from common.vision import PageGeometry, Region
from common.vision import codec

from analysis.pipeline import analyze_document
from analysis.references import describe_page
from api.criterion_options import BoxOptions
from api.schemas import CriterionInput
from artifacts import store as artifacts_store
from config import REFERENCE_DESCRIBE, STALE_PAYLOAD, STALE_REFERENCE_PAYLOAD
from documents import loading, scaling
from documents.loading import load_document_page
from documents.settings import MAX_ITEMS
from inference.exceptions import LLMCallError
from jobs.payloads import PAYLOAD_SCHEMA
from metrics import reference_describe_total, references_created_total
from models import registry as models_registry
from references.finalize import could_locate, merge, observed_expected, observed_on
from references.model import RECORD_FILE, RECORD_SCHEMA, REGIONS_FILE, file_url
from references.render import regions_document, render_files
from references.store import UNSET, reference_files, reference_registry, refresh_gauges
from service.log import logger


class StalePayloadError(RuntimeError):
    """The payload's schema is not ``PAYLOAD_SCHEMA`` (``config.STALE_PAYLOAD``):
    the job is refused, never half-run — resubmit it."""


async def run_assess(payload: dict[str, Any]) -> dict:
    """Execute one assessment job from its stored payload.

    Raises:
        StalePayloadError: The payload is not PAYLOAD_SCHEMA — resubmit.
    """
    if payload.get("schema") != PAYLOAD_SCHEMA:
        raise StalePayloadError(STALE_PAYLOAD.format(
            got=payload.get("schema"), expected=PAYLOAD_SCHEMA))
    criteria = [CriterionInput.model_validate(c) for c in payload["criteria"]]
    # One "load" step per document, credited from the worker thread as each
    # finishes (the thread inherits the job's gauge with its context).
    progress.plan("load", len(payload["documents"]))
    loaded = await asyncio.gather(
        *(asyncio.to_thread(_load, d) for d in payload["documents"]),
        return_exceptions=True,
    )
    # The first failure in DOCUMENT order, not completion order, so a job with
    # two bad files always reports the same one.
    for outcome in loaded:
        if isinstance(outcome, BaseException):
            raise outcome
    # The plan only when the request listed references, the model only when it
    # named one: an unguided default-model job calls the pipeline exactly as
    # before.
    extra: dict[str, Any] = (
        {"references_plan": payload["references"]} if payload.get("references") else {}
    )
    if payload.get("model"):
        extra["default_model"] = payload["model"]
    return await analyze_document(
        list(loaded), criteria, job_id=payload.get("job_id"), **extra
    )


def _load(d: dict[str, Any]):
    """One stored document → ``Document``. Blocking; called via to_thread.
    One "load" step, credited however the load ends."""
    with progress.task("load", label=d.get("filename") or d.get("kind") or "document"):
        return loading.load_document_bytes(
            base64.b64decode(d["file_b64"]),
            d.get("filename"),
            d.get("content_type"),
            keep_source=True,  # a native PDF's text hits need the file re-opened
            # The count read at submit; MAX_ITEMS is the ceiling it passed.
            max_pages=int(d.get("pages") or MAX_ITEMS),
            warnings=d.get("warnings"),
        )


# ---------------------------------------------------------------------------
# Reference creation
# ---------------------------------------------------------------------------


async def run_reference(payload: dict[str, Any]) -> dict:
    """Build the reference a POST /references queued; return the job result.

    Raises:
        StalePayloadError: Not a PAYLOAD_SCHEMA reference payload.
        RuntimeError:      The reference was deleted before or during the job.
        Anything the load, the pipeline or the merge raises — the queue marks
        the reference failed with it.
    """
    if payload.get("schema") != PAYLOAD_SCHEMA or payload.get("type") != "reference":
        raise StalePayloadError(STALE_REFERENCE_PAYLOAD.format(
            got=payload.get("schema"), type=payload.get("type"), expected=PAYLOAD_SCHEMA))
    reference_id = payload["reference_id"]
    job_id: Optional[str] = payload.get("job_id")
    ref = await reference_registry.get(reference_id)
    if ref is None:
        raise RuntimeError(f"reference {reference_id!r} was deleted before its creation job ran")
    if ref.status == "ready":
        logger.info("run_reference: %s is already ready — nothing to do", reference_id)
        return _job_result(ref.id, ref.record or {}, None, ref.description)

    try:
        return await _build(payload, ref, job_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        reference_files.delete(reference_id)
        references_created_total.labels(outcome="failed").inc()
        raise


async def _build(payload: dict[str, Any], ref: Any, job_id: Optional[str]) -> dict:
    progress.plan("load", 1)
    doc = await asyncio.to_thread(_load_page, payload["document"], int(payload.get("page") or 0))
    page = doc.pages[0]
    criteria = [CriterionInput.model_validate(c) for c in payload["criteria"]]
    supplied: dict[str, dict[str, Any]] = payload.get("supplied") or {}
    # How the page was read (an SVG's references not drawn / not fetched)
    # belongs on the reference too: it explains a blank where a logo was.
    warnings: list[str] = list(dict.fromkeys(doc.warnings))

    run = _criteria_to_run(criteria, supplied)
    pipeline: Optional[dict] = None
    observed: dict[str, dict[str, Any]] = {}
    observed_regions: dict[str, list[Region]] = {}
    # The creation job's model (POST /references `model`), else the default.
    job_model: Optional[str] = payload.get("model")
    if run:
        extra = {"default_model": job_model} if job_model else {}
        pipeline = await analyze_document([doc], run, job_id=job_id, **extra)
        observed, observed_regions = _observations(pipeline, job_id)
    logger.info(
        "run_reference: %s — %d criteria, %d run through the pipeline",
        ref.id, len(criteria), len(run),
    )
    # Two steps: the description, then the files. Entering this stage also
    # completes "units" / "artifacts" — which is all a fully supplied
    # reference (an empty `run`) ever does with them.
    progress.plan("finalize", 2)

    working = scaling.working_image_of(page)
    geometry = replace(scaling.page_geometry(doc, page, working), page=0)
    record_criteria, merge_warnings = merge(
        criteria, supplied, observed, observed_regions, geometry
    )
    warnings.extend(merge_warnings)

    description: Any = UNSET
    description_source: Any = UNSET
    described = "description given" if ref.description is not None else "description off"
    if ref.description is None and REFERENCE_DESCRIBE:
        try:
            description = await describe_page(
                codec.encode_image_to_base64(working), document_kind=doc.kind,
                model=models_registry.get_registry().resolve(job_model),
            )
            description_source = "model"
            reference_describe_total.labels(outcome="ok").inc()
            described = "page described"
        except LLMCallError as exc:
            warnings.append(f"the page could not be described ({exc}); it has no description")
            reference_describe_total.labels(outcome="failed").inc()
            described = "page could not be described"
    progress.checkpoint(described, stage="finalize", logger=logger)

    record = {
        "schema": RECORD_SCHEMA,
        "page": {
            "kind": doc.kind,
            "filename": doc.filename,
            "page": page.index,
            "geometry": geometry.as_dict(),
            "working": {"width": int(working.shape[1]), "height": int(working.shape[0])},
        },
        "criteria": record_criteria,
        "source": payload.get("source") or {},
        "job_id": job_id,
        "warnings": warnings,
    }

    files = await asyncio.to_thread(
        render_files, page.image_bgr, working, geometry, record_criteria
    )
    await asyncio.to_thread(_write_files, ref.id, files, record, geometry)
    progress.checkpoint("reference files written", stage="finalize", logger=logger)
    if not await reference_registry.finish(
        ref.id, record, description=description, description_source=description_source
    ):
        raise RuntimeError(f"reference {ref.id!r} was deleted while it was being created")
    references_created_total.labels(outcome="ready").inc()
    await refresh_gauges()
    final = description if description is not UNSET else ref.description
    logger.info("run_reference: %s ready (%d warning(s))", ref.id, len(warnings))
    return _job_result(ref.id, record, pipeline, final)


def _load_page(d: dict[str, Any], page: int):
    """The reference's one page → a one-page Document. Blocking. Its one
    "load" step."""
    with progress.task("load", label=d.get("filename") or "page"):
        return load_document_page(
            base64.b64decode(d["file_b64"]),
            d.get("filename"),
            d.get("content_type"),
            page=page,
            keep_source=True,  # a native PDF's text hits need the file re-opened
            warnings=d.get("warnings"),
        )


def _criteria_to_run(
    criteria: list[CriterionInput], supplied: dict[str, dict[str, Any]]
) -> list[CriterionInput]:
    """The copies the pipeline evaluates, each as sent — see the module docstring, 1–3."""
    run = []
    for c in criteria:
        sup = supplied.get(c.name) or {}
        has_answer = observed_expected(c, sup.get("observed")) is not None
        has_regions = "regions" in sup
        # The job's answer wins over the run's, so a run is only worth its regions: none
        # supplied and the criterion can locate.
        if has_answer and (has_regions or not could_locate(c)):
            continue
        copy = c.model_copy(update={"depends_on": None})
        if not has_regions and could_locate(c):
            boxes = c.options.boxes or BoxOptions()
            copy = copy.model_copy(
                update={"options": c.options.model_copy(update={"boxes": boxes})}
            )
        run.append(copy)
    return run


def _observations(
    result: dict, job_id: Optional[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, list[Region]]]:
    """Each criterion's WHOLE result for the page, and its ACCEPTED regions, from a
    pipeline run.

    The result is ``references.finalize.observed_on`` — the unit entry for the one page
    (item 0: status, score, verdict, confidence, reason, error and its whole ``detail`` —
    answer, unit, confidence block, mode, escalation, …), the answering ``method`` and this
    job's id — kept in the record unedited (references are never swept, so a corrected
    formula can be applied later). The regions come from the job's ``regions.json`` —
    complete, where the result's inline copy is capped at CLASSIFIER_INLINE_REGIONS_MAX —
    and a rejected box-loop attempt (``attrs.accepted: false``) is not a location.
    """
    per = result["assessment"]["per_criterion_scores"]
    observed = {name: observed_on(e, 0, job_id) for name, e in per.items()}
    stored = (artifacts_store.store.read_json(job_id, "regions.json") or {}) if job_id else {}
    entries = stored.get("criteria") or {}
    regions: dict[str, list[Region]] = {}
    for name, e in per.items():
        raw = (entries.get(name) or {}).get("regions")
        if raw is None:
            raw = e.get("regions") or []
        regions[name] = [
            Region.from_dict(r) for r in raw
            if (r.get("attrs") or {}).get("accepted") is not False
        ]
    return observed, regions


def _write_files(
    reference_id: str, files: dict[str, bytes], record: dict, geometry: PageGeometry
) -> None:
    """The reference directory, from scratch. Blocking."""
    reference_files.delete(reference_id)  # a requeued run must not inherit stale files
    for name, data in files.items():
        reference_files.write(reference_id, name, data)
    reference_files.write_json(
        reference_id, REGIONS_FILE,
        regions_document(reference_id, geometry.as_dict(), record["criteria"]),
    )
    reference_files.write_json(reference_id, RECORD_FILE, record)


def _job_result(
    reference_id: str, record: dict, pipeline: Optional[dict], description: Optional[str]
) -> dict:
    """The creation job's ``result``: where the reference is, what it holds,
    and the pipeline run (None when ``from_job`` supplied everything).
    ``artifacts`` is the run's, lifted to the top so the job's artifact
    routes treat it like any job's (404 vs 410)."""
    return {
        "reference_id": reference_id,
        "status": "ready",
        "reference_url": f"/references/{reference_id}",
        "record_url": file_url(reference_id, RECORD_FILE),
        "description": description,
        "criteria": {
            name: {
                "expected": entry.get("expected"),
                "region_source": entry.get("region_source"),
                "usable": entry.get("usable"),
            }
            for name, entry in (record.get("criteria") or {}).items()
        },
        "warnings": list(record.get("warnings") or []),
        "artifacts": (pipeline or {}).get("artifacts"),
        "pipeline": pipeline,
    }
