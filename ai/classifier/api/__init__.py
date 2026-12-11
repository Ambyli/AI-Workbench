"""The HTTP layer: request shapes, endpoint handlers, and nothing else.

    schemas.py           the Pydantic models every endpoint validates against
                         (AssessRequest and the dry run's AssessValidateRequest
                         on their shared base CriteriaRequest, CriterionInput,
                         DocumentInput).
    criterion_options.py the per-type options models, their defaults and caps.
    criterion_specs.py   specs(): every criterion type's result spec, the four
                         declaring evaluators imported.
    assess.py            POST /assess — JSON or multipart, one model; POST
                         /assess/validate, its dry run (no document, no job).
    introspection.py     GET /models, /criterion-types, /hints, /answer-types,
                         /cv-detectors, /document-kinds, /health.
    artifacts.py         the four /jobs/{id}/artifacts routes, and the lazy
                         layer renderer behind them.
    reference_schemas.py ReferenceRequest / ReferencePatch — POST and PATCH
                         /references.
    references.py        the /references routes: save a worked example (a
                         "reference" job builds it), list, read, edit, delete.

Each handler module exposes a ``router`` that ``main`` mounts; ``artifacts``
exposes a factory instead, because every one of its routes has to look the job
up first.

Deliberately NOTHING is imported here. ``analysis`` and ``jobs`` import
``api.schemas`` (and ``api.criterion_options``) at run time, so a router import
in this file would close a cycle back through ``jobs``. (``artifacts.writing`` and
``documents.receipt`` name ``api.schemas`` in annotations only, under
``TYPE_CHECKING``; ``documents.decoding`` imports ``api.references`` inside the
one function that raises its 400.) Import the submodule you mean.
"""
