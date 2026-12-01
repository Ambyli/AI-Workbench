"""What an assess result's criterion entries carry (API.md § Result shape).

``ENTRY_KEYS`` -- the keys every criterion entry carries, whatever its type
or status. Shared by ``test_classifier_endpoint.py``, which checks the API's
real results against it, and ``test_api_schemas.py``, which checks that
``classifier.schemas.json``'s ``criterion_entry`` declares exactly these
keys.

``whole_only_keys`` -- what tells a ``detail``'s two shapes apart. Shared by
``test_api_schemas.py``, which builds the published schema's selector from it
(``detail_selectors``), and ``test_result_specs.py``, whose ``_check`` tells
the shapes apart the same way.

``answer_type_of_entry`` -- the unit a criterion entry was judged in
(``rating`` / ``hits`` / ``label``): its ``options_used.answer.type`` (llm and
text always carry it), else ``rating`` (cv, detector). A text hits mean /
sum builds a whole match record (``from`` null), never the stable-keys shape —
the shape choice reads it (``test_result_specs.py``).

Each is defined once here so the schema and the tests cannot drift apart.
"""

ENTRY_KEYS = frozenset({
    "status", "type", "key", "method", "scored", "score", "verdict", "confidence",
    "reason", "detail", "regions", "regions_truncated", "artifacts",
    "localization", "options_used", "error", "complete", "aggregate_used", "items",
})


def whole_only_keys(spec) -> list:
    """The keys only a WHOLE detail carries -- required, neither stable nor
    rebuilt (a `mean` keeps those) -- in declaration order: what tells the
    full shape (``detail_<type>``) from the stable-keys one
    (``detail_<type>_mean``), which is closed and lacks every one of them.

    A detail with an ``aggregate`` block and none of these keys is in the
    stable-keys shape; any other is whole. Never tell them apart by the
    aggregate's rule alone: which shape a result gets follows both levels'
    rules and whether the answer has a verdict -- never ``score``
    (``analysis.aggregate.aggregate_level``).

    ``spec`` is a type's ``analysis.result_specs.ResultSpec``.
    """
    kept = spec.stable() | spec.rebuilt() | {"metric", "value", "aggregate"}
    return [key for key in spec.fields if key in spec.required() and key not in kept]


def answer_type_of_entry(entry) -> str:
    """The answer type a criterion entry was judged in (ZT-603 phase 3b): ``rating``,
    ``hits`` or ``label`` — ``options_used.answer.type``, else ``rating`` (cv, detector)."""
    answer = (entry.get("options_used") or {}).get("answer")
    return answer["type"] if isinstance(answer, dict) and answer.get("type") else "rating"
