# `results`

The evaluator contract: Outcome / EvaluationError / skipped, the declared result shapes (FieldSpec, ResultSpec, RebuildContext) and the @result_spec registry (root CLAUDE.md 'Result shapes declared beside the producer').

## Modules

| Module | What it holds |
|---|---|
| `evaluation.py` | Outcome (the one result every evaluator and level returns), EvaluationError (a caller-facing unit error), skipped(). |
| `registry.py` | The result-spec registry: register, @result_spec, spec_for (only what the decorators registered; it loads nothing) and registered() (a copy of the registry). Loading every type's spec is api.criterion_specs.specs(). |
| `specification.py` | Declaring a detail: KINDS, FieldSpec, ResultSpec, RebuildContext (what a rebuild combiner receives), with_metric, and the fields every type declares (METRIC_FIELD, VALUE_FIELD, UNIT_FIELD + combine_unit, AGGREGATE_FIELD / AGGREGATE_BLOCK). |

## Environment variables

None.

## Rules

- Result shapes declared beside the producer (@result_spec on each criterion type's evaluator; api.criterion_specs.specs() loads them all — a new type is imported there once)
- The selector reads a detail's own keys, never its rule alone; a key that summarises the members is declared rebuild=<combiner>
- A FieldSpec.kind is one of KINDS; nullable=True marks a value that may be null

## From analysis/result_specs.py

**The standard.** A result shape is declared NEXT TO THE CODE THAT PRODUCES IT
and registers itself under the key its consumers look it up by:

    cv detectors   ``@describes(DetectorSpec(...))`` on each detector function
                   (``opencv.measurement``); the detector REGISTRY is the lookup;
                   served by ``GET /cv-detectors``
    criterion      ``@result_spec(ResultSpec(...))`` (``results.registry``) on each
    types          evaluator's ``evaluate`` (``analysis.llm_eval`` / ``text_eval`` /
                   ``detector_eval`` / ``cv_eval``); registered by type name, the key
                   the aggregator, the scheduler and ``GET /criterion-types`` start
                   from (a result's ``method``)

Every declaration has a test that runs the real producer and compares:
``unit-tests/classifier/test_result_specs.py`` for the types,
``test_cv_measurements.py`` for the detectors.

``results.specification`` holds what the declarations share — ``FieldSpec``,
``ResultSpec``, the four fields every type has (``METRIC_FIELD``,
``VALUE_FIELD``, ``AGGREGATE_FIELD``, ``UNIT_FIELD`` — ``detail.unit``, the unit
the verdict was judged from: ZT-603 phase 3b) and the aggregate block; it defines no
type's shape itself. What an aggregate keeps and rebuilds is ``analysis.result_specs``.

Two keys are common to every type, so a consumer can read the headline number
without knowing which type ran:

    metric   the name of the headline number
    value    that number

``metric_from`` says where it lives: a detail key (``text``: ``count``,
``detector``: ``best_score``), a ``cv`` measurement, or the ``llm`` score (a
choice / levels without ``pass.labels`` has no score, so its ``value`` is
null).
