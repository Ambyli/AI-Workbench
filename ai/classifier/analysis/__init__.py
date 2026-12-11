"""Document analysis: documents in, one result per criterion out.

The package the whole service is arranged around. A request's documents are
split into ITEMS — every page of every document — and the unit of work is
(criterion, item). ``pipeline`` is the orchestration; every step's work lives
in a sibling:

    context.py       what every unit on one item shares, computed once,
                     read-only — including the text layers, memoised per item
                     and OCR setting — and the per-document grouping
    outcome.py       the one shape every evaluator (and aggregate) returns
    cv_eval.py       the `cv` evaluator: one OpenCV detector (or its fallback)
    text_eval.py     the `text` evaluator: deterministic search of a text layer
                     (one page, or a document's pages joined)
    llm_eval.py      the `llm` evaluator: one scoring call (or its reference-
                     guided calls, combined), then maybe boxes
    references.py    a job's reference plan: which examples guide which
                     criterion, their images, the result block — and the
                     reference page's description call
    detector_eval.py the `detector` evaluator: the open-vocabulary service
    scheduler.py     (criterion, item) units, per-item dependency gating, the
                     per-job unit cap, error isolation
    aggregate.py     pages -> per document -> per request, per criterion
    weighting.py     the weighted score (per item, and overall), and whether
                     it is complete
    pipeline.py      analyze_document

Bytes to a Document, OCR and the working image are the ``documents`` package
(``documents.loading``, ``documents.ocr``, ``documents.scaling``).

Layering: this package may import ``cv``, ``llm``, ``detector`` and the
infrastructure packages (``models``, ``inference``, ``usage``, ``documents``,
``artifacts``). Of those, only ``documents.joining`` names ``analysis.context``,
in annotations only (under ``TYPE_CHECKING``).

Nothing is re-exported: a caller imports the step module that defines what it
uses (``from analysis import pipeline`` → ``pipeline.analyze_document``).
"""
