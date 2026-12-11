"""What the classifier asks the models and how it believes them, plus the loop. The registry
is the ``models`` package (one ``ModelSpec`` per entry — what every prompt builder and every
request is addressed to), the transport and the calls are ``inference``, each request's usage
row is ``usage``.

    prompts.py   the wording: the single-criterion scoring prompt (the
                 rubric from ``config.HINT_RUBRICS``, the document-text block)
                 and the enforcement loop's two small prompts, which live next
                 to it so they cannot drift from it.
    client.py    a hits answer's readout (``call_hits_readout``: the first
                 readout and its prefilled continuations, through
                 ``inference.reading``'s request path).
    validate.py  believing the answer only so far: find the criterion's answer,
                 clamp it, recompute the verdict from the clamped score (a
                 label answer: match its label, ``label_validator``; a hits
                 answer: a whole-number count, ``hits_validator``; a value
                 answer: its format's value, ``value_validator``).
    answers.py   answers (``options.answer`` rating / hits / label + kind / value):
                 the request models and their checks, the canonical
                 resolved form, the readout schemes (a label's letters /
                 digits / number codes; a hits count's one digit or number
                 with prefilled continuations), the readouts' rating (a value's
                 written answer read and rated),
                 aggregation and the ``@answer_spec`` declarations
                 ``GET /answer-types`` serves — pure, imported by
                 ``prompts``, ``validate``, ``api`` and ``analysis``.
    boxes.py     not believing it at all: ask -> validate -> refine (on a
                 grid, or by numbered OCR-line marks) -> verify by crop ->
                 retry, the bounding-box enforcement loop.

IMAGES PER PROMPT. Every prompt builder here takes ONE image — the page, a
crop, or (selection) the candidate — except the scoring prompt when the
request's references guide it, which puts up to the model's
``max_images_per_prompt`` - 1 example images before the candidate.
muse-glimmer is served with ``--limit-mm-per-prompt '{"image": 3}'`` for
that, and its registry entry must match it (see ``llm.prompts``).

Nothing is re-exported. A caller imports the submodule it means —
``from llm import client as llm_client`` — so that a script rebinding
``llm.client.call_hits_readout`` (``bin/confidence_calibration.py``) replaces the ONE
object every caller reaches, rather than one of two aliases.
"""
