"""References: stored, reviewed examples the vision model is shown as guidance.

A reference is ONE page — a photo (JPEG/PNG/HEIC/HEIF/AVIF), an SVG, or one
page of a PDF — with the criteria asked of it, the answer each one gave (and
should give), and where on the page the feature is. Creating one runs it as a
job (``jobs.runners.run_reference``): every criterion runs as sent (unless the
``from_job`` it was saved from answered and located it), its whole result is
kept as ``observed`` and its answer becomes the ``expected`` answer key;
supplied regions are kept, the rest located by the pipeline. After that its
page and criteria never change; PATCH edits its title, description and tags,
and each criterion's key, expected answer and regions
(``api.references.patch_reference``).

    model.py     the Reference row, the record's shape, the id grammar, the
                 file-name grammar, which criteria the model answers
                 (``guides``) and which entries are examples for a
                 criterion (``fit`` — the same answer type and kind, a
                 choice / levels' label set, a value's format).
    store.py     ``ReferenceRegistry`` (the ``reference_examples`` table in
                 the classifier-db Postgres) and the reference file store — a
                 ``common.vision.ArtifactStore`` rooted at
                 CLASSIFIER_REFERENCE_DIR that nothing sweeps — plus the
                 startup reconcile and the gauges.
    resolve.py   an /assess request's ``references`` against the store, at
                 submit: unknown / not-ready ids, inherited criteria, which
                 examples guide which criterion — the plan the worker follows
                 (``analysis.references.JobReferences``), and the ``auto``
                 candidate pool.
    finalize.py  observed answers + supplied regions → the record (the
                 expected answer written from what was observed; supplied
                 regions beat located ones; no region means the whole page).
    render.py    the files: page.jpg, working.jpg, and one composite
                 ``c.<slug>.jpg`` per criterion the model answers — the
                 working image with that criterion's regions drawn, which is
                 the exact image an example shows the model.

Layering: this package sits beside ``cv`` / ``llm`` / ``artifacts`` — it may
import ``config``, ``api.schemas``, ``cv`` and ``common``, and must never
import ``analysis`` or ``llm``. The runner (``jobs.runners``) is what joins it
to the pipeline: it hands this package plain data (arrays, outcome dicts),
never a pipeline object.
"""
