"""ARTIFACT_DIR, ARTIFACT_SWEEP_INTERVAL_S, ARTIFACT_MAX_BYTES, JOB_TTL_HOURS, INLINE_REGIONS_MAX,
REGION_LAYER_FORMATS, PREVIEW_JPEG_QUALITY, LAYER_FILE_SUFFIXES.
"""

from __future__ import annotations

import os

from common import env

from service.settings import DATA_DIR

# JOB_TTL_HOURS is the retention window the artifact sweeper enforces
# (artifacts.sweeping): past it, a terminal job's artifact directory AND
# its row are both deleted. A job still pending or processing is never
# swept, however old.
JOB_TTL_HOURS: int = env.env_int("JOB_TTL_HOURS", 24)

# Regions answer "where" — a criterion result's list of boxes/polygons in
# original page pixels, plus the rendered overlays a caller can look at.
# Every job ALWAYS writes regions.json, manifest.json and the page's
# un-annotated base image; the SVG / PNG / preview layers are rendered on
# FIRST FETCH by the artifact endpoint and cached into the job directory.
#
# ARTIFACT_DIR is one directory per job on the classifier_data volume
# (DATA_DIR), beside the payload store. ARTIFACT_SWEEP_INTERVAL_S is how often
# the background sweeper runs; the TTL it enforces is JOB_TTL_HOURS above, which the sweeper
# makes real for the first time — for both directories AND job rows.
#
# ARTIFACT_MAX_BYTES is the cap PER ITEM: a job's directory may hold
# ARTIFACT_MAX_BYTES × its item count (a 20-page PDF gets 20× a photo's
# allowance, since it has 20 base images and 20 sets of layers). When a render
# would exceed it the PNG
# layers are dropped first, then the previews (and the base images kept so a
# FILTERED preview can be re-rendered); regions.json, manifest.json and the
# SVGs are never dropped, and the manifest records what went.
#
# INLINE_REGIONS_MAX is how many regions per criterion are copied into the job
# result itself. Past the cap the inline list is cut and `regions_truncated`
# is set — the complete list is always in regions.json.
ARTIFACT_DIR: str = os.environ.get(
    "CLASSIFIER_ARTIFACT_DIR", os.path.join(DATA_DIR, "artifacts")
)
ARTIFACT_SWEEP_INTERVAL_S: float = env.env_float("CLASSIFIER_ARTIFACT_SWEEP_INTERVAL_S", 600,
                                                  minimum=30.0)
ARTIFACT_MAX_BYTES: int = env.env_int("CLASSIFIER_ARTIFACT_MAX_BYTES", 50000000, minimum=0)
INLINE_REGIONS_MAX: int = env.env_int("CLASSIFIER_INLINE_REGIONS_MAX", 50, minimum=0)

# Rendered layer formats the artifact endpoint can produce (lazily, on first
# fetch).
REGION_LAYER_FORMATS: frozenset[str] = frozenset({"svg", "png", "preview"})

# JPEG quality for `p{n}.preview.jpg` and for the `p{n}.base.jpg` copies kept
# alongside it. The base is what a filtered preview is re-rendered from — the
# burned-in preview cannot be un-burned.
PREVIEW_JPEG_QUALITY: int = 85

# Layer file naming (artifacts.naming, artifacts.serving). Every layer is
# `p{n}.<suffix>`, n being the job's global ITEM index (every page of every
# document, in order — the manifest's `items` map says which document and
# page n is), or `p{n}.<slug>.<suffix>` for one criterion. LAYER_FILE_SUFFIXES maps a format to
# the suffix it is written under, and it is the one table both the lazy
# renderer and the per-criterion `artifacts` URLs are built from.
LAYER_FILE_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("svg", "svg"), ("png", "layer.png"), ("preview", "preview.jpg")
)
