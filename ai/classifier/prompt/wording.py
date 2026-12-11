"""The scoring call's SYSTEM sentences (role, the source sentences and their text-only twins,
confidence, JSON-only — which every small call's base system prompt ends with too), the DOCUMENT
TEXT heading, the readout's system lines, a reference example's guard / heading / captions.
"""

from __future__ import annotations

# Header for the extracted-text block in the user message. The rubric text
# (config.HINT_RUBRICS) and API.md both refer to the block by this name, so change all three
# together. The block comes BEFORE the rubric and the criterion (prefix
# caching — see llm.prompts.build_llm_prompt), which is why the presence rubric says
# "provided above".
DOCUMENT_TEXT_HEADING: str = "DOCUMENT TEXT (extracted, may contain OCR errors)"

# The scoring system prompt (build_llm_prompt) is SCORING_ROLE_SENTENCE, then
# ONE source sentence saying what the model is given (_source_sentence), then
# SCORING_CONFIDENCE_SENTENCE and JSON_ONLY_SENTENCE — and, on a
# reference-guided call, REFERENCE_SYSTEM_SENTENCE (below).
# The fast readout's (_fast_prompt) shares the role sentence and the image /
# image-and-text / no-image source sentences, swaps the text-only one for
# FAST_TEXT_ONLY_SENTENCE and ends in FAST_SYSTEM_LINE instead of the
# confidence and JSON sentences, so the two prompts cannot drift. Each
# sentence carries its own trailing space except JSON_ONLY_SENTENCE (which ends
# the BASE prompt) and REFERENCE_SYSTEM_SENTENCE (appended after it with a
# leading space). All of it is pinned by hash (unit-tests/classifier/
# test_reference_prompts.py GOLDEN, test_fast_mode.py REASONED_PROMPT_PINS /
# FAST_GOLDEN): change it only on purpose. What stays inline in
# llm.prompts is the user turn built around per-call values — the context
# line, the truncation note, the "Score this one criterion…" instruction —
# and SCORING_SCAFFOLD, the answer contract llm/validate.py parses.
SCORING_ROLE_SENTENCE: str = "You are a document assessment expert. "
# A text-only model (vision: false) on a page that has an image: it reads the
# page's text only. Twin of FAST_TEXT_ONLY_SENTENCE, which differs only in
# "answer 4 (uncertain)" for "say so and score it 5 (uncertain)".
SCORING_TEXT_ONLY_SENTENCE: str = (
    "You are given one page of a document as extracted text only — you cannot see the "
    "page. Judge the criterion from that text; a criterion about how the page LOOKS cannot "
    "be judged from it, so say so and score it 5 (uncertain). The text may be OCR output "
    "and can contain recognition errors — judge meaning, not exact spelling. "
)
# The page image AND its text layer.
SCORING_IMAGE_AND_TEXT_SENTENCE: str = (
    "You are given a document as an image and as extracted text. Use BOTH: the image for "
    "anything visual (legibility, lighting, framing, stamps, signatures) and the text for "
    "anything about content (wording, amounts, dates, clauses). The text may be OCR output "
    "and can contain recognition errors — judge meaning, not exact spelling. "
)
# Text with no page image at all (a .txt / .docx).
SCORING_NO_IMAGE_SENTENCE: str = (
    "You are given a document as extracted text only — it has no page image. Judge the "
    "criterion from that text. It may be OCR output and can contain recognition errors — "
    "judge meaning, not exact spelling. "
)
# The image with no text — and the fallback when there is neither.
SCORING_IMAGE_ONLY_SENTENCE: str = (
    "Analyze the provided image and score it against the criterion. "
)
# The scale of the answer's `confidence` (reasoned only; a readout states none).
SCORING_CONFIDENCE_SENTENCE: str = (
    "Set confidence to a number 0-100: 0 = completely uncertain, 100 = completely certain. "
)
# The last sentence of every BASE system prompt that asks for JSON (a guided
# call's REFERENCE_ / BOX_ / VERIFY_SYSTEM_SENTENCE and a system_line model's
# reasoning line are appended after it): the scoring
# call's, the box loop's ask and verify (build_bbox_prompt,
# build_verify_prompt), config.MARKS_SYSTEM_PROMPT, the describe and the
# selection call's (build_describe_prompt, build_reference_selection_prompt).
JSON_ONLY_SENTENCE: str = "Return ONLY a valid JSON object."

# The text block that separates the examples from what is being scored.
CANDIDATE_HEADING: str = "CANDIDATE — score only this image"

# Said once, beside the examples: what an example is for and what it is not.
REFERENCE_GUARD: str = (
    "The image(s) above are reference examples with known answers, shown so you know "
    "what this criterion means here. Do not reward resemblance the criterion does not "
    "ask about, and do not score the examples."
)

# Appended to a guided scoring call's system prompt, after one space (the
# box loop's BOX_SYSTEM_SENTENCE / VERIFY_SYSTEM_SENTENCE (config.py) are its
# siblings).
REFERENCE_SYSTEM_SENTENCE: str = (
    "Reference examples with known answers come first; score ONLY the image marked "
    "CANDIDATE."
)

# The caption shown before each example image of a guided scoring call (ReferenceExample
# .caption, prompt.exemplar), by the answer type of the example (= the request criterion's — an
# example guides only a criterion it fits, references.model.fit) and, for a rating, its verdict.
# Every reasoned and fast builder takes the same examples, the same guard (REFERENCE_GUARD), the
# same CANDIDATE heading and the same system sentence (REFERENCE_SYSTEM_SENTENCE). Placeholders:
# {criterion} the reference criterion's name, {why} REFERENCE_CAPTION_WHY or "" (no reason — a
# readout's service sentence is never quoted: expected.reason is null for it), {where}
# REFERENCE_CAPTION_WHERE; a rating's {score} (units.rounding.score_text — a FAST prompt prints the
# score − FAST_SCORE_OFFSET, its 0-9 digit scale: stored 8 → "PASS (7)"); a hits {count}
# (REFERENCE_CAPTION_CENSORED when it is a lower bound) and {verdict} — none for a lower bound
# below the request's pass.min —; a label's {label} (the REQUEST criterion's spelling of it:
# llm.answers.spelled_as) and, judged (the REQUEST criterion has pass.labels), {verdict}; a
# value's {value}. Every verdict a
# caption shows is re-judged under the REQUEST criterion's pass block
# (analysis/references.rejudged). The rating captions are what they always were (GOLDEN /
# test_reference_prompts.py); every other is pinned per type and mode
# (test_reference_guidance.py GUIDED_GOLDEN).
REFERENCE_CAPTION_WHERE: dict[bool, str] = {
    False: "the coloured box outlines it",
    True: "the whole image is the example",
}
REFERENCE_CAPTION_WHY: str = ": {reason}"
REFERENCE_CAPTIONS: dict[str, dict[str, str]] = {
    "rating": {
        "PASS": "REFERENCE EXAMPLE — in this reference '{criterion}' was PASS ({score}){why}; "
                "{where}.",
        "MARGINAL": "REFERENCE EXAMPLE — in this reference '{criterion}' was MARGINAL ({score}) — "
                    "a borderline case{why}; {where}.",
        "FAIL": "REFERENCE EXAMPLE — in this reference '{criterion}' was FAIL ({score}) — an "
                "example of what does NOT satisfy the criterion{why}; {where}.",
    },
    "hits": {
        "judged": "REFERENCE EXAMPLE — in this reference '{criterion}' counted {count} "
                  "({verdict}){why}; {where}.",
        # A censored count ("5 or more") below the request criterion's pass.min has no verdict
        # under that line (api/criterion_options.example_verdict).
        "unjudged": "REFERENCE EXAMPLE — in this reference '{criterion}' counted {count}{why}; "
                    "{where}.",
    },
    "label": {
        "judged": "REFERENCE EXAMPLE — in this reference '{criterion}' was '{label}' "
                  "({verdict}){why}; {where}.",
        "unjudged": "REFERENCE EXAMPLE — in this reference '{criterion}' was '{label}'{why}; "
                    "{where}.",
    },
    "value": {
        "found": "REFERENCE EXAMPLE — in this reference '{criterion}' was '{value}'{why}; "
                 "{where}.",
        "not_found": "REFERENCE EXAMPLE — in this reference '{criterion}' was not on the "
                     "page{why}; {where}.",
    },
}
# A hits example's count that is a lower bound ("9 or more" — expected.answer.censored).
REFERENCE_CAPTION_CENSORED: str = "{count} or more"

# The system prompt is SCORING_ROLE_SENTENCE + the reasoned prompt's source
# sentence (SCORING_IMAGE_AND_TEXT_SENTENCE / SCORING_NO_IMAGE_SENTENCE /
# SCORING_IMAGE_ONLY_SENTENCE, above) + FAST_SYSTEM_LINE, which
# replaces SCORING_CONFIDENCE_SENTENCE + JSON_ONLY_SENTENCE; a text-only page
# uses FAST_TEXT_ONLY_SENTENCE instead of SCORING_TEXT_ONLY_SENTENCE (which
# says "say so and score it 5", which a one-digit answer cannot do).
FAST_SYSTEM_LINE: str = "Answer with one character, nothing else."
# Twin of SCORING_TEXT_ONLY_SENTENCE; only "answer 4 (uncertain)" differs.
FAST_TEXT_ONLY_SENTENCE: str = (
    "You are given one page of a document as extracted text only — you cannot see the "
    "page. Judge the criterion from that text; a criterion about how the page LOOKS cannot "
    "be judged from it, so answer 4 (uncertain). The text may be OCR output and can contain "
    "recognition errors — judge meaning, not exact spelling. "
)

# A label (or hits) answer keeps the scoring prompt's prefix — system prompt, page
# image, context line, DOCUMENT TEXT block — so a page's label, hits and rating
# criteria share the cached prefix wherever the system prompt is the same;
# only what follows the text block differs: the CRITERION line FIRST, then
# the answer list (LABEL_HEADINGS + one line per label), then the
# instruction — the list sits right before the answer position. The system
# prompt is the rating one UNCHANGED (reasoned: SCORING_ROLE_SENTENCE + the
# source sentence + SCORING_CONFIDENCE_SENTENCE + JSON_ONLY_SENTENCE; fast:
# SCORING_ROLE_SENTENCE + the source sentence + FAST_SYSTEM_LINE), except on a
# text-only page (the two *_ANSWER_TEXT_ONLY_SENTENCEs below: the rating ones
# say "score it 5" / "answer 4") and in a number-code readout
# (FAST_CODES_SYSTEM_LINE). SCORING_IMAGE_ONLY_SENTENCE ("…score it against
# the criterion.") is kept on purpose: it keeps the image prefix cached, and
# the user turn's instruction defines the answer. Pinned by hash
# (unit-tests/classifier LABEL_GOLDEN, FAST_LABEL_GOLDEN, HITS_GOLDEN, FAST_HITS_GOLDEN): change on purpose.
#
# A text-only model on a page that has an image (a reasoned label or hits answer).
SCORING_ANSWER_TEXT_ONLY_SENTENCE: str = (
    "You are given one page of a document as extracted text only — you cannot see the "
    "page. Answer from that text; a question about how the page LOOKS cannot be answered "
    "from it, so say so, pick the answer that fits best and give a low confidence. The text "
    "may be OCR output and can contain recognition errors — judge meaning, not exact "
    "spelling. "
)
# Its fast twin (a readout states no confidence and no reason).
FAST_ANSWER_TEXT_ONLY_SENTENCE: str = (
    "You are given one page of a document as extracted text only — you cannot see the "
    "page. Answer from that text; a question about how the page LOOKS cannot be answered "
    "from it, so pick the answer that fits best. The text may be OCR output and can contain "
    "recognition errors — judge meaning, not exact spelling. "
)
# A number-code readout's last system line (in place of FAST_SYSTEM_LINE: the
# answer is a 2-3 digit number, not one character).
FAST_CODES_SYSTEM_LINE: str = "Answer with one number, nothing else."
