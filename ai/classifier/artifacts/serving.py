"""The read side of GET /jobs/{id}/artifacts: the 410 rule, regions.json / geometry / slug lookups,
filters, render-and-cache, the scoped manifest and zip (moved out of api/; it still raises fastapi's
HTTPException).
"""

from __future__ import annotations

import json
from typing import Any, Optional

from common.vision import PageGeometry, Region
from fastapi import HTTPException

from artifacts import _budget, _rendering, sweeping
from artifacts import store as artifacts_store
from artifacts._labelling import FileLabeler
from artifacts.naming import artifact_url, base_image_name, layer_name
from artifacts.settings import LAYER_FILE_SUFFIXES


def _had_artifacts(job: Any) -> bool:
    """True when this job's stored result says it once had a directory.

    That is what separates 410 (gone) from 404 (never existed): a result
    carrying an ``artifacts`` block is a promise the directory was written,
    so its absence now means something removed it.
    """
    result = job.result if isinstance(getattr(job, "result", None), dict) else {}
    return bool(result.get("artifacts"))


def _load_regions(job_id: str) -> dict:
    """Read a job's regions.json, or 404 when it never wrote one."""
    data = artifacts_store.store.read_json(job_id, "regions.json")
    if data is None:
        raise HTTPException(
            status_code=404,
            detail=f"job {job_id!r} has no regions.json in its artifact directory",
        )
    return data


def _names_for_slugs(data: dict, slugs: list[str]) -> list[str]:
    """The criterion NAMES for ``slugs`` (order kept, duplicates dropped).

    One check for every ``?criterion=`` of the api.artifacts routes — the file endpoint,
    the manifest and the zip — so an unknown slug is the same 400 everywhere.

    Raises:
        HTTPException(400): A slug that is not in this job's regions.json.
    """
    entries: dict[str, dict] = data.get("criteria", {}) or {}
    known = {entry.get("slug"): name for name, entry in entries.items()}
    unknown = [slug for slug in slugs if slug not in known]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown criterion slug(s) {unknown} for this job. Known slugs: "
                f"{sorted(s for s in known if s)}"
            ),
        )
    names: list[str] = []
    for slug in slugs:
        if known[slug] not in names:
            names.append(known[slug])
    return names


def _filtered(
    data: dict,
    criteria: list[str],
    sources: Optional[set[str]],
    attempt: Optional[int],
    accepted: Optional[bool],
) -> tuple[dict, list[Region]]:
    """Apply the query filters to ``regions.json``'s criterion map.

    Args:
        data:     The parsed regions.json.
        criteria: Slugs to keep; empty keeps all.
        sources:  Region sources to keep; None keeps all.
        attempt:  LLM attempt number to keep — the enforcement loop stores
                  every attempt, so this is how a REJECTED box is viewed on
                  its own. Non-LLM regions have no attempt and are dropped by
                  this filter, which is what "show me attempt 2" means.
        accepted: ``False`` keeps only the REJECTED LLM attempts; otherwise
                  the accepted one (the default, and what the combined layer
                  shows). Never filters non-LLM regions.

    Raises:
        HTTPException(400): A criterion slug that is not in this job.
    """
    entries: dict[str, dict] = data.get("criteria", {}) or {}
    _names_for_slugs(data, criteria)

    kept: dict[str, dict] = {}
    regions: list[Region] = []
    for name, entry in entries.items():
        if criteria and entry.get("slug") not in criteria:
            continue
        selected = [Region.from_dict(r) for r in entry.get("regions", [])]
        if sources:
            selected = [r for r in selected if r.source in sources]
        if attempt is not None:
            selected = [r for r in selected if r.attrs.get("attempt") == attempt]
        elif accepted is False:
            selected = [
                r for r in selected
                if r.source == "llm" and r.attrs.get("accepted") is False
            ]
        else:
            selected = _rendering.visible_regions(selected)
        kept[name] = {**entry, "regions": [r.as_dict() for r in selected],
                      "count": len(selected)}
        regions.extend(selected)
    return kept, regions


def _geometry_for(data: dict, page: int) -> PageGeometry:
    """The PageGeometry for the page out of regions.json's ``pages`` list."""
    for entry in data.get("pages", []):
        if int(entry.get("page", -1)) == page:
            return PageGeometry.from_dict(entry)
    raise HTTPException(
        status_code=404,
        detail=(
            f"no page geometry recorded for page {page} — that item has no page "
            "image (a .txt / .docx) or does not exist in this job, so there is "
            "nothing to draw on"
        ),
    )


def _render_bytes(job_id: str, fmt: str, geometry: PageGeometry, regions: list[Region],
                  cache_name: Optional[str]) -> Optional[bytes]:
    """Render one layer and cache it under ``cache_name`` when given.

    The one render-and-cache path: the file endpoint and the scoped zip both
    come through here, so a layer the zip rendered is the file a later GET
    serves. None when a preview's base image is gone.
    """
    payload = _rendering.render_layer(job_id, fmt, geometry, regions)
    if payload is not None and cache_name:
        artifacts_store.store.write(job_id, cache_name, payload)
        artifacts_store.store.enforce_cap(job_id, max_bytes=_budget.job_byte_cap(job_id))
        sweeping._refresh_gauges()
    return payload


def _criterion_layer_bytes(job_id: str, data: dict, slug: str, item: int,
                           fmt: str) -> Optional[bytes]:
    """One criterion's cached layer ``p{n}.<slug>.<suffix>``: read it, or
    render and cache it — exactly what a GET of that name does."""
    name = layer_name(fmt, slug, item)
    cached = artifacts_store.store.open(job_id, name)
    if cached is not None:
        return cached
    _, regions = _filtered(data, [slug], None, None, None)
    geometry = _geometry_for(data, item)
    return _render_bytes(job_id, fmt, geometry, [r for r in regions if r.page == item], name)


def _criterion_query(slugs: list[str]) -> str:
    return "?" + "&".join(f"criterion={slug}" for slug in slugs)


def _scoped_manifest(job_id: str, manifest: dict, labeler: FileLabeler,
                     names: list[str], slugs: list[str]) -> dict:
    """The manifest cut down to ``names`` (criterion names).

    ``manifest`` must already carry the labelled ``files``. Keeps a file whose
    ``criteria`` intersect ``names``, those criterion-map entries, the items
    they have regions on or read a text layer for (every kept file's item has
    to be resolvable), and adds ``layers`` and a ``filter`` block echoing what
    was asked.

    ``layers`` lists, for each criterion, its layer URLs — rendered or not yet
    — on the items where it has HITS (regions) only, which is the same set the
    scoped zip renders. A page the criterion merely searched and found nothing
    on has no layer worth drawing, so it is not offered.
    """
    wanted = set(names)
    files = [f for f in manifest.get("files", []) if wanted & set(f.get("criteria") or [])]
    present = {f["name"] for f in artifacts_store.store.list(job_id)}
    items: set[int] = set()
    layers: dict[str, dict[str, dict[str, str]]] = {}
    for name in names:
        slug = labeler.name_to_slug[name]
        items |= labeler.items_for(name)
        hits = labeler.region_items.get(name, set())
        for n in sorted(hits & labeler.image_items):
            layers.setdefault(str(n), {})[slug] = {
                fmt: f"{artifact_url(job_id, layer_name(fmt, page=n))}?criterion={slug}"
                for fmt, _ in LAYER_FILE_SUFFIXES
                if fmt != "preview" or base_image_name(n) in present
            }
    scoped = dict(manifest)
    scoped.update(
        files=files,
        total_bytes=sum(f.get("bytes", 0) for f in files),
        criteria={n: e for n, e in (manifest.get("criteria") or {}).items() if n in wanted},
        items={
            key: entry for key, entry in (manifest.get("items") or {}).items()
            if int(key) in items
        },
        layers=dict(sorted(layers.items(), key=lambda kv: int(kv[0]))),
        filter={"criterion": list(slugs), "criteria": sorted(wanted)},
        zip_url=f"/jobs/{job_id}/artifacts.zip{_criterion_query(slugs)}",
    )
    return scoped


def _labelled_manifest(job_id: str) -> tuple[dict, FileLabeler]:
    """The stored manifest with ``files`` refreshed from disk and labelled."""
    manifest = artifacts_store.store.manifest(job_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"job {job_id!r} has no manifest.json")
    labeler = FileLabeler(
        artifacts_store.store.read_json(job_id, "regions.json") or {}, manifest.get("items"),
    )
    manifest["files"] = labeler.describe(job_id, manifest["files"])
    manifest["zip_url"] = f"/jobs/{job_id}/artifacts.zip"
    return manifest, labeler


def _scoped_zip_parts(job_id: str, slugs: list[str]) -> tuple[list[str], dict[str, str]]:
    """What a ``?criterion=`` zip holds: on-disk names, and generated entries.

    Renders (and caches, via the file endpoint's own path) each criterion's
    ``p{n}.<slug>.*`` layers on every item it has regions on, then picks, from
    what is on disk afterwards: the text layers those criteria read, the base
    images of the items they have regions on, and those layers. regions.json
    reduced to the criteria and the scoped manifest are generated for the zip
    — the stored files are never touched.
    """
    data = _load_regions(job_id)
    names = _names_for_slugs(data, slugs)
    labeler = FileLabeler(
        data, (artifacts_store.store.read_json(job_id, "manifest.json") or {}).get("items"),
    )

    layer_names: set[str] = set()
    region_items: set[int] = set()
    for name in names:
        slug = labeler.name_to_slug[name]
        own = labeler.region_items.get(name, set())
        region_items |= own
        for n in sorted(own & labeler.image_items):
            for fmt, _ in LAYER_FILE_SUFFIXES:
                layer_names.add(layer_name(fmt, slug, n))
                _criterion_layer_bytes(job_id, data, slug, n, fmt)

    wanted = set(names)
    keep: list[str] = []
    for entry in artifacts_store.store.list(job_id):
        label = labeler.label(entry["name"])
        if label["kind"] == "text" and wanted & set(label["criteria"]):
            keep.append(entry["name"])
        elif label["kind"] == "base" and label["item"] in region_items:
            keep.append(entry["name"])
        elif entry["name"] in layer_names:
            keep.append(entry["name"])

    manifest, _ = _labelled_manifest(job_id)
    reduced = {**data, "criteria": {
        n: e for n, e in (data.get("criteria") or {}).items() if n in wanted
    }}
    extra = {
        "regions.json": json.dumps(reduced, ensure_ascii=False),
        "manifest.json": json.dumps(
            _scoped_manifest(job_id, manifest, labeler, names, slugs), ensure_ascii=False
        ),
    }
    return keep, extra
