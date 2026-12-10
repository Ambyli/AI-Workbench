"""Call labels and kinds: _KIND_PREFIXES (the dispatch table, row order is behaviour), CALL_KINDS,
call_kind.
"""

from __future__ import annotations

# label prefix -> call kind. The callers' labels are "score/<name>",
# "score/<name>/ref<k>", "fast/<name>" (a readout, inference.reading.call_readout — a hits
# or label answer's first readout included — and a value answer's written answer,
# inference.reading.call_written), "fast_reversed/<name>" (a debiased
# label answer's second readout, its labels listed in reverse — kind fast like
# the first; its own first segment, so a criterion NAMED "reversed/x", whose
# readout is "fast/reversed/x", never reads as one), "resolve/<name>#<k>" (a hits
# readout's prefilled continuation, llm.client.call_hits_readout — never measured, not a
# scoring kind), "escalate/<name>" (an adaptive criterion's
# reasoned scoring call on the escalation model), "answer/<name>" (a hits, label
# or value answer's reasoned call, llm/answers.py), "escalate_answer/<name>" (an
# adaptive hits, label or value answer's reasoned call on the escalation model — its own
# prefix, so a rating criterion named "answer/x" never reads as one),
# "bbox/<name>#<n>", "refine/<name>#<n>" (the marks refine's
# "refine/marks/<name>#<n>" too), "verify/<name>#<n>" (the box loop, reasoned),
# "bbox_fast/<name>#<n>" (its fast ask), "refine_fast/<name>#<n>" and
# "refine_marks_fast/<name>#<n>" (its fast grid / marks refine),
# "verify_fast/<name>#<n>" and "verify_partial_fast/<name>#<n>" (its fast
# verify's two readouts — options.boxes.mode "fast", llm/boxes.py; each fast
# prefix its own first segment, so a reasoned criterion NAMED "fast/x" never
# reads as a fast kind), "reference/select#<item>" and "reference/describe"; a
# label that matches none of them is "other". A new call site picks one of
# these prefixes (or adds a row here, AHEAD of any more generic prefix it
# shares) so its tokens are attributed. Two prefixes may share a kind.
_KIND_PREFIXES: tuple[tuple[str, str], ...] = (
    ("fast/", "fast"),
    ("fast_reversed/", "fast"),
    ("resolve/", "resolve"),
    ("escalate/", "escalate"),
    ("escalate_answer/", "escalate_answer"),
    ("score/", "score"),
    ("answer/", "answer"),
    ("bbox/", "ask"),
    ("refine/", "refine"),
    ("verify/", "verify"),
    ("bbox_fast/", "fast_ask"),
    ("refine_fast/", "fast_refine"),
    ("refine_marks_fast/", "fast_refine"),
    ("verify_fast/", "fast_verify"),
    ("verify_partial_fast/", "fast_verify"),
    ("reference/select", "select"),
    ("reference/describe", "describe"),
)
# Each kind once, in table order (two prefixes may share a kind).
CALL_KINDS: tuple[str, ...] = tuple(dict.fromkeys(kind for _, kind in _KIND_PREFIXES)) + ("other",)


def call_kind(label: str) -> str:
    """The low-cardinality call kind for a caller's ``label``."""
    for prefix, kind in _KIND_PREFIXES:
        if (label or "").startswith(prefix):
            return kind
    return "other"
