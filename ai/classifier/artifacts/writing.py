"""Writing a job's artifact directory: geometry, text, base images, manifest."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from common.vision import PageGeometry, Region, build_manifest, render_preview, slugify_criterion

from artifacts import _budget
from artifacts import settings as artifacts_settings
from artifacts import store as artifacts_store
from artifacts import textlayer as artifacts_textlayer
from artifacts._labelling import FileLabeler
from artifacts.naming import REFERENCES_NAME, artifact_url, base_image_name, layer_name
from artifacts.settings import LAYER_FILE_SUFFIXES, PREVIEW_JPEG_QUALITY, REGION_LAYER_FORMATS
from service.log import logger

if TYPE_CHECKING:
    from api.schemas import CriterionInput


@dataclass
class ItemInfo:
    """What the writers need to know about one item — plain data, so this
    package never imports ``analysis``."""

    item: int
    document: int
    page: int
    filename: str
    geometry: Optional[PageGeometry]
    image_bgr: Any = None

    def as_map_entry(self) -> dict[str, Any]:
        return {"document": self.document, "page": self.page, "filename": self.filename}


def prepare_job_dir(job_id: str) -> None:
    """A re-run of the same job id must not inherit stale files."""
    artifacts_store.store.delete(job_id)


def write_references_json(job_id: str, payload: dict[str, Any]) -> None:
    """Write ``references.json``. JSON is in the store's never-dropped set."""
    artifacts_store.store.write_json(job_id, REFERENCES_NAME, payload)


def _regions_json(
    job_id: str,
    items: list[ItemInfo],
    region_map: dict[str, list[Region]],
    criteria: list[CriterionInput],
    detector: Optional[dict],
    localizations: dict[str, dict],
    text_names: dict[str, list[str]],
) -> dict:
    """The canonical ``regions.json``: keyed by criterion, not a flat list.

    ``pages`` holds one frame per item with an image (its ``page`` is the
    item index); the filtered renderer reads the frame from it.
    """
    types = {c.name: c.type for c in criteria}
    entries: dict[str, dict] = {}
    for name, regions in region_map.items():
        sources = sorted({r.source for r in regions})
        entries[name] = {
            "slug": slugify_criterion(name),
            "type": types.get(name, "llm"),
            "sources": sources,
            "count": len(regions),
            "regions": [r.as_dict() for r in regions],
            "localization": localizations.get(name),
            "text_layers": text_names.get(name, []),
        }
    return {
        "job_id": job_id,
        "pages": [i.geometry.as_dict() for i in items if i.geometry is not None],
        "items": {str(i.item): i.as_map_entry() for i in items},
        # Which detector produced the source="detector" regions below, on
        # what device, and what it cost. Null when it was not used.
        "detector": detector,
        "criteria": entries,
    }


def _item_layers(job_id: str, info: ItemInfo, present: set[str]) -> dict[str, str]:
    """The combined layer URLs for one item — {} when it has no image."""
    if info.geometry is None:
        return {}
    return {
        fmt: artifact_url(job_id, layer_name(fmt, page=info.item))
        for fmt, _ in LAYER_FILE_SUFFIXES
        if fmt != "preview" or base_image_name(info.item) in present
    }


def write_job_artifacts(
    job_id: str,
    items: list[ItemInfo],
    region_map: dict[str, list[Region]],
    criteria: list[CriterionInput],
    *,
    localizations: Optional[dict[str, dict]] = None,
    detector: Optional[dict] = None,
    text_refs: Optional[dict[str, list[dict]]] = None,
    notes: Optional[list[str]] = None,
) -> tuple[dict, dict[str, Optional[dict]]]:
    """Write regions.json, the base images and the manifest; describe them.

    The text layers are already there (written while the units ran). Order
    matters: files first, THEN the byte cap, THEN the manifest from what
    survived — so the manifest can never promise a file the cap removed.

    Args:
        job_id:        Directory name under CLASSIFIER_ARTIFACT_DIR.
        items:         Every item, in global order.
        region_map:    ``{criterion name: [Region, ...]}`` in original pixels,
                       each region's ``page`` its item; every criterion has an
                       entry, empty or not.
        criteria:      The request's criteria.
        localizations: ``{name: localization}`` from the LLM loop (merged
                       across items when there are several).
        detector:      What the detector did, or None when unused.
        text_refs:     ``{name: [{"item" | "document", "key", "name",
                       "source", "chars"}, ...]}`` — every text layer each
                       criterion's units used.
        notes:         Caller-facing sentences for the manifest.

    Returns:
        ``(artifacts_block, {criterion name: artifacts block or None})``.
    """
    localizations = localizations or {}
    text_refs = text_refs or {}
    text_names = {name: [r["name"] for r in refs] for name, refs in text_refs.items()}

    regions_doc = _regions_json(job_id, items, region_map, criteria, detector,
                                localizations, text_names)
    artifacts_store.store.write_json(job_id, "regions.json", regions_doc)
    for info in items:
        if info.geometry is not None and info.image_bgr is not None:
            rgb = info.image_bgr[:, :, ::-1]  # the renderer wants RGB, OpenCV holds BGR
            artifacts_store.store.write(
                job_id,
                base_image_name(info.item),
                render_preview(rgb, info.geometry, [], quality=PREVIEW_JPEG_QUALITY),
            )

    cap = _budget.per_item_cap() * max(1, len(items))
    dropped = artifacts_store.store.enforce_cap(job_id, max_bytes=cap)
    if dropped:
        logger.warning(
            "write_job_artifacts: job %s exceeded its cap (%d items × "
            "CLASSIFIER_ARTIFACT_MAX_BYTES %d) — dropped %s",
            job_id, len(items), _budget.per_item_cap(), dropped,
        )

    manifest = build_manifest(
        job_id,
        files=artifacts_store.store.list(job_id),
        page_geometry=[i.geometry.as_dict() for i in items if i.geometry is not None],
        options={
            "layers": (
                sorted(REGION_LAYER_FORMATS) if any(i.geometry for i in items) else []
            ),
            "layers_rendered": "on first fetch, then cached in this directory",
            "byte_cap": {"per_item": _budget.per_item_cap(), "items": len(items), "total": cap},
        },
        criteria={
            name: {
                "slug": slugify_criterion(name),
                "count": len(regions),
                "sources": sorted({r.source for r in regions}),
                "text_layers": text_names.get(name, []),
            }
            for name, regions in region_map.items()
        },
        ttl_hours=artifacts_settings.JOB_TTL_HOURS,
        notes=list(notes or []),
        dropped=dropped,
    )
    # The item map: n → where the page came from. Added here rather than to
    # common.vision.build_manifest, which knows nothing about documents.
    manifest["items"] = {str(i.item): i.as_map_entry() for i in items}
    labeler = FileLabeler(regions_doc, manifest["items"])
    manifest["files"] = labeler.describe(job_id, manifest["files"])
    artifacts_store.store.write_json(job_id, "manifest.json", manifest)

    files = artifacts_store.store.list(job_id)
    present = {f["name"] for f in files}
    item_layers = {i.item: _item_layers(job_id, i, present) for i in items}
    artifacts = {
        "dir": str(artifacts_store.store.dir_for(job_id)),
        # Labelled by the same FileLabeler the manifest endpoint uses.
        "files": labeler.describe(job_id, files),
        "items": [
            {"item": i.item, "layers": item_layers[i.item]}
            for i in items if item_layers[i.item]
        ],
        "zip_url": f"/jobs/{job_id}/artifacts.zip",
        "total_bytes": sum(f["bytes"] for f in files),
        "expires_at": manifest["expires_at"],
        "dropped": dropped,
        "notes": list(notes or []),
    }
    per_criterion = {
        name: _criterion_artifacts(job_id, name, regions, text_refs.get(name, []), item_layers)
        for name, regions in region_map.items()
    }
    logger.info(
        "write_job_artifacts: job %s holds %d file(s), %d bytes, %d item(s), "
        "%d criteria with regions",
        job_id, len(files), artifacts["total_bytes"], len(items),
        sum(1 for r in region_map.values() if r),
    )
    return artifacts, per_criterion


def _criterion_artifacts(
    job_id: str,
    name: str,
    regions: list[Region],
    text_refs: list[dict],
    item_layers: dict[int, dict[str, str]],
) -> Optional[dict]:
    """The per-criterion ``artifacts`` block, or None when there is nothing.

    Two independent halves:

      * geometry, when the criterion has regions: ``regions_url``, and one
        ``items`` entry per item the criterion found something on — that
        item's layer URLs filtered to this criterion (``p{n}.svg?criterion=
        <slug>``, rendered on first fetch) plus ``attempts``, one per
        enforcement-loop attempt with a drawable box on that item, each
        carrying ``&attempt=<n>`` so a REJECTED box can be looked at alone.
      * ``text``, when the criterion used text layers: one link per layer
        (per item, or per document for scope "document"). The text itself is
        never inlined — it can be a whole contract.
    """
    block: dict[str, Any] = {}
    if regions:
        slug = slugify_criterion(name)
        block["slug"] = slug
        block["regions_url"] = f"{artifact_url(job_id, 'regions.json')}?criterion={slug}"
        entries = []
        for item in sorted({r.page for r in regions}):
            layers = item_layers.get(item) or {}
            if not layers:
                continue
            on_item = [r for r in regions if r.page == item]
            numbered = [
                r for r in on_item
                if r.source == "llm" and isinstance(r.attrs.get("attempt"), int)
            ]
            attempts = [
                {
                    "attempt": region.attrs["attempt"],
                    "accepted": bool(region.attrs.get("accepted")),
                    **{
                        fmt: f"{url}?criterion={slug}&attempt={region.attrs['attempt']}"
                        for fmt, url in layers.items()
                    },
                }
                for region in sorted(numbered, key=lambda r: r.attrs["attempt"])
            ]
            entries.append({
                "item": item,
                "count": len(on_item),
                "layers": {fmt: f"{url}?criterion={slug}" for fmt, url in layers.items()},
                "attempts": attempts,
            })
        block["items"] = entries
    if text_refs:
        block["text"] = [artifacts_textlayer.text_link(job_id, ref) for ref in text_refs]
    return block or None
