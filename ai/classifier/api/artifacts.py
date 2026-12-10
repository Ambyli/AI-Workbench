"""The four artifact routes: manifest, one file, the zip, and an early delete.

All under `/jobs/{job_id}`, all served from the per-job directory that
``artifacts.writing`` wrote during the job:

    GET    /jobs/{job_id}/artifacts             the manifest (?criterion= scopes it)
    GET    /jobs/{job_id}/artifacts/{name}      one file, optionally filtered
    GET    /jobs/{job_id}/artifacts.zip         all of them, streamed (?criterion=
                                                scopes it to those criteria)
    DELETE /jobs/{job_id}/artifacts             free the disk, keep the job

They live here rather than in ``common.jobs.router`` because that router is
about job ROWS; artifacts are the classifier's own idea. Auth posture is the
same as every other route: the LiteLLM pass-through does the bearer check, and
direct `:8005` access is unauthenticated, as today.

Things worth knowing before editing:

  * **One page per ITEM.** ``n`` in every ``p{n}.*`` name is the job's
    global item index (every page of every document, in order); the
    manifest's ``items`` map says which document and page each n is.
  * **Layers are rendered on first fetch.** A job writes only regions.json,
    its text layers, one base image per item and the manifest.
    ``p{n}.svg``, ``p{n}.layer.png``, ``p{n}.preview.jpg`` — and the
    per-criterion ``p{n}.<slug>.<suffix>`` — are rendered from regions.json
    by ``artifacts._rendering.render_layer`` the first time they are asked for
    and cached into the directory (so the cache counts against the byte cap
    — per item, ``artifacts._budget.job_byte_cap`` — and goes with the job).
    A filtered request (``?criterion=`` / ``?source=`` / ``?attempt=`` /
    ``?accepted=``) is rendered by the same function over a subset; only the
    plain single-criterion view is cached, under the same
    ``p{n}.<slug>.<suffix>`` name — the two paths cannot produce different
    files.
  * **``text.<name>.txt`` is rendered from ``text.<name>.json``** — e.g.
    ``text.p0.auto.txt`` or ``text.d1.always.txt`` — on every request
    (plain text, never cached — the JSON is the evidence, this is a
    convenience view of its ``text`` field).
  * **Every file entry is labelled** (``kind`` / ``format`` / ``item`` /
    ``document`` / ``criteria``) by ``artifacts._labelling.FileLabeler`` — the
    same class the job-result writer uses — from regions.json and the
    manifest's item map. ``?criterion=`` on the manifest and the zip keeps
    the files whose ``criteria`` intersect the requested ones.
  * **404 and 410 mean different things.** 404 is "there never was one, or
    the job is unknown / not finished"; 410 is "this job DID have artifacts
    and the sweeper (or a DELETE) has taken them".

Process flow position: the router is mounted by ``main``. The writers are
``artifacts.writing``, the TTL sweeper and the delete hook ``artifacts.sweeping``;
the read side these routes serve — the 410 rule, the lookups, the filters, the lazy
render-and-cache, the scoped manifest and zip — is ``artifacts.serving``.
"""

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response, StreamingResponse

from common.vision import PageGeometry, Region, content_type_for

from artifacts import serving, sweeping
from artifacts import settings as artifacts_settings
from artifacts import store as artifacts_store
from artifacts.naming import FORMAT_FOR_SUFFIX, LAYER_FILE_RE, TEXT_TXT_RE, base_image_name, layer_name
from service.log import logger


# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------


async def _resolve(registry: Any, job_id: str) -> None:
    """Raise the right error when this job has no readable artifact directory."""
    job = await registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
    if artifacts_store.store.exists(job_id):
        return
    if serving.had_artifacts(job):
        raise HTTPException(
            status_code=410,
            detail=(
                f"job {job_id!r} had artifacts but its directory is gone — the TTL "
                f"sweeper (JOB_TTL_HOURS={artifacts_settings.JOB_TTL_HOURS}) or an explicit "
                "DELETE .../artifacts removed it. Re-submit the job to rebuild them."
            ),
        )
    raise HTTPException(
        status_code=404,
        detail=(
            f"job {job_id!r} has no artifacts yet — every job writes them when it "
            "runs, so this one has not started, is still running, or failed "
            "before it got that far. Poll GET /jobs/{job_id}."
        ),
    )


def _render(job_id: str, fmt: str, geometry: PageGeometry, regions: list[Region],
            cache_name: Optional[str]) -> Response:
    """Render one layer, cache it under ``cache_name`` when given, return it."""
    payload = serving.render_bytes(job_id, fmt, geometry, regions, cache_name)
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"the un-annotated base image ({base_image_name(geometry.page)}) is "
                "not in this job's directory — the byte cap dropped it — so a preview "
                "cannot be composited. Request the SVG or PNG layer instead."
            ),
        )
    return Response(content=payload, media_type=content_type_for(cache_name or layer_name(fmt)))


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def build_artifacts_router(registry: Any) -> APIRouter:
    """Build the four artifact routes against ``registry``.

    A factory rather than a module-level router because every route has to
    look the job up first — 404 for an unknown job id is the difference
    between "your URL is wrong" and "your file is gone".
    """
    api = APIRouter(tags=["artifacts"])

    @api.get("/jobs/{job_id}/artifacts")
    async def get_manifest(
        job_id: str,
        criterion: list[str] = Query(
            default=[],
            description="Criterion slug to scope the manifest to (repeatable; the "
                        "union). Omit for the whole job.",
        ),
    ):
        """Return the manifest: what is in this job's artifact directory.

        ``files`` is what is on disk NOW — lazily rendered layers appear once
        they have been fetched — each labelled with ``kind`` / ``format`` /
        ``item`` / ``document`` / ``criteria`` (``artifacts._labelling.FileLabeler``).
        With ``?criterion=`` the manifest is scoped to those criteria and
        gains ``layers`` (their layer URLs per item, rendered on first fetch)
        and ``filter``. **400** for an unknown slug.
        """
        await _resolve(registry, job_id)
        manifest, labeler = serving.labelled_manifest(job_id)
        if criterion:
            names = serving.names_for_slugs(serving.load_regions(job_id), criterion)
            slugs = list(dict.fromkeys(criterion))
            manifest = serving.scoped_manifest(job_id, manifest, labeler, names, slugs)
        return JSONResponse(content=manifest)

    @api.get("/jobs/{job_id}/artifacts.zip")
    async def get_zip(
        job_id: str,
        criterion: list[str] = Query(
            default=[],
            description="Criterion slug to scope the zip to (repeatable; the union). "
                        "Omit for every file on disk.",
        ),
    ):
        """Stream the directory as one zip — every file on disk, or with
        ``?criterion=`` only what belongs to those criteria (their layers
        rendered first, regions.json and the manifest reduced for the zip).
        **400** for an unknown slug."""
        await _resolve(registry, job_id)
        names: Optional[list[str]] = None
        extra: Optional[dict[str, str]] = None
        if criterion:
            # Rendering every layer of every item is blocking work (Pillow, file
            # writes). Every job worker shares this process's event loop, so it
            # runs in a thread — otherwise one scoped zip of a 20-page job would
            # stall every OCR pass and model call in flight.
            names, extra = await asyncio.to_thread(
                serving.scoped_zip_parts, job_id, list(dict.fromkeys(criterion))
            )
        logger.info("get_zip: streaming artifacts for job %s%s", job_id,
                    f" (criterion={criterion})" if criterion else "")
        return StreamingResponse(
            artifacts_store.store.zip_chunks(job_id, names=names, extra=extra),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{job_id}-artifacts.zip"'
            },
        )

    @api.get("/jobs/{job_id}/artifacts/{name}")
    async def get_artifact(
        job_id: str,
        name: str,
        criterion: list[str] = Query(
            default=[],
            description="Criterion slug to keep (repeatable). Omit for every criterion.",
        ),
        source: Optional[str] = Query(
            default=None,
            description="Comma list of region sources to keep: cv, ocr, pdf-text, "
                        "llm, detector.",
        ),
        attempt: Optional[int] = Query(
            default=None,
            description="LLM criteria only: the box from enforcement-loop attempt "
                        "n, accepted or not.",
        ),
        accepted: Optional[bool] = Query(
            default=None,
            description="LLM criteria only. true (the default when no `attempt` is "
                        "given) keeps the accepted attempt; false the rejected ones.",
        ),
    ):
        """Stream one artifact file, rendering it on first fetch when needed.

        Errors: **400** for an unknown criterion slug or a filter on a name
        that is not a layer, **404** for an unknown or unfinished job or a
        file that is not there and cannot be rendered, **410** when the job
        exists but its directory has been swept or deleted.
        """
        await _resolve(registry, job_id)
        try:
            artifacts_store.store.path_of(job_id, name)  # name validation, before anything else
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        sources = {s.strip() for s in source.split(",") if s.strip()} if source else None
        filtering = bool(criterion or sources or attempt is not None or accepted is not None)
        layer = LAYER_FILE_RE.match(name)

        # The text a criterion searched, as plain text.
        text_match = TEXT_TXT_RE.match(name)
        if text_match and not filtering:
            data = artifacts_store.store.read_json(job_id, f"text.{text_match.group('key')}.json")
            if data is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"job {job_id!r} has no text layer {text_match.group('key')!r}",
                )
            return Response(
                content=str(data.get("text", "")).encode("utf-8"),
                media_type="text/plain; charset=utf-8",
            )

        if not filtering:
            raw = artifacts_store.store.open(job_id, name)
            if raw is not None:
                return Response(content=raw, media_type=content_type_for(name))
            if layer is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"{name!r} is not in job {job_id!r}'s artifact directory",
                )
            # A layer nobody has fetched yet: render it now and cache it.
            data = serving.load_regions(job_id)
            page = int(layer.group("item"))
            slug = layer.group("slug")
            fmt = FORMAT_FOR_SUFFIX[layer.group("suffix")]
            _, regions = serving.filtered(data, [slug] if slug else [], None, None, None)
            geometry = serving.geometry_for(data, page)
            logger.debug("get_artifact: first fetch of %s for job %s — rendering", name, job_id)
            # Off the event loop, for the same reason as the scoped zip.
            return await asyncio.to_thread(
                _render, job_id, fmt, geometry, [r for r in regions if r.page == page], name
            )

        data = serving.load_regions(job_id)
        kept, regions = serving.filtered(data, criterion, sources, attempt, accepted)
        if name == "regions.json":
            return JSONResponse(
                content={"job_id": data.get("job_id", job_id),
                         "pages": data.get("pages", []),
                         "items": data.get("items", {}), "criteria": kept}
            )
        if layer is None or layer.group("slug"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{name!r} cannot be filtered — filters apply to regions.json and "
                    "the combined layers p{n}.svg / p{n}.layer.png / p{n}.preview.jpg"
                ),
            )
        page = int(layer.group("item"))
        fmt = FORMAT_FOR_SUFFIX[layer.group("suffix")]
        geometry = serving.geometry_for(data, page)
        page_regions = [r for r in regions if r.page == page]
        # Only the plain "this criterion, default subset" render is cached,
        # under the criterion's own layer name. A source or attempt filter is
        # a DIFFERENT subset, and caching it under that name would serve it
        # back to the next caller who asked for the plain one.
        cacheable = (
            len(criterion) == 1 and attempt is None and accepted is not False and not sources
        )
        cache_name = layer_name(fmt, criterion[0], page) if cacheable else None
        if cache_name:
            cached = artifacts_store.store.open(job_id, cache_name)
            if cached is not None:
                return Response(content=cached, media_type=content_type_for(cache_name))
        logger.debug(
            "get_artifact: rendering %s for job %s (%d region(s) after filters)",
            name, job_id, len(page_regions),
        )
        return await asyncio.to_thread(_render, job_id, fmt, geometry, page_regions, cache_name)

    @api.delete("/jobs/{job_id}/artifacts", status_code=204)
    async def delete_artifacts(job_id: str):
        """Remove the artifact directory, keeping the job row and its result."""
        job = await registry.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
        if not artifacts_store.store.delete(job_id):
            raise HTTPException(
                status_code=404, detail=f"job {job_id!r} has no artifact directory"
            )
        logger.info("delete_artifacts: removed the artifact directory for job %s", job_id)
        sweeping.refresh_artifact_gauges()
        return Response(status_code=204)

    return api
