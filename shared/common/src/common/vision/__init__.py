"""
common.vision — say *where*, then draw it.

A detector, an OCR line, a PDF text hit, and (later) a vision model all know
where on a page they found something, and all of them used to throw that away.
This package is the shared vocabulary for keeping it: one region type, one
coordinate contract, three render formats, and a per-job file store to put
them in.

    Region / PageGeometry     a finding and the page frame it is expressed in.
                              Regions are ALWAYS in original page pixels; the
                              geometry carries the ≤1000-px working scale (and
                              a PDF page's size in points) needed to get there.

    geometry.*                the transforms between the four spaces: working
                              image, original page, PDF points, and the 0–1000
                              grid a vision model answers on. Plus ``iou`` for
                              cross-checking two producers' boxes, and
                              ``normalize_region`` + ``center_distance`` for
                              comparing boxes on two DIFFERENT pages (each as
                              a fraction of its own page).

    slugify_criterion         criterion name → a stable file/id/query handle
                              with a 4-hex hash of the exact name, so
                              ``has faces`` and ``Has Faces!`` cannot collide.
    criterion_color /         one hue per criterion (hashed, stable across
    stroke_for                pages and formats); stroke style per source —
                              solid cv/detector/pdf-text, dashed ocr, dotted
                              llm, double diff, heavy solid manual (a region
                              a person supplied).

    render_svg                overlay whose viewBox is the original page, one
                              ``<g id="c-<slug>">`` per criterion so a client
                              can toggle criteria inside the file.
    render_png_layer          transparent RGBA PNG the size of the page — the
                              literal "Photoshop layer".
    render_preview            the page with the layer burned in, JPEG.

    draw_grid_overlay /       question aids drawn on an image a vision model
    draw_marks_overlay        is ASKED about, never stored: a labelled 0-1000
                              coordinate grid, or numbered outlines on boxes
                              something measured (OCR lines) for it to pick.

    encode_image_to_base64 /  an image as bytes for a model message or an
    encode_png / encode_jpeg  upload: base64 JPEG, PNG, JPEG at a quality
                              (``codec``; OpenCV, imported at call time).

    draw_regions              a SECOND opinion on the same geometry: regions
                              re-drawn onto the original page with a caption
                              per region (score, verdict, attempt, source).
                              For review tooling that has to be able to
                              disagree with the service's own preview.

    ArtifactStore             one directory per job: write / list / open /
                              delete / zip, a manifest, a byte cap with a
                              defined drop order, and a TTL sweeper that also
                              prunes job rows.

Typical flow::

    geom = PageGeometry(page=0, width=3024, height=4032, working_scale=0.3307)
    regions = [rescale_region(r, geom.working_scale, geom) for r in detector_out]

    store = ArtifactStore("/data/artifacts", max_bytes=50_000_000)
    store.write_json(job_id, "regions.json", {...})
    store.write(job_id, "p0.svg", render_svg(geom, regions))
    store.write(job_id, "p0.layer.png", render_png_layer(geom, regions))
    store.enforce_cap(job_id)

Dependencies: the model, geometry, palette and store modules are pure stdlib.
``render_png_layer`` / ``render_preview`` need Pillow (already in the
``documents`` extra) and import it at call time, so a consumer that only wants
regions and SVG pays nothing for it. Nothing here imports OpenCV or numpy,
except the ``codec`` encoders, which import OpenCV at call time (the ``vision``
extra).
"""

from .annotate import (
    annotate_to_jpeg,
    default_label,
    draw_regions,
    geometry_for_image,
    is_rejected,
    regions_from_json,
    safe_text,
)
from .codec import (
    encode_image_to_base64,
    encode_jpeg,
    encode_png,
)
from .grid_overlay import (
    DEFAULT_GRID_STEP,
    draw_grid_overlay,
)
from .marks_overlay import (
    MARK_COLOURS,
    draw_marks_overlay,
)
from .geometry import (
    DEFAULT_GRID,
    box_region,
    center_distance,
    clamp_points,
    grid_to_pixels,
    iou,
    normalize_region,
    pixels_to_grid,
    pixels_to_points,
    points_to_pixels,
    rescale_region,
    scale_points,
    to_original,
    to_working,
)
from .model import (
    REGION_SOURCES,
    PageGeometry,
    Region,
    RegionKind,
    RegionSource,
)
from .palette import (
    criterion_color,
    dasharray,
    legend_entries,
    slugify_criterion,
    stroke_for,
)
from .render import (
    PREVIEW_QUALITY,
    render_png_layer,
    render_preview,
    render_svg,
    stroke_width,
)
from .store import (
    CONTENT_TYPES,
    MANIFEST_NAME,
    REGIONS_NAME,
    ArtifactStore,
    build_manifest,
    content_type_for,
    expires_at,
)

__all__ = [
    # model
    "PageGeometry",
    "Region",
    "RegionKind",
    "RegionSource",
    "REGION_SOURCES",
    # codec
    "encode_image_to_base64",
    "encode_jpeg",
    "encode_png",
    # grid overlay
    "DEFAULT_GRID_STEP",
    "draw_grid_overlay",
    # marks overlay
    "MARK_COLOURS",
    "draw_marks_overlay",
    # geometry
    "DEFAULT_GRID",
    "box_region",
    "center_distance",
    "clamp_points",
    "grid_to_pixels",
    "iou",
    "normalize_region",
    "pixels_to_grid",
    "pixels_to_points",
    "points_to_pixels",
    "rescale_region",
    "scale_points",
    "to_original",
    "to_working",
    # palette
    "criterion_color",
    "dasharray",
    "legend_entries",
    "slugify_criterion",
    "stroke_for",
    # render
    "PREVIEW_QUALITY",
    "render_png_layer",
    "render_preview",
    "render_svg",
    "stroke_width",
    # annotate
    "annotate_to_jpeg",
    "default_label",
    "draw_regions",
    "geometry_for_image",
    "is_rejected",
    "regions_from_json",
    "safe_text",
    # store
    "ArtifactStore",
    "CONTENT_TYPES",
    "MANIFEST_NAME",
    "REGIONS_NAME",
    "build_manifest",
    "content_type_for",
    "expires_at",
]
