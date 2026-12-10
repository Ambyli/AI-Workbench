# `artifacts`

A job's artifact directory (was regions/): the store, the file-name grammar, the byte cap, the writer, text-layer files, the layer renderer, the read side GET /jobs/{id}/artifacts serves, the TTL sweeper.

## Modules

| Module | What it holds |
|---|---|
| `_budget.py` (internal to the package) | The byte cap: per_item_cap, job_byte_cap. |
| `_labelling.py` (internal to the package) | FileLabeler (file -> kind / format / item / document) and labeler_for. |
| `_rendering.py` (internal to the package) | render_layer (the one layer renderer) and visible_regions (what an unfiltered layer shows). |
| `inlining.py` | inline_regions — the capped inline copy of a criterion's regions in the result. |
| `metrics.py` | classifier_artifact_bytes / classifier_artifact_dirs. |
| `naming.py` | The artifact file-name grammar both ways: layer_name, base_image_name, artifact_url, REFERENCES_NAME, and the parsers — LAYER_FILE_RE and FORMAT_FOR_SUFFIX (the labeler's and the routes'), _BASE_FILE_RE and _TEXT_FILE_RE (the labeler's), TEXT_TXT_RE (the routes'). |
| `serving.py` | The read side of GET /jobs/{id}/artifacts: the 410 rule, regions.json / geometry / slug lookups, filters, render-and-cache, the scoped manifest and zip (moved out of api/; it still raises fastapi's HTTPException). |
| `settings.py` | ARTIFACT_DIR, ARTIFACT_SWEEP_INTERVAL_S, ARTIFACT_MAX_BYTES, JOB_TTL_HOURS, INLINE_REGIONS_MAX, REGION_LAYER_FORMATS, PREVIEW_JPEG_QUALITY, LAYER_FILE_SUFFIXES. |
| `store.py` | `store`, the process-wide job ArtifactStore (the test seam: tests replace artifacts.store.store). |
| `sweeping.py` | ArtifactSweeper (the periodic TTL sweep), delete_artifacts_for_job and the gauges refresh. |
| `textlayer.py` | Text-layer files: item_text_file / document_text_file names, text_layer_payload, write_text_layer, text_link. |
| `writing.py` | Writing a job's artifacts: ItemInfo, prepare_job_dir, write_job_artifacts (regions.json, base images, manifest), write_references_json. |

## Environment variables

- CLASSIFIER_ARTIFACT_DIR
- CLASSIFIER_ARTIFACT_SWEEP_INTERVAL_S
- CLASSIFIER_ARTIFACT_MAX_BYTES
- CLASSIFIER_INLINE_REGIONS_MAX
- JOB_TTL_HOURS

## Rules

- The artifact byte cap never drops the evidence (regions.json, manifest.json, text.*.json, the SVGs)

## From regions/__init__.py

Regions: turning "where did you find it" into files and result fields.

The package reads geometry OFF the outcomes the evaluators already produced
and only ever ADDS keys, which is why storing regions can never move a score
or flip a verdict. Every job writes its directory; the rendered layers are
produced lazily by ``artifacts.serving`` (for ``api.artifacts``' routes)
through ``artifacts._rendering.render_layer``.

    store.py       the one ``common.vision.ArtifactStore`` instance for the
                   process — the routes, the writers, the delete hook and the
                   sweeper all share it, so the byte cap lives in one place.
    _rendering.py  what a layer shows, and the one layer renderer;
    inlining.py    the inline copy that goes into a result.
    writing.py     the writers: regions.json, the base image, the manifest,
                   the per-criterion ``artifacts`` blocks (the
                   ``text.<key>.json`` text layers: textlayer.py).
    sweeping.py    the TTL: the background task, the DELETE /jobs/{id} hook, and
                   the disk gauges.

Nothing here imports ``analysis`` — the dependency runs the other way, which
is what keeps the step additive.

Submodules are imported explicitly (``from artifacts.writing import ...``) so
that ``api`` can stay above this package without an import cycle.

## From regions/artifacts.py

One directory per job under CLASSIFIER_ARTIFACT_DIR. EVERY job writes it,
and it holds only what cannot be re-derived.
A job has ITEMS (every page of every document), and the GLOBAL item index n
is the page index everything here uses, so the shared vision code needs no
notion of documents:

    regions.json          the canonical geometry, keyed BY CRITERION rather
                          than as a flat list — which is what makes "give me
                          the artifact for this criterion" a lookup, not a
                          filter. Every region carries ``page = n``; ``pages``
                          holds one frame per item that has an image.
    text.p{n}.<key>.json  one per item and distinct text layer, written by the
                          item's OCR memo the moment the layer exists (see
                          ``analysis.context``): the exact string
                          ``match_text`` searched on that page, where it came
                          from, and its OCR lines.
    text.d{i}.<key>.json  a document-scope ``text`` search's joined text —
                          document i's pages, in order, as one string — with
                          the segment map back to each page.
    p{n}.base.jpg         the un-annotated page, for an item with an image:
                          every preview of that page (combined or filtered) is
                          composited from it.
    manifest.json         what is in the directory, ``items`` (n → document,
                          page, filename), and which criterion used which
                          text layers.
    references.json       only when the request listed references: the plan,
                          and which composite went into which guided call
                          (``analysis.references.JobReferences.artifact``).
                          JSON, so the byte cap never drops it.

The SVG / PNG / preview LAYERS are not written here at all: ``artifacts.serving``
renders them from regions.json on first fetch and caches them into the same
directory (``p{n}.svg``, ``p{n}.<slug>.layer.png``, …), so a job that nobody
looks at costs a JSON file and a JPEG per page.

**The byte cap is per item.** CLASSIFIER_ARTIFACT_MAX_BYTES is multiplied by
the job's item count (``job_byte_cap``), so a twenty-page PDF gets twenty
times a photo's allowance.

    prepare_job_dir()        — clear a stale directory before a job writes (writing).
    text_layer_payload()     — the ``text.p{n}.<key>.json`` body (textlayer).
    write_text_layer()       — write one, cap-safe (JSON is never dropped; textlayer).
    write_job_artifacts()    — regions.json + base images + manifest, and the
                               ``artifacts`` blocks for the result.
    job_byte_cap()           — this job's cap, from its manifest (_budget).
    FileLabeler / labeler_for() — every file's kind / format / item /
                               document / criteria, for the result and the
                               manifest endpoint alike (_labelling).
    render_layer()           — one layer's bytes, for the lazy renderer (_rendering).
    layer_name()             — ``p{n}[.<slug>].<suffix>`` for a format (naming).
    base_image_name()        — ``p{n}.base.jpg`` (naming).

Blocking (file I/O and JPEG encodes), so callers run these in a thread.

Process flow position: ``prepare_job_dir`` / ``write_text_layer`` /
``write_job_artifacts`` are called by ``analysis.pipeline``; ``render_layer``
and ``job_byte_cap`` by ``artifacts.serving``. Nothing here imports ``analysis``.
