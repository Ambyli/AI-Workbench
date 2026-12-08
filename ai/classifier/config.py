"""Central configuration for the Document Classifier service.

All tuneable values live here — environment-driven settings AND the
module-level constants (the 1-10 score scale and its verdict bands, content-type allowlist,
working image size, fuzzy-credit floor, the LLM hint rubrics, prompt headings
and the scoring prompt's system sentences, the reference examples' prompt
wording, the fast readout's scale, defaults and wording, a models.yaml
`confidence:` block's defaults, the fetch User-Agent, the SSRF blocklist,
the database pool's close timeout). Anything a deployment or a prompt
engineer might want to change without reading the pipeline is in this file;
the other modules import from here and hold no constants of their own beyond
the exceptions ai/classifier/CLAUDE.md § Rules lists under "Constants live in
config.py" (function registries, result-shape declarations, metric
definitions, the answer contracts the parsers read, ...).

This file is deliberately NOT split along the package boundaries below it. A
constant read by three packages has one home, and the section comments name
the module that reads each group.

Environment-driven values can be overridden per container so that the same
Docker image can be reconfigured without a rebuild. The rest are code
constants — edit them here and rebuild.

Process flow position: loaded first by every other module at import time.
"""

import ipaddress
import os
from typing import Optional
from urllib.parse import quote

from common import env
from common.net import DEFAULT_BLOCKED_NETWORKS


# ---------------------------------------------------------------------------
# The models — see models.yaml and llm/models.py, not this file
# ---------------------------------------------------------------------------
# Every model a request may select (endpoint, served name, API key variable,
# vision or text-only, images per prompt, reasoning setting, token budgets
# per call kind, timeout, concurrency, text budget) is an entry in the
# checked-in registry ai/classifier/models.yaml, validated at startup by
# llm/models.py and served as GET /models.

# ---------------------------------------------------------------------------
# The score scale and the verdict bands (utils/verdicts.py verdict_from_score; the
# clamps in llm/validate.py, llm/boxes.py, llm/confidence.py, llm/client.py,
# analysis/aggregate.py, analysis/weighting.py, analysis/references.py,
# analysis/text_eval.py, analysis/detector_eval.py, api/reference_schemas.py,
# cv/quality.py, cv/features.py; and the constants below that derive from it)
# ---------------------------------------------------------------------------
# Every criterion of every type is scored on ONE integer scale, SCORE_LO to
# SCORE_HI, and its verdict is read off the score by utils.verdict_from_score:
# PASS from SCORE_PASS_MIN up, MARGINAL from SCORE_MARGINAL_MIN up, FAIL below
# — 7-10, 4-6, 1-3. A DEFINITION, not a knob: the same scale is written out as
# text the model and the caller read — HINT_RUBRICS, the scoring and verify
# prompts in llm/prompts.py (pinned by hash), FAST_RUBRICS / FAST_INSTRUCTION
# (the readout's digits are this scale moved down by one), the AnswerPatch
# score description (api/reference_schemas.py), classifier.schemas.json's score
# bounds and API.md — and each CV detector's curve places its scores in these
# bands (cv/features.py, cv/quality.py: the curve is the detector's own, only
# its clamp to the scale reads these). Change all of them together. A clamp
# to the scale reads SCORE_LO / SCORE_HI; a line that IS the PASS line reads
# SCORE_PASS_MIN (LLM_BBOX_VERIFY_PASS's default, a detector hit under
# DETECTOR_STRONG_SCORE, a fuzzy near miss's ceiling). Each criterion's own
# rating pass block (options.answer.pass — ZT-603 phase 3b) moves ITS lines;
# the box loop's presence gate is that block's min (llm/boxes.wants_boxes).
#
# The lowest score: absent, unreadable, nothing found.
SCORE_LO: int = 1
# The highest score: clearly present, a full hit.
SCORE_HI: int = 10
# The lowest PASS score; the PASS band is SCORE_PASS_MIN..SCORE_HI.
SCORE_PASS_MIN: int = 7
# The lowest MARGINAL score; below it is FAIL, from SCORE_LO.
SCORE_MARGINAL_MIN: int = 4
# The default rating pass block (options.answer {"type": "rating"} with no pass; every cv /
# detector criterion; the request-level overall verdict, analysis/weighting.py). utils.verdict_from_score
# takes a pass block as a REQUIRED argument: a site with no criterion of its own passes this.
# utils.score_band reads it too: the integer scores each default verdict spans (a cv detector's
# score is clamped into its verdict's band, cv/result.cv_result — ZT-603 phase 3b).
DEFAULT_RATING_PASS: dict[str, int] = {"min": SCORE_PASS_MIN, "marginal_min": SCORE_MARGINAL_MIN}
#
# A model's STATED answer (llm/validate.py clamp_answer / clamp_confidence,
# which the label and hits validators share): its confidence is clamped to
# CONFIDENCE_MIN..CONFIDENCE_MAX — a label or hits readout's confidence too
# (llm/answers.py) — and a missing or unreadable one is
# STATED_CONFIDENCE_DEFAULT (logged; `stated_defaulted` says it was made
# up); a missing or unreadable score is STATED_SCORE_DEFAULT (logged).
CONFIDENCE_MIN: int = 0
CONFIDENCE_MAX: int = 100
STATED_CONFIDENCE_DEFAULT: int = 50
STATED_SCORE_DEFAULT: int = 5

# ---------------------------------------------------------------------------
# OpenCV pre-check thresholds
# ---------------------------------------------------------------------------
# These determine PASS/FAIL for the deterministic CV checks that run before
# the LLM call.  Raise BLUR_THRESHOLD to be stricter about sharpness;
# widen EXPOSURE_LOW/HIGH to accept a broader range of lighting conditions.
BLUR_THRESHOLD: float = 100.0   # Laplacian variance below this → blurry → FAIL
# The sharpness score rises linearly to 10 at this multiple of BLUR_THRESHOLD
# (reported as detail.thresholds.full_score_at).
BLUR_FULL_SCORE_MULTIPLE: float = 3.0
EXPOSURE_LOW: float = 30.0      # Mean pixel intensity below this → underexposed → FAIL
EXPOSURE_HIGH: float = 220.0    # Mean pixel intensity above this → overexposed → FAIL

# ---------------------------------------------------------------------------
# Input image validation
# ---------------------------------------------------------------------------
# Page images smaller than this on EITHER axis are rejected before any
# processing (HTTP 400, "Image too small"). A thumbnail-catcher, nothing
# more: OCR upscales small pages itself, the vision model takes any size,
# and the working-image step only ever shrinks — so the floor is set where
# an image stops being a document at all, not where it gets hard. It was
# 100 × 100, which refused a legitimate input: a crop of one text line
# submitted as its own document (the utility-bill pipeline's stage 3) is
# often under 100 px tall and perfectly readable.
MIN_IMAGE_WIDTH: int = max(1, int(os.environ.get("CLASSIFIER_MIN_IMAGE_WIDTH", "32")))
MIN_IMAGE_HEIGHT: int = max(1, int(os.environ.get("CLASSIFIER_MIN_IMAGE_HEIGHT", "32")))

# ---------------------------------------------------------------------------
# Criterion input caps
# ---------------------------------------------------------------------------
# Server-side ceilings a request cannot exceed; a value past either is a 422.
#
# CRITERION_NAME_MAX_CHARS bounds a criterion's `name`. For `llm` criteria the
# name IS the prompt text, and it is also slugified into artifact file names,
# so this is what keeps both bounded. /criterion-types reports the live value.
# (The pattern-length cap, MAX_PATTERN_CHARS, stays in common.documents.textmatch
# because the matcher enforces it for every caller, not just this one.)
CRITERION_NAME_MAX_CHARS: int = max(
    1, int(os.environ.get("CLASSIFIER_CRITERION_NAME_MAX_CHARS", "200"))
)

# The ANSWER_* caps bound a label answer (options.answer {type: label}, kind
# yesno / choice / levels — llm/answers.py check_shape, api/criterion_options.py, api/schemas.py;
# GET /answer-types `caps` and GET /criterion-types report them).
#
# ANSWER_MIN_LABELS: the fewest labels a choice / levels lists.
ANSWER_MIN_LABELS: int = 2
# The number-code tiers a fast readout scales up to when a criterion has more
# labels than its model's one-token label_cap (llm/answers.readout_scheme):
# (labels up to, first code). The width is the first code's digit count, and
# no code starts with 0 — 10-99 for up to 90 labels, 100-999 for up to 900.
# Defined here because the fast labels ceiling below depends on it.
ANSWER_CODE_TIERS: tuple[tuple[int, int], ...] = ((90, 10), (900, 100))
# A fast / adaptive criterion's ceiling: past it no code tier fits, a named
# 400 at submit (config ANSWER_READOUT_TOO_MANY). Not a cap on the request —
# it only bites when the operator raises CLASSIFIER_ANSWER_MAX_LABELS past it;
# reasoned is unaffected.
ANSWER_CODES_MAX_LABELS: int = ANSWER_CODE_TIERS[-1][0]
# THE labels maximum of one label answer, in every mode (a larger list is a
# 400): every label is written into the prompt. No ceiling — only the floor
# its neighbours have.
ANSWER_MAX_LABELS_ENV: str = "CLASSIFIER_ANSWER_MAX_LABELS"
ANSWER_MAX_LABELS: int = max(ANSWER_MIN_LABELS, int(os.environ.get(ANSWER_MAX_LABELS_ENV, "200")))
# One label's text, one meaning (yes_means / no_means / a label's means), and
# every label and meaning of one answer together — what keeps the prompt
# inside qwen3.5-4b's 16,384-token llama-server slot (ZT-603 phase 3, D10:
# 12,000 characters of numeric page text + a 12,000-character list fit).
ANSWER_LABEL_MAX_CHARS: int = 100
ANSWER_MEANS_MAX_CHARS: int = 500
ANSWER_LIST_MAX_CHARS: int = 12000
# What a label's key (llm/answers.label_key) trims at either end besides
# common.logprobs.TRIM_CHARS (config imports only the stdlib and common.net,
# so llm/answers.py joins the two): the quotes a caller or a model writes
# around a label.
ANSWER_LABEL_QUOTE_CHARS: str = "\"'`"
# The largest count a hits answer may name — answer.pass.min (text and llm) and answer.up_to
# (llm); the readout's digit ceiling derives from it (HITS_READOUT_MAX_DIGITS).
HITS_CAP_ENV: str = "CLASSIFIER_HITS_CAP"
HITS_CAP: int = max(1, int(os.environ.get(HITS_CAP_ENV, "1000")))

# ---------------------------------------------------------------------------
# POST /assess/validate — /assess's dry run (api/assess.py)
# ---------------------------------------------------------------------------
# The same submit checks /assess runs on its criteria, references and model, through the same
# code (api/assess.py), with no document, no job, no queue slot and no model call. Its 400s
# and 409s are /assess's own, word for word; these two are the dry run's own, about its body
# (it takes /assess's JSON body without the documents, and JSON only).
#
# 415: a Content-Type that is not JSON (an empty one is read as JSON, as on /assess);
# {content_type} filled in.
VALIDATE_JSON_ONLY: str = (
    "Unsupported Content-Type {content_type!r}: POST /assess/validate takes application/json "
    "only — /assess's JSON body without its documents"
)
# 400: a body that is JSON but not an object (/assess's own sentence names its documents).
VALIDATE_BODY_NOT_OBJECT: str = (
    "Request body must be a JSON object with 'criteria' (and, as on /assess, optionally "
    "'references' and 'model') — /assess's JSON body without its documents"
)

# ---------------------------------------------------------------------------
# Document loading + OCR
# ---------------------------------------------------------------------------
# The classifier accepts JPEG/PNG/HEIC/HEIF/AVIF photos, PDF, SVG, plain text,
# and .docx. Everything is normalised into a common.documents.Document — pages
# that may carry an image, a text layer, or both — before any criterion runs.
# A HEIC (an iPhone's default) or AVIF is the same one-item `image` kind as a
# JPEG: decoded once (pillow-heif / Pillow's AVIF plugin), rotated upright
# once, and re-encoded as JPEG/PNG for everything downstream. An SVG is one page
# rendered by MuPDF like a one-page PDF (its <text> is native text), at
# PDF_RENDER_DPI up to common.documents.DEFAULT_MAX_RENDER_PIXELS; MuPDF never
# fetches what an SVG links to, and each external reference it did not draw is
# reported in the result's documents[].warnings (see SVG_FETCH_* below for the
# opt-in that fetches <image> links instead).
#
# OCR_ENGINE: "rapidocr" loads the bundled RapidOCR (PP-OCRv6 ONNX models,
# baked into the image at build time); "none" disables OCR entirely, which
# makes `text` criteria fail on any scan or photo and leaves the vision LLM
# with no document text to read. There is no third option today.
#
# A request carries a LIST of documents, and every page of every document is
# one ITEM: a photo, an SVG, a .txt and a .docx count 1 each, a PDF counts
# its pages (read from the bytes at submit, without rendering). MAX_ITEMS caps
# the total, INCLUSIVELY — 20 items are accepted, 21 are a 400 at submit whose
# message gives the per-document breakdown. Each item costs a render (PDF/SVG),
# possibly an OCR pass, and one unit of work per criterion, so this is the
# knob that bounds one job's size.
#
# PDF_RENDER_DPI is the raster density for PDF page renders. 150 is the lowest
# density at which 8-10pt body text survives OCR; 300 roughly quadruples the
# pixel count (and the OCR time) for little accuracy gain on clean scans.
#
# How much extracted text is pasted into a scoring prompt is per MODEL
# (models.yaml `text_char_budget`): a CPU model's prefill makes 60k characters
# minutes, where muse-glimmer takes it in seconds.
#
# OCR_MIN_NATIVE_CHARS is the "does this page already have a text layer?"
# threshold used by ocr mode "auto". Below it the page is treated as a scan.
OCR_ENGINE: str = os.environ.get("CLASSIFIER_OCR_ENGINE", "rapidocr").strip().lower()
MAX_ITEMS: int = max(1, int(os.environ.get("CLASSIFIER_MAX_ITEMS", "20")))
PDF_RENDER_DPI: int = max(72, int(os.environ.get("CLASSIFIER_PDF_RENDER_DPI", "150")))
OCR_MIN_NATIVE_CHARS: int = max(
    0, int(os.environ.get("CLASSIFIER_OCR_MIN_NATIVE_CHARS", "20"))
)

# ---------------------------------------------------------------------------
# SVG external images (analysis/loading.py resolve_svg_images, api/assess.py,
# api/references.py)
# ---------------------------------------------------------------------------
# MuPDF draws an SVG's data: images and NOTHING it would have to fetch, so an
# <image href="https://cdn.example/logo.png"> is a blank region plus a
# "not rendered" warning. SVG_FETCH_IMAGES opts in to fetching those links
# AT SUBMIT — never in the worker (jobs/payloads.py's invariant: the worker
# never touches the network for its input) — and inlining each one as a
# data: URI before the bytes are queued:
#
#   * every URL goes through common.net.fetch_url: the SSRF blocklist below
#     (BLOCKED_NETWORKS), no redirects, at most SVG_FETCH_MAX_BYTES per image,
#     at most SVG_FETCH_TIMEOUT_S per image (every image of every SVG in the
#     request is fetched concurrently, so that is also roughly the added
#     submit latency);
#   * at most SVG_FETCH_MAX_IMAGES distinct URLs per document; the rest are
#     not fetched;
#   * the body must be a PNG or JPEG by its bytes (no nested SVG, no HTML
#     error page, no HEIC/AVIF — MuPDF draws only JPEG and PNG data: images);
#   * any failure blanks that href and becomes a documents[].warnings line
#     naming the reason and the URL, cut to SVG_WARNING_URL_MAX_CHARS — it
#     never fails the request. The loader's own "not rendered" lines cut
#     their URLs to the same bound: analysis/loading.py passes it as
#     common.documents.load_document's max_warning_url_chars (the library's
#     own default, DEFAULT_MAX_WARNING_URL_CHARS, is also 200).
#
# OFF by default because every fetch is a beacon: it tells whoever wrote the
# SVG when, and from where, the document was processed. On customer
# documents that is a privacy cost the deployment should choose to pay.
SVG_FETCH_IMAGES: bool = env.env_flag("CLASSIFIER_SVG_FETCH_IMAGES", "false")
SVG_FETCH_MAX_IMAGES: int = max(0, int(os.environ.get("CLASSIFIER_SVG_FETCH_MAX_IMAGES", "10")))
SVG_FETCH_MAX_BYTES: int = max(1, int(os.environ.get("CLASSIFIER_SVG_FETCH_MAX_BYTES", "5000000")))
SVG_FETCH_TIMEOUT_S: float = max(
    0.1, float(os.environ.get("CLASSIFIER_SVG_FETCH_TIMEOUT_S", "10"))
)
# The characters of a URL a "not fetched" warning quotes (analysis/loading.py
# resolve_svg_images); a longer one is cut and ends in "…".
SVG_WARNING_URL_MAX_CHARS: int = 200

# ---------------------------------------------------------------------------
# Document analysis constants (analysis/loading.py, analysis/text_eval.py)
# ---------------------------------------------------------------------------
# ACCEPTED_CONTENT_TYPES: declared upload types accepted on POST /assess. This
# is a cheap early reject only — a caller can declare anything, so
# common.documents.detect_kind re-checks the actual bytes and is the
# authority. application/octet-stream is allowed precisely because many
# clients send it for everything. Legacy Word (application/msword) is NOT
# supported but is allowed through on purpose: detect_kind then sees the OLE2
# magic and returns the specific "convert to .docx" message instead of a
# generic content-type rejection. image/heic / image/heif are what an iPhone
# (or a browser picking its photo) declares; image/avif is AVIF's.
ACCEPTED_CONTENT_TYPES: frozenset[str] = frozenset({
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/heic",
    "image/heif",
    "image/avif",
    "image/svg+xml",
    "application/pdf",
    "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",
    "application/msword",
})

# Long side every page image is resized to before CV detectors and the LLM
# prompt. Keeps prompt size (and CV thresholds) consistent with the
# single-image behaviour the detectors were tuned against.
MAX_WORKING_DIMENSION: int = 1000

# Similarity below which a fuzzy text criterion earns no partial credit at
# all. difflib scores two unrelated phrases around 0.3-0.5, so a "near miss"
# only means something above this line. Between the floor and the criterion's
# fuzzy_threshold the score scales from SCORE_LO to SCORE_PASS_MIN - 1 (1-6:
# a near miss never PASSes); at or above the threshold it is SCORE_HI
# (analysis/text_eval.py score_text).
FUZZY_CREDIT_FLOOR: float = 0.5

# ---------------------------------------------------------------------------
# LLM prompt text (llm/prompts.py)
# ---------------------------------------------------------------------------
# HINT_RUBRICS: each entry defines the heading, scoring rubric, and any extra
# instruction the LLM receives for criteria with that hint value.
# build_llm_prompt() groups criteria by hint and emits one section per group
# using these strings; GET /hints returns the table verbatim. Edit here to
# change how any hint type is explained to the LLM — no need to touch the
# prompt-building logic itself.
HINT_RUBRICS: dict[str, dict[str, str]] = {
    "quality": {
        "heading": "QUALITY criteria — score image quality on a 1-10 scale",
        "rubric":  "1-3 = FAIL (poor quality)  |  4-6 = MARGINAL  |  7-10 = PASS (good quality)",
        "extra":   "",
    },
    "presence": {
        "heading": "PRESENCE criteria — detect whether each feature is present in the document",
        "rubric":  (
            "10 = clearly present (PASS)  |  "
            "5 = uncertain or partially present (MARGINAL)  |  "
            "1 = clearly absent (FAIL)"
        ),
        "extra":   (
            "For each PRESENCE criterion your 'reason' MUST follow this structure:\n"
            "  'I observe [specific visual evidence]. "
            "Therefore [feature] is [present / absent / uncertain].'\n"
            "  When DOCUMENT TEXT is provided above, a quoted phrase from that text "
            "counts as evidence just as a visual observation does — e.g. "
            "'I observe the line \"Notice to Owner\" in the document text. "
            "Therefore notice to owner is present.' Say which source you used."
        ),
    },
    "auto": {
        "heading": "INFERRED criteria — determine the appropriate rubric from the criterion name",
        "rubric":  (
            "Quality/clarity criteria (e.g. 'image sharpness'): score quality 1-10.\n"
            "  Presence/absence criteria (e.g. 'has X'): "
            "10=present, 5=uncertain, 1=absent."
        ),
        "extra":   (
            "A criterion about content ('mentions X', 'includes a total') can be judged "
            "from the DOCUMENT TEXT block when one is provided; a criterion about the "
            "image itself (sharpness, lighting, framing) must be judged from the image."
        ),
    },
}

# What options.hint null means on a RATING answer (api/criterion_options.py LLMOptions.resolve
# fills it in there, and only there): hint belongs to the rating alone — a hits, label or value
# answer takes none (config.ANSWER_HINT_REFUSED) and its options_used carries no hint.
DEFAULT_HINT: str = "auto"

# Header for the extracted-text block in the user message. The rubric text
# above and API.md both refer to the block by this name, so change all three
# together. The block comes BEFORE the rubric and the criterion (prefix
# caching — see llm/prompts.py), which is why the presence rubric says
# "provided above".
DOCUMENT_TEXT_HEADING: str = "DOCUMENT TEXT (extracted, may contain OCR errors)"

# The scoring system prompt (build_llm_prompt) is SCORING_ROLE_SENTENCE, then
# ONE source sentence saying what the model is given (_source_sentence), then
# SCORING_CONFIDENCE_SENTENCE and JSON_ONLY_SENTENCE — and, on a
# reference-guided call, REFERENCE_SYSTEM_SENTENCE (§ Prompt wording below).
# The fast readout's (_fast_prompt) shares the role sentence and the image /
# image-and-text / no-image source sentences, swaps the text-only one for
# FAST_TEXT_ONLY_SENTENCE and ends in FAST_SYSTEM_LINE instead of the
# confidence and JSON sentences, so the two prompts cannot drift. Each
# sentence carries its own trailing space except JSON_ONLY_SENTENCE (which ends
# the BASE prompt) and REFERENCE_SYSTEM_SENTENCE (appended after it with a
# leading space). All of it is pinned by hash (unit-tests/classifier/
# test_reference_prompts.py GOLDEN, test_fast_mode.py REASONED_PROMPT_PINS /
# FAST_GOLDEN): change it only on purpose. What stays inline in
# llm/prompts.py is the user turn built around per-call values — the context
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
# build_verify_prompt), MARKS_SYSTEM_PROMPT below, the describe and the
# selection call's (build_describe_prompt, build_reference_selection_prompt).
JSON_ONLY_SENTENCE: str = "Return ONLY a valid JSON object."

# ---------------------------------------------------------------------------
# Prompt wording — the reference examples (llm/prompts.py)
# ---------------------------------------------------------------------------
# What a reference-guided prompt adds around its example images: headings,
# guards, captions and system-prompt sentences. With no examples none of it is
# sent — the plain scoring, ask and verify prompts are byte-for-byte what they
# were, pinned by hash in unit-tests/classifier/test_reference_prompts.py,
# which also asserts some of these strings verbatim. llm/prompts.py imports
# every name here, so `from llm.prompts import BOX_CANDIDATE_HEADING` (as that
# test does) keeps working. The same goes for the box loop's opt-in asks at
# the end of the section — an example's text, the marks refine, the verify's
# "cut off" field — each sent only behind its own setting.
#
# Not here on purpose: llm/prompts.py SCORING_SCAFFOLD (the answer contract
# llm/validate.py parses, not wording). ReferenceExample.caption() only fills
# in the wording below (REFERENCE_CAPTIONS, REFERENCE_CAPTION_WHERE / _WHY /
# _CENSORED) with the example's answer, verdict, score and reason.
#
# ── The scoring call's examples (ReferenceExample; build_llm_prompt) ───────
# The text block that separates the examples from what is being scored.
CANDIDATE_HEADING: str = "CANDIDATE — score only this image"

# Said once, beside the examples: what an example is for and what it is not.
REFERENCE_GUARD: str = (
    "The image(s) above are reference examples with known answers, shown so you know "
    "what this criterion means here. Do not reward resemblance the criterion does not "
    "ask about, and do not score the examples."
)

# Appended to a guided scoring call's system prompt, after one space (the
# box loop's BOX_SYSTEM_SENTENCE / VERIFY_SYSTEM_SENTENCE below are its
# siblings).
REFERENCE_SYSTEM_SENTENCE: str = (
    "Reference examples with known answers come first; score ONLY the image marked "
    "CANDIDATE."
)

# The caption shown before each example image of a guided scoring call (ReferenceExample
# .caption, llm/prompts.py), by the answer type of the example (= the request criterion's — an
# example guides only a criterion it fits, references.model.fit) and, for a rating, its verdict.
# Every reasoned and fast builder takes the same examples, the same guard (REFERENCE_GUARD), the
# same CANDIDATE heading and the same system sentence (REFERENCE_SYSTEM_SENTENCE). Placeholders:
# {criterion} the reference criterion's name, {why} REFERENCE_CAPTION_WHY or "" (no reason — a
# readout's service sentence is never quoted: expected.reason is null for it), {where}
# REFERENCE_CAPTION_WHERE; a rating's {score} (units.score_text — a FAST prompt prints the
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

# ── The box loop's examples (BoxExample; build_bbox_prompt / build_verify_prompt)
# All the wording the loop's guided prompts add, in one place so it is tuned
# here. With no examples none of it is sent.
#
# The caption shown before each example image, by (verdict, crop). A composite
# is the reference's working page with the criterion's outline drawn on it; a
# crop is cut from its ORIGINAL page around the first region and has no
# outline drawn, so it cannot say "the coloured box outlines it".
#
# The crop captions (refine and verify) say the example is FROM ANOTHER DOCUMENT and was PASS "there", not "here": a
# reference is normally a different company's document from the candidate,
# and a verify told what the feature "looks like here" scored a correct logo
# 1 on every attempt because it was not the example's brand (measured on the
# box — bills from different utilities, 0 of 20 logos accepted with crops in
# the verify). The composite captions are unchanged.
BOX_CAPTIONS: dict[tuple[str, bool], str] = {
    ("PASS", False): "REFERENCE EXAMPLE — '{criterion}' was PASS here; the coloured box "
                     "outlines it.",
    ("MARGINAL", False): "REFERENCE EXAMPLE — '{criterion}' was MARGINAL here, a borderline "
                         "case; the coloured box outlines it.",
    ("FAIL", False): "REFERENCE EXAMPLE — '{criterion}' was FAIL here — the outlined thing "
                     "is NOT {criterion}; do not box it.",
    ("PASS", True): "REFERENCE EXAMPLE (from another document) — a crop showing "
                    "'{criterion}' (PASS there).",
    ("MARGINAL", True): "REFERENCE EXAMPLE (from another document) — a crop showing "
                        "'{criterion}' (MARGINAL there, a borderline case).",
    ("FAIL", True): "REFERENCE EXAMPLE (from another document) — a crop of something that "
                    "is NOT {criterion} (FAIL there); do not box it.",
}
# A TYPED example's box caption, by crop (ZT-603 phase 7b, the user's F8): a label yesno's
# "yes" or a found value (the only typed examples the loop is shown —
# analysis/references.box_polarity) says what the example SHOWS — {answer} the label in the
# request criterion's spelling, or the value as printed (units.value_text) — with NO verdict
# word, so it never contradicts the scoring caption's verdict re-judged under the request's
# pass block (a "yes" is FAIL under pass ["no"], yet the loop still locates it). A rating
# example's caption is BOX_CAPTIONS, by its verdict, as before.
BOX_ANSWER_CAPTIONS: dict[bool, str] = {
    False: "REFERENCE EXAMPLE — '{criterion}' was '{answer}' here; the coloured box outlines it.",
    True: "REFERENCE EXAMPLE (from another document) — a crop showing '{criterion}' ('{answer}' "
          "there).",
}

# Said once after the ask's / refine's examples. Three things: the examples
# show WHAT to box, and on the candidate it may be elsewhere (deliberately not
# "do not copy the position" — on bills from one utility or one form layout
# the position is a fair hint); the examples carry no grid, so a position on
# them is no answer; and `bbox: null` still is one. `{span}` is the grid.
BOX_REFERENCE_GUARD: str = (
    "The image(s) above are reference examples, shown so you know WHAT to box. On the "
    "CANDIDATE it may be in a different place, so find it on the CANDIDATE image itself. "
    "The examples have no grid and their coordinates mean nothing here: answer only on "
    "the CANDIDATE image's 0 to {span} grid. If the CANDIDATE does not show the feature, "
    '"bbox": null is still the answer.'
)

# The headings that separate the examples from the image being asked about.
BOX_CANDIDATE_HEADING: str = "CANDIDATE — locate the feature only in this image"
VERIFY_CANDIDATE_HEADING: str = "CANDIDATE — judge only this crop"

# One sentence appended to each guided call's system prompt, as the scoring
# call's REFERENCE_SYSTEM_SENTENCE is. The verify's says the examples are from
# OTHER documents, and says "examples", not "crops" — the experiment can show
# it composites (bin/grounding_experiment.py --verify-images composite).
BOX_SYSTEM_SENTENCE: str = (
    "Reference examples come first; locate the feature ONLY in the image marked CANDIDATE."
)
VERIFY_SYSTEM_SENTENCE: str = (
    "Reference examples from other documents come first; judge ONLY the crop marked "
    "CANDIDATE."
)

# The guided verify's reminder, after its question. A reference is normally a
# different company's document, so the example shows the KIND of thing the
# criterion means, not what it looks like on the candidate. The first wording
# ("the reference crop(s) above show what X looks like here") made the model
# score a correct logo 1 because it was not the reference's logo — while it
# stayed neutral on the amount due and the account number, whose look does
# not depend on the brand. So: the candidate will usually look different, a
# name in the criterion means the candidate's own document, and a difference
# from the reference is no reason to score lower. A FAIL example shows what
# does NOT count, which its caption also says. `{name}` is the criterion.
VERIFY_REFERENCE_NOTE: str = (
    "The reference image(s) above come from OTHER documents. Each shows an example of the "
    "kind of thing '{name}' means; on the CANDIDATE it will usually look different (a "
    "different company, design or layout), and any name in the criterion refers to the "
    "CANDIDATE's own document, not to the reference's. Do not score lower because the "
    "CANDIDATE looks different from a reference: score whether the CANDIDATE crop shows "
    "{name}. A reference captioned FAIL shows something that does NOT count."
)
# The guided verify's question and crop note — VERIFY_QUESTION / VERIFY_CROP_NOTE naming the
# CANDIDATE crop. Its opening is VERIFY_GUIDED_QUESTION, VERIFY_REFERENCE_NOTE (then a blank
# line) and VERIFY_GUIDED_CROP_NOTE, in both box modes (llm/prompts.py); the fast partial
# readout opens with VERIFY_GUIDED_CROP_NOTE. {name} is the criterion. Pinned by hash
# (REASONED_BOX_PINS, FAST_BOX_GUIDED_GOLDEN).
VERIFY_GUIDED_QUESTION: str = "Is this visible in the CANDIDATE crop: {name}?\n\n"
VERIFY_GUIDED_CROP_NOTE: str = (
    "The CANDIDATE crop is a close crop of a larger photo or document. Judge only what you can "
    "see in it.\n\n"
)

# ── An example's text (REFERENCE_BOX_TEXT; BoxExample.caption) ────────────
# Appended to an example's caption when its region's text is known, by crop
# (a composite has the region outlined; a crop is cut around it, padded, so
# the region is its centre). `{text}` is the OCR'd text, whitespace
# collapsed, double quotes made single, cut to REFERENCE_BOX_TEXT_MAX_CHARS
# (llm.prompts.example_text). Without text the caption is exactly as above.
BOX_CAPTION_TEXT: dict[bool, str] = {
    False: ' The outlined area reads: "{text}".',
    True: ' The text at its centre reads: "{text}".',
}

# ── The refine pass by numbered marks (LLM_BBOX_REFINE_MODE=marks;
#    build_marks_prompt) ───────────────────────────────────────────────────
# The marked crop's question. The text lines in the refine window (llm.boxes'
# marks tiers: the page's own PDF lines, OCR's, window OCR's) are outlined
# and numbered 1..N on tabs at their left end (common.vision
# .draw_marks_overlay); the answer is `{"reason", "marks": [n, ...]}`, reason
# first so the model quotes the lines before it picks them. Several marks
# are one feature (a label line and its value line). `"marks": null` says
# none of the lines is the feature — the loop then tries the grid, which can
# box a logo. Placeholders: {attached} / {crop_is} / {this_image} name the
# image ("the attached image" / "This image is" / "this image"; with
# examples "the zoomed CANDIDATE image" / "The CANDIDATE image is" / "the
# CANDIDATE image"), {name} the criterion, {count} the marks, {feedback} the
# rejections block (MARKS_FEEDBACK_HEADING, or ""), {scaffold} the answer.
#
# The system prompt's role sentence and the question's head — everything
# through the "every mark whose line IS part of the feature" rule — are shared
# with the box loop's FAST marks ask (FAST_MARKS_PROMPT, § The box loop's fast
# mode below), which ends differently: no JSON, the mark number(s) written
# out. Pinned by hash (MARKS_GOLDEN, REASONED_BOX_PINS; FAST_BOX_GOLDEN).
MARKS_SYSTEM_ROLE: str = (
    "You pick numbered marks in images. You answer with mark numbers and nothing else."
)
MARKS_SYSTEM_PROMPT: str = f"{MARKS_SYSTEM_ROLE} {JSON_ONLY_SENTENCE}"
MARKS_PROMPT_HEAD: str = (
    "Find this feature in {attached}: {name}\n\n"
    "{crop_is} a zoomed-in crop of a larger document. Every line of text found in it is "
    "outlined and numbered: the number is on a coloured tab at the left end of its line. "
    "There are {count} marks, numbered 1 to {count}.\n"
    "{feedback}\n"
    "Rules:\n"
    "  - Answer with the number of every mark whose line IS part of the feature, and no "
    "others. A feature written over several lines (a label on one line, its value on the "
    "next) is all of those numbers.\n"
)
MARKS_PROMPT: str = MARKS_PROMPT_HEAD + (
    "  - If the feature is not one of the marked lines (a logo or a picture with no text, "
    'or it is not in {this_image}), answer "marks": null.\n'
    "  - Write 'reason' first: quote the text of the line(s) you picked, in one "
    "sentence; then 'marks'.\n\n"
    "Return ONLY this JSON object:\n\n"
    "{scaffold}"
)
# The earlier attempts' rejections, when there were any. They name boxes on
# the WHOLE page's grid, which this crop does not have — said so, so the
# model takes their meaning ("it cut the label off"), not their numbers.
MARKS_FEEDBACK_HEADING: str = (
    "Earlier answers for this feature were rejected (any coordinates below are on the "
    "whole page, not on this crop):"
)
# Said once after the refine's examples in marks mode — BOX_REFERENCE_GUARD
# talks about a grid this image does not have.
MARKS_REFERENCE_GUARD: str = (
    "The image(s) above are reference examples, shown so you know WHAT to pick. On the "
    "CANDIDATE it may be in a different place, so find it among the CANDIDATE image's own "
    "numbered marks. The examples carry no marks: answer only with the CANDIDATE image's "
    'mark numbers. If no marked line on the CANDIDATE is the feature, "marks": null is '
    "still the answer."
)

# ── The verify (build_verify_prompt; llm/boxes.py) ──────────────────────────
# The sentences the verify's prompts share. The reasoned verify's system
# prompt is VERIFY_SYSTEM_ROLE + JSON_ONLY_SENTENCE; its unguided question
# opens with VERIFY_QUESTION + VERIFY_CROP_NOTE (the guided one with
# VERIFY_GUIDED_QUESTION + VERIFY_REFERENCE_NOTE + VERIFY_GUIDED_CROP_NOTE,
# which name the CANDIDATE crop; only its "Write 'reason' first …" sentence is
# inline in llm/prompts.py); then the scale. The box
# loop's FAST verify (options.boxes.mode "fast") asks the same question on the
# same crop with reasoning off: VERIFY_SYSTEM_ROLE + FAST_SYSTEM_LINE, the same
# opening, the scale on digits and FAST_VERIFY_ANSWER (§ The box loop's fast
# mode below). {name} is the criterion. Pinned by hash (VERIFY_GOLDEN,
# VERIFY_PARTIAL_GOLDEN, REASONED_BOX_PINS; FAST_BOX_GOLDEN).
VERIFY_SYSTEM_ROLE: str = (
    "You say what is in an image crop. You judge only the crop you are shown."
)
VERIFY_QUESTION: str = "Is this visible in the attached image: {name}?\n\n"
VERIFY_CROP_NOTE: str = (
    "The image is a close crop of a larger photo or document. Judge only what you can see here.\n\n"
)
# The verify's scale, ONE list for both modes (llm/prompts.py assembles them):
# the reasoned prompt writes "Score 1-10:" and each score right-aligned in two
# columns ("  10 = …", "   7 = …"); the fast prompt writes "Score 0-9:" and
# each on its digit, score − FAST_SCORE_OFFSET ("  9 = …", "  6 = …").
# LLM_BBOX_VERIFY_PASS (§ LLM bounding-box enforcement loop) is the line on
# this scale a crop has to reach.
VERIFY_SCALE_ANCHORS: tuple[tuple[int, str], ...] = (
    (10, "clearly and unmistakably visible"),
    (7, "visible"),
    (4, "something that might be it, but you are not sure"),
    (1, "not visible at all"),
)

# ── The verify's "cut off" field (LLM_BBOX_VERIFY_PARTIAL;
#    build_verify_prompt, llm/boxes.py) ────────────────────────────────────
# The question, after the verify's reason sentence, and the key added to its
# answer scaffold (last, after score and reason). `partial` never moves the
# score: a crop that cuts the label off is scored on the same 1-10 scale as
# ever, so LLM_BBOX_VERIFY_PASS keeps its meaning. {crop} is "the crop" (or
# "the CANDIDATE crop" with examples), {name} the criterion.
VERIFY_PARTIAL_QUESTION: str = (
    "'partial' is true when {crop} shows {name}, or part of it, but cuts some of it off at "
    "an edge — part of its label, a digit or its outline is outside {crop}; it is false "
    "when all of it is inside {crop}, and false when it is not in {crop} at all. 'partial' "
    "does not change the score: score what {crop} shows on the scale above."
)
VERIFY_PARTIAL_SCAFFOLD: dict = {"partial": False}
# The retry's feedback for a REJECTED attempt whose verify said partial —
# instead of "…did not show X (verify score n); look elsewhere". It is the
# next ask's prompt, so changing it changes behaviour. {box} is the box as
# the model wrote it, {name} the criterion, {score} the verify score.
VERIFY_PARTIAL_REJECT: str = (
    "the crop of your previous box {box} showed {name} but cut part of it off (verify "
    "score {score}); box the same place again, larger, so that all of it is inside — its "
    "label and every digit"
)

# ── The loop's reject sentences (llm/boxes.py locate_criterion, _refine_by_grid,
#    parse_marks) ──────────────────────────────────────────────────────────
# What an attempt records when a step had no usable answer or no crop, and
# when its verify rejected the box — the same in both box modes
# (options.boxes.mode). An attempt's `reject` is the next ask's feedback, so
# changing one changes behaviour; a `refine_reject` / `marks_fallback` is
# recorded only. Pinned by hash on the base's literals (test_box_mode.py
# SENTENCE_PINS). BOX_VERIFY_REJECT: {box} is the box as the model wrote it,
# {name} the criterion, {score} the verify score (or "unreadable");
# VERIFY_PARTIAL_REJECT above replaces it when the verify said partial.
BOX_ASK_NO_ANSWER: str = "the model did not return a usable answer for this attempt"
BOX_REFINE_NO_ANSWER: str = "the model did not return a usable answer for the refine pass"
BOX_REFINE_UNUSABLE: str = "unusable refine answer"
BOX_REFINE_NO_CROP: str = "the page image was not available to crop for the refine pass"
BOX_VERIFY_NO_CROP: str = (
    "the page image was not available to crop, so the box could not be verified"
)
BOX_VERIFY_REJECT: str = (
    "the crop of your previous box {box} did not show {name} (verify score {score}); look elsewhere"
)
MARKS_NO_ANSWER: str = "the model did not return a usable answer for the marks pass"

# ── The box loop's fast mode (options.boxes.mode "fast"; build_bbox_prompt /
#    build_marks_prompt / build_verify_prompt(style="fast"), llm/boxes.py) ──
# Reasoning off on the criterion's own fast-capable model. The ask and the
# grid refine send the reasoned prompts byte for byte (only the body turns
# reasoning off — ModelSpec.body(reasoning=False)). The marks refine keeps
# MARKS_PROMPT_HEAD and asks for the mark number(s) written out (greedy,
# posted once, at most LLM_BBOX_FAST_MARKS_MAX_TOKENS tokens), its system
# prompt MARKS_SYSTEM_ROLE alone. The verify asks VERIFY_QUESTION +
# VERIFY_CROP_NOTE, then the scale on digits (VERIFY_SCALE_ANCHORS, score −
# FAST_SCORE_OFFSET) and FAST_VERIFY_ANSWER — a one-digit readout; with
# verify_partial a second readout of the same crop asks
# FAST_VERIFY_PARTIAL_QUESTION as a yes / no label answer (LABEL_HEADINGS
# ["yesno"], one FAST_LABEL_LINE per label with its readout letter,
# FAST_LABEL_INSTRUCTION — llm.answers.readout_scheme names the letters). Both
# verify prompts' system prompt is VERIFY_SYSTEM_ROLE + FAST_SYSTEM_LINE. The
# entry's fast.strip_markers are removed from the name, every feedback line
# and every example caption. Pinned by hash (test_box_mode.py FAST_BOX_GOLDEN):
# change on purpose.
#
# With reference examples (options.reference.boxes — ZT-603 phase 7b, D: the
# fast loop is guided wherever the reasoned one is) every fast step opens
# with them as its reasoned twin does: the ask and the grid refine are the
# reasoned guided prompts byte for byte (composites / crops, BOX_REFERENCE_GUARD,
# BOX_CANDIDATE_HEADING, BOX_SYSTEM_SENTENCE) with reasoning off; the marks
# refine shows the crops, FAST_MARKS_REFERENCE_GUARD (its "0 is still the
# answer"), BOX_CANDIDATE_HEADING, the FAST_MARKS_PROMPT naming the CANDIDATE
# image, and MARKS_SYSTEM_ROLE + BOX_SYSTEM_SENTENCE; both verify readouts
# show the crops, VERIFY_CANDIDATE_HEADING and the candidate crop, then the
# visibility readout asks VERIFY_GUIDED_QUESTION + VERIFY_REFERENCE_NOTE +
# VERIFY_GUIDED_CROP_NOTE (the reasoned guided verify's opening), the scale on
# digits and FAST_VERIFY_ANSWER, the partial readout VERIFY_GUIDED_CROP_NOTE +
# FAST_VERIFY_PARTIAL_QUESTION_GUIDED and the yes / no list; their system
# prompt VERIFY_SYSTEM_ROLE + FAST_SYSTEM_LINE + VERIFY_SYSTEM_SENTENCE. Pinned
# by hash (test_reference_guidance.py FAST_BOX_GUIDED_GOLDEN).
FAST_MARKS_PROMPT: str = MARKS_PROMPT_HEAD + (
    "  - If the feature is not one of the marked lines (a logo or a picture with no text, "
    "or it is not in {this_image}), answer 0.\n\n"
    "Answer with the mark number(s) only, separated by commas — e.g. 12, or 12, 13 — and "
    "nothing else."
)
# After the fast verify scale (VERIFY_SCALE_ANCHORS on digits, llm/prompts.py), the
# one-token answer.
FAST_VERIFY_ANSWER: str = "Answer with one digit."
# The partial readout's question (VERIFY_PARTIAL_QUESTION's meaning as a yes / no);
# LABEL_HEADINGS["yesno"], two FAST_LABEL_LINEs and FAST_LABEL_INSTRUCTION["letters"]
# follow (llm/prompts.py). {name} is the criterion.
FAST_VERIFY_PARTIAL_QUESTION: str = (
    "Does the image show {name}, or part of it, but cut some of it off at an edge — part of its "
    "label, a digit or its outline outside the image? Yes when some of it is cut off; no when all "
    "of it is inside, and no when it is not in the image at all."
)
# The guided fast marks refine's guard, after its example crops: MARKS_REFERENCE_GUARD with
# the fast answer for "none of the lines" (0, as FAST_MARKS_PROMPT asks) in place of "marks":
# null.
FAST_MARKS_REFERENCE_GUARD: str = (
    "The image(s) above are reference examples, shown so you know WHAT to pick. On the "
    "CANDIDATE it may be in a different place, so find it among the CANDIDATE image's own "
    "numbered marks. The examples carry no marks: answer only with the CANDIDATE image's "
    "mark numbers. If no marked line on the CANDIDATE is the feature, 0 is still the answer."
)
# The guided fast partial readout's question: FAST_VERIFY_PARTIAL_QUESTION naming the CANDIDATE
# crop (the examples are images too). {name} is the criterion.
FAST_VERIFY_PARTIAL_QUESTION_GUIDED: str = (
    "Does the CANDIDATE crop show {name}, or part of it, but cut some of it off at an edge — part "
    "of its label, a digit or its outline outside the crop? Yes when some of it is cut off; no "
    "when all of it is inside, and no when it is not in the crop at all."
)

# ── The fast readout (an llm criterion's options.mode "fast";
#    build_llm_prompt(style="fast")) ─────────────────────────────────────
# Reasoning off, ONE generated token: a digit 0-9 whose probabilities are the
# answer (llm.client.call_readout; score = digit + FAST_SCORE_OFFSET, so the
# bands are the 1-10 rubric's moved down by one — 0-2 FAIL, 3-5 MARGINAL, 6-9
# PASS). Only a fast criterion is sent any of this; the reasoned prompt is
# untouched (pinned by hash). The prefix stays the reasoned prompt's layout — system
# prompt, page image, context line, DOCUMENT TEXT block, all per item — so
# every fast criterion on one page shares a cached prefix; only the rubric,
# the CRITERION line and FAST_INSTRUCTION differ per criterion. There is no
# JSON, no confidence and no reason in the answer.
#
# The system prompt is SCORING_ROLE_SENTENCE + the reasoned prompt's source
# sentence (SCORING_IMAGE_AND_TEXT_SENTENCE / SCORING_NO_IMAGE_SENTENCE /
# SCORING_IMAGE_ONLY_SENTENCE, § LLM prompt text) + FAST_SYSTEM_LINE, which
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
# The rubric per hint, on the digit scale — the same shape as HINT_RUBRICS
# (heading, rubric, extra). GET /hints serves HINT_RUBRICS only.
FAST_RUBRICS: dict[str, dict[str, str]] = {
    "quality": {
        "heading": "QUALITY criterion — rate image quality on a 0-9 scale",
        "rubric":  "0-2 = FAIL (poor quality)  |  3-5 = MARGINAL  |  6-9 = PASS (good quality)",
        "extra":   "",
    },
    "presence": {
        "heading": "PRESENCE criterion — detect whether the feature is present in the document",
        "rubric":  (
            "9 = clearly present (PASS)  |  "
            "4 = uncertain or partially present (MARGINAL)  |  "
            "0 = clearly absent (FAIL)"
        ),
        "extra":   (
            "When DOCUMENT TEXT is provided above, a phrase in that text counts as "
            "evidence just as a visual observation does."
        ),
    },
    "auto": {
        "heading": "INFERRED criterion — determine the appropriate rubric from the criterion name",
        "rubric":  (
            "Quality/clarity criteria (e.g. 'image sharpness'): rate quality 0-9.\n"
            "  Presence/absence criteria (e.g. 'has X'): "
            "9=present, 4=uncertain, 0=absent."
        ),
        "extra":   (
            "A criterion about content ('mentions X', 'includes a total') can be judged "
            "from the DOCUMENT TEXT block when one is provided; a criterion about the "
            "image itself (sharpness, lighting, framing) must be judged from the image."
        ),
    },
}
# After the CRITERION line: the scale once more, and the one-token answer.
FAST_INSTRUCTION: str = (
    "Rate this one criterion on the 0-9 scale above: 0-2 is FAIL, 3-5 is MARGINAL, "
    "6-9 is PASS. Answer with one digit."
)
# The scale that wording spells out: the labels read from the answer token
# (llm.client.call_readout) and what llm.confidence.rate_readout adds to a
# digit to make the 1-10 score. A DEFINITION, not a knob: it is tied to the
# score scale (SCORE_LO / SCORE_HI — ten digits for ten scores, digit 0 is
# SCORE_LO) and the verdict bands (SCORE_PASS_MIN / SCORE_MARGINAL_MIN, § The
# score scale and the verdict bands), and "score = digit + 1" is also written
# out in FAST_RUBRICS, FAST_INSTRUCTION, FAST_TEXT_ONLY_SENTENCE's "answer 4",
# the LLMOptions.mode description (LLM_MODE_FIELD_DESCRIPTION) and
# criterion_types()'s mode block (MODE_FAST_SUMMARY), LLM_RESULT's confidence
# FieldSpec (analysis/llm_eval.py), the fast verify scale (llm/prompts.py,
# from VERIFY_SCALE_ANCHORS) and API.md § Fast mode — change all of them
# together.
FAST_DIGITS: tuple[str, ...] = tuple("0123456789")
FAST_SCORE_OFFSET: int = SCORE_LO

# ── Label answers (options.answer {type: label}, kind yesno / choice / levels;
#    build_llm_prompt(answer=…)) ─────────────────────────────────────────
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
# The heading over the answer list, per answer type.
LABEL_HEADINGS: dict[str, str] = {
    "yesno": "Answer yes or no:",
    "choice": "Choose exactly one of these answers:",
    "levels": "Choose exactly one of these levels (listed lowest first):",
}
# One label line of a reasoned label prompt: {label} is the label as a JSON
# string (json.dumps, ensure_ascii=False), {means} its meaning when given.
LABEL_LINE: str = "  - {label}"
LABEL_MEANS_LINE: str = "  - {label} — {means}"
# One label line of a fast label prompt: {symbol} is the readout letter,
# digit or number code (llm/answers.readout_scheme), {label} plain text.
FAST_LABEL_LINE: str = "  {symbol} = {label}"
FAST_LABEL_MEANS_LINE: str = "  {symbol} = {label} — {means}"
# After the list: the reasoned instruction (ANSWER_SCAFFOLD — answer first —
# follows it, spelled out by llm/prompts.py) …
LABEL_INSTRUCTION: str = (
    "Answer this one criterion. Return ONLY this JSON object, filled in — 'answer' is one "
    "of the answers above, copied exactly, 'confidence' is 0-100, and 'reason' is one or "
    "two sentences of evidence:"
)
# … and the fast one, by readout kind (llm/answers.ReadoutScheme.kind).
FAST_LABEL_INSTRUCTION: dict[str, str] = {
    "letters": "Answer with the one letter of your answer.",
    "digits": "Answer with the one digit of your answer.",
    "codes": "Answer with the number of your answer, nothing else.",
}
#
# ── Hits answers (options.answer {"type": "hits"} on llm — llm/prompts.py _hits_prompt /
#    _fast_hits_prompt; ZT-603 phase 3b). The shared prefix (system prompt, image, context line,
#    text block) is the label prompts'; after the text block: CRITERION, HITS_HEADING, then the
#    reasoned HITS_INSTRUCTION + HITS_SCAFFOLD (llm/prompts.py), or the fast readout's instruction by
#    path (llm/answers.hits_scheme): one digit (FAST_SYSTEM_LINE last in the system prompt) or the
#    number written out (FAST_CODES_SYSTEM_LINE). A text-only page uses the *_ANSWER_TEXT_ONLY_SENTENCE
#    pair. The reasoned prompt states no cap (a stated count is exact); a continuation readout reuses
#    the number prompt byte for byte, plus the prefilled assistant message. Pinned by HITS_GOLDEN /
#    FAST_HITS_GOLDEN.
HITS_HEADING: str = "Answer with a count: how many there are, 0 when there are none."
HITS_INSTRUCTION: str = (
    "Answer this one criterion. Return ONLY this JSON object, filled in — 'count' is a whole number, "
    "'confidence' is 0-100, and 'reason' is one or two sentences of evidence:"
)
FAST_HITS_INSTRUCTION: dict[str, str] = {
    "digit": (f"Answer with one digit, {FAST_DIGITS[0]}-{FAST_DIGITS[-1]}; if there are "
              f"{FAST_DIGITS[-1]} or more, answer {FAST_DIGITS[-1]}."),
    "number": "Answer with the number, digits only, nothing else.",
}
#
# ── Value answers (options.answer {"type": "value", "format": text | number | date} on llm —
#    llm/prompts.py _value_prompt / _fast_value_prompt; ZT-603). The shared prefix (system prompt,
#    image, context line, text block) is the label / hits prompts'; after the text block: CRITERION
#    (the criterion's name is the question, its instructions included), VALUE_HEADING and the
#    format's line (VALUE_FORMAT_LINES), then the reasoned VALUE_INSTRUCTION + VALUE_SCAFFOLD
#    (llm/prompts.py; the label prompts' system prompt, body kind `answer`), or the fast
#    FAST_VALUE_INSTRUCTION — a WRITTEN answer (llm.client.call_written: greedy, posted once, at
#    most VALUE_FAST_MAX_TOKENS), its system prompt ending in FAST_VALUE_SYSTEM_LINE (the answer is
#    neither one character nor one number). A text-only page uses the *_ANSWER_TEXT_ONLY_SENTENCE
#    pair. Pinned by VALUE_GOLDEN / FAST_VALUE_GOLDEN (unit-tests/classifier/test_value_answers.py).
VALUE_HEADING: str = "Answer with the value the criterion names, read off the page."
VALUE_FORMAT_LINES: dict[str, str] = {
    "text": "Write it exactly as printed.",
    "number": "Write the number only, digits and a decimal point.",
    "date": "Write the date as YYYY-MM-DD.",
}
VALUE_INSTRUCTION: str = (
    "Answer this one criterion. Return ONLY this JSON object, filled in — 'value' is the value as "
    "a string, or null when it is not on the page, 'confidence' is 0-100, and 'reason' is one or "
    "two sentences of evidence:"
)
# A fast value answer that is not on the page writes NOTHING: the model ends its answer at once
# (only the end token is generated), and llm/answers.read_written_value reads that empty answer
# as not found — there is no sentinel word (a model that writes "not found" anyway has written
# text, read as the value).
FAST_VALUE_INSTRUCTION: str = (
    "Write only the value. When it is not on the page, write nothing: end your answer at once."
)
FAST_VALUE_SYSTEM_LINE: str = "Answer with the value only, nothing else."

# ---------------------------------------------------------------------------
# LLM call behaviour (llm/client.py, llm/usage.py; the document fetch,
# analysis/loading.py)
# ---------------------------------------------------------------------------
# MAX_LLM_RETRIES: how many times to retry if the LLM returns unparseable JSON.
# The seconds ONE model request may take are per model (models.yaml
#   `timeout_s`). Responses are NOT streamed, so that bounds the WHOLE
#   generation — queue, prefill, every reasoning token, the JSON answer — and
#   a timeout is an HTTP error: NOT retried, it fails that criterion
#   (call_model) or that localisation attempt (call_model_json). The wait for
#   the model's concurrency slot is outside it.
# HTTP_CONNECT_TIMEOUT: seconds to wait while establishing the TCP connection.
# FETCH_TIMEOUT: seconds to fetch a `type: "url"` document
#   (analysis/loading.py). Separate from the model timeouts on purpose — a
#   slow remote file server is not a reason to hold a submit request for four
#   minutes.
# FETCH_USER_AGENT: the User-Agent sent with every document-URL and SVG
#   <image> fetch (analysis/loading.py) — some servers 403 httpx's default.
# LLM_CALL_ERROR_MAX_CHARS: the llm_calls row's `error` (llm/usage.py
#   build_row) is the exception's class and message, never a traceback, cut
#   to this many characters.
MAX_LLM_RETRIES: int = 3
HTTP_CONNECT_TIMEOUT: float = 10.0
FETCH_TIMEOUT: float = 120.0
FETCH_USER_AGENT: str = "Classifier/1.0"
LLM_CALL_ERROR_MAX_CHARS: int = 500

# ---------------------------------------------------------------------------
# Measured confidence — a models.yaml `confidence:` block's defaults and
# bounds (llm/models.py ConfidenceConfig / LogprobsConfig / SamplingConfig;
# read through the parsed block by llm/client.py and llm/confidence.py)
# ---------------------------------------------------------------------------
# How a scoring call's confidence is measured is per model (API.md
# § Confidence; models.yaml's header documents each knob). An entry's own
# value wins over each default here, and an entry with no block is all of
# them — method `stated`, which asks the server for nothing extra and is safe
# on any provider. Constants, not env vars. The fast readout's own logprob
# knobs are § Fast mode (FAST_DEFAULT_TOP_LOGPROBS, FAST_DEFAULT_MIN_COVERAGE):
# the same values today, kept apart so raising one never changes the other's
# body. The Literal types of method / headline / fallback / number_tokens /
# via stay written out in llm/models.py.
#
# confidence.method: what is measured — logprobs | sampling | stated.
CONFIDENCE_DEFAULT_METHOD: str = "stated"
# confidence.headline: which number is the top-level `confidence` — stated |
# calibrated (calibrated needs a fitted confidence.calibration).
CONFIDENCE_DEFAULT_HEADLINE: str = "stated"
# confidence.fallback: what is reported when the measurement is missing.
CONFIDENCE_FALLBACK: str = "stated"
# A guided `combine: mean` of reasoned rating calls (rule C) pools on ONE scale: the calls'
# calibrated numbers when every call's headline is calibrated, else every call's STATED number —
# never calibrated and stated numbers mixed (llm/confidence.py mean_stated). Under `headline:
# calibrated` on a signal one call lacks (no logprobs in its response) the pool is therefore on
# the stated numbers: its detail.confidence.calibrated is null, its headline the pooled stated
# number, and this is the note assess adds ({signal} the calibration's signal). Unreachable with
# today's models.yaml (muse-glimmer is calibrated on `stated`, which every call has).
CONFIDENCE_POOLED_STATED_NOTE: str = (
    "headline calibrated on {signal!r}, which not every reference-guided call has; the calls' "
    "stated numbers are pooled and the pooled stated number is the headline"
)
# ── confidence.logprobs (LogprobsConfig: the score token's distribution) ──
# Merged into a SCORE body; copied per entry, never shared. top_logprobs must
# stay at or under the server's --max-logprobs (vLLM's default is 20).
CONFIDENCE_LOGPROBS_DEFAULT_REQUEST: dict = {"logprobs": True, "top_logprobs": 20}
# Where the response keeps the [{token, logprob, <top_key>}] list
# (llm/client.py; the fast readout reads it at the same path).
CONFIDENCE_LOGPROBS_DEFAULT_ENTRIES_PATH: str = "choices.0.logprobs.content"
# The alternatives' key inside each entry.
CONFIDENCE_LOGPROBS_DEFAULT_TOP_KEY: str = "top_logprobs"
# How the tokenizer writes a number — auto | single | digits
# (common.logprobs.NUMBER_TOKEN_MODES).
CONFIDENCE_LOGPROBS_DEFAULT_NUMBER_TOKENS: str = "auto"
# Below this numeric share of the score position the fallback is reported
# (llm/confidence.py assess).
CONFIDENCE_LOGPROBS_DEFAULT_MIN_COVERAGE: float = 0.5
# ── confidence.sampling (SamplingConfig: the distribution of n answers) ───
# Answers per score call, and the bounds an entry's `n` must stay inside (via
# n_param one call holds n slots of the entry's max_concurrent).
CONFIDENCE_SAMPLING_DEFAULT_N: int = 5
CONFIDENCE_SAMPLING_MIN_N: int = 2
CONFIDENCE_SAMPLING_MAX_N: int = 32
# How the n answers are asked for — n_param (one request, `n` in the body) |
# repeat (n requests, one slot each).
CONFIDENCE_SAMPLING_DEFAULT_VIA: str = "n_param"

# ---------------------------------------------------------------------------
# Fast mode — an llm criterion's options.mode (api/, llm/models.py,
# llm/prompts.py, llm/confidence.py, analysis/llm_eval.py,
# analysis/references.py, bin/confidence_calibration.py)
# ---------------------------------------------------------------------------
# The readout's prompt and scale are § Prompt wording, "The fast readout".
# Here: the mode's values, a models.yaml `fast:` block's defaults, the
# adaptive mode's escalation (below), and the wording a CALLER reads (400s, a
# note, the result's reason, an escalation's `why` — tests pin it verbatim).
# Constants, not env vars: a per-model value goes in the entry's `fast:`
# block, which wins over these defaults (the one env var, the escalation
# model, is read by llm/models.py from the name below).
#
# ── The values (api/criterion_options.py LLMOptions.mode, whose Literal a
#    test pins to MODES) ────────────────────────────────────────────────────
# reasoned  the scoring call, as every criterion always ran (null = this);
# fast      the one-token readout alone;
# adaptive  the readout, then — when it is unsure (its confidence under the
#           threshold) or could not be read (incomplete / capped) — the
#           reasoned scoring call on the ESCALATION model.
MODES: tuple[str, ...] = ("reasoned", "fast", "adaptive")
DEFAULT_MODE: str = "reasoned"  # what options.mode null means
# The modes that start with the readout: they need a `fast:` block on the
# criterion's model (api/criterion_options.py reads_out). References guide
# them like any criterion the model answers (ZT-603 phase 7b): each guided
# readout, and an adaptive criterion's escalation, is shown the examples.
READOUT_MODES: tuple[str, ...] = ("fast", "adaptive")
# The prompts build_llm_prompt writes (llm/prompts.py `style`; llm/ never
# imports api/). Adaptive has none of its own: its readout is the fast prompt
# and its escalation the reasoned one.
PROMPT_STYLES: tuple[str, ...] = ("reasoned", "fast")

# ── The answer types (ZT-603 phase 3b: options.answer — llm/answers.py, whose AnswerType /
#    LabelKind Literals a test pins to ANSWER_TYPES / LABEL_KINDS; GET /answer-types)
# rating   a 1-10 score, judged by its pass block {min, marginal_min} (llm's default: the score
#          every criterion always answered; cv / detector are judged in it, fixed);
# hits     a count, judged by {min} (text's default: its matches; llm: "how many X");
# label    one label of a list, judged by {labels}; its `kind` is yesno (yes or no — A = yes,
#          B = no in a readout), choice (one of a list) or levels (one of a list, lowest first);
# value    the value read off the page (llm only), in its `format` — text, number or date; no
#          pass block: PASS when found, FAIL when not.
ANSWER_TYPES: tuple[str, ...] = ("rating", "hits", "label", "value")   # = llm.answers.AnswerType
LABEL_KINDS: tuple[str, ...] = ("yesno", "choice", "levels")           # = llm.answers.LabelKind
# A value answer's formats (= llm.answers.ValueFormat; options.answer.format) and the one
# resolve() fills in when unset. text: the value EXACTLY as the model wrote it, trimmed at both
# ends; number: a JSON number in plain notation (VALUE_NUMBER_* below); date: an ISO YYYY-MM-DD
# full date (VALUE_DATE_PATTERN). The service never rewrites a text value, never guesses a date's
# order (the model reads the page and writes ISO) and never reads a unit, a credit marker or a
# range into a number — such a value uses text.
VALUE_FORMATS: tuple[str, ...] = ("text", "number", "date")
VALUE_DEFAULT_FORMAT: str = "text"
# yesno's two labels, in readout order (A = yes, B = no), and its pass.labels
# when none is sent (a yesno always has a verdict).
YESNO_LABELS: tuple[str, ...] = ("yes", "no")
YESNO_DEFAULT_PASS: tuple[str, ...] = ("yes",)
# options.answer.debias (ZT-603 phase 5, llm/answers.py, analysis/llm_eval.py): the label
# kinds that take it — an ordered list a reversed reading cannot change the meaning of
# (levels, lowest first, would) — and the orders a debiased answer reads, in call order
# (detail.answer.orders[].order): the labels as listed, then reversed (its call label
# `fast_reversed/<name>`, kind fast — llm/client.py _KIND_PREFIXES).
DEBIAS_KINDS: tuple[str, ...] = ("yesno", "choice")
DEBIAS_ORDERS: tuple[str, ...] = ("given", "reversed")
# What a label answer's aggregate defaults to (api/criterion_options.py
# default_aggregate and the AnswerSpecs GET /answer-types serves both read
# this — llm/ never imports api/): judged (the answer has a verdict — a yesno, or a choice /
# levels with pass.labels) = worst / worst (every page must pass), unjudged (a choice / levels
# without pass.labels, which has no verdict) = mean / mean (the label mixture).
LABEL_AGGREGATE: dict[str, dict[str, str]] = {
    "judged": {"pages": "worst", "documents": "worst"},
    "unjudged": {"pages": "mean", "documents": "mean"},
}
# A judged label answer PASSES iff its P(pass) — rounded with
# DETAIL_FLOAT_DECIMALS first, the stored `detail.unit.bands.PASS` —
# is OVER this (a tie FAILS; never MARGINAL). llm/answers.py and units/ (judging,
# combining) judge, pick and read a stored answer back by it, and the wording that
# states the line (ANSWER_JUDGING, LABEL_AGGREGATE_NOTE, the AnswerSpecs,
# detail.answer's declaration, detail.unit's in units/detail.py UNIT_DETAIL,
# LLM_RESULT's note) is composed from it.
LABEL_PASS_ABOVE: float = 0.5
# Which answer types each criterion type takes, its first entry the default (the type it judged on in
# the live build). A criterion type missing here takes none and is judged in FIXED_ANSWER_TYPE.
ANSWER_TYPES_BY_CRITERION: dict[str, tuple[str, ...]] = {
    "llm": ("rating", "hits", "label", "value"),
    "text": ("hits", "rating"),
}
FIXED_ANSWER_TYPE: str = "rating"                                      # cv, detector
DEFAULT_ANSWER_TYPE_BY_CRITERION: dict[str, str] = {
    "llm": "rating", "text": "hits", "cv": FIXED_ANSWER_TYPE, "detector": FIXED_ANSWER_TYPE,
}
# The criterion types that take options.answer (api/schemas.py refuses the key on the rest, by
# ANSWER_FIXED_RATING; api/criterion_options.py reports_answer / default_aggregate,
# CriterionInput.resolved_options and ANSWER_APPLIES_TO read it).
ANSWER_CRITERION_TYPES: tuple[str, ...] = tuple(ANSWER_TYPES_BY_CRITERION)
# The answer types reported as detail.answer (a model answered them): llm hits, label and value.
ANSWER_DETAIL_TYPES: dict[str, tuple[str, ...]] = {"llm": ("hits", "label", "value")}
# The rules each type combines with, at pages and documents (a value has no mean and no sum).
ANSWER_RULES: dict[str, tuple[str, ...]] = {
    "rating": ("any", "worst", "all", "mean"),
    "hits": ("any", "worst", "all", "mean", "sum"),
    "label": ("any", "worst", "all", "mean"),
    "value": ("any", "worst", "all"),
}
HITS_DEFAULT_PASS_MIN: int = 1
HITS_AGGREGATE: dict[str, str] = {"pages": "sum", "documents": "sum"}  # text and llm
TEXT_RATING_AGGREGATE: dict[str, str] = {"pages": "any", "documents": "any"}   # text rating
# A value's default aggregate (api/criterion_options.py default_aggregate and the value AnswerSpec
# both read it): any / any — the FIRST member (page, then document, in order) that found it
# answers, kept whole ("the sheet that gives it answers"); none found, the first member's FAIL.
VALUE_AGGREGATE: dict[str, str] = {"pages": "any", "documents": "any"}

# ── A `fast:` block's defaults and bounds (llm/models.py FastConfig) ──────
# fast.calibration / fast.escalate_below are keyed by answer type, then a
# label's kind ({rating, hits, label: {yesno, choice, levels}} — ANSWER_RULES'
# types and LABEL_KINDS; llm/models.py FastCalibrations / FastThresholds; a value
# answer has an escalate_below.value leaf and NO calibration leaf yet — its fast confidence
# is the raw probability of the whole written answer, and the form a fitted leaf takes is
# left to its fitting step, so fast.calibration.value is refused at load): a
# hits or label calibration is applied at run time; bin/confidence_calibration.py
# --mode fast fits the rating's and (ZT-603 phase 5, --answer yesno | choice) the
# label yesno / choice ones. fast.calibration also takes FAST_VERIFY_CALIBRATION —
# the BOX loop's fast verify readout (llm/boxes.py _verify_fast), a temperature that
# bin/grounding_experiment.py --fit-verify fits — which is no answer type, so it has
# no escalate_below (FastConfig.calibration_for reads it; escalate_below_for refuses it).
FAST_VERIFY_CALIBRATION: str = "verify"
# The temperatures a log-loss calibration fit tries (bin/confidence_calibration.py's
# rating / choice temperature and its Platt grid's temperature axis,
# bin/grounding_experiment.py --fit-verify): log-spaced from MIN to MAX, 1.0 — the raw
# readout — one of them.
CALIBRATION_TEMPERATURE_MIN: float = 0.25
CALIBRATION_TEMPERATURE_MAX: float = 8.0
CALIBRATION_TEMPERATURE_STEPS: int = 81
CALIBRATION_TEMPERATURE_GRID: tuple[float, ...] = tuple(
    round(CALIBRATION_TEMPERATURE_MIN
          * (CALIBRATION_TEMPERATURE_MAX / CALIBRATION_TEMPERATURE_MIN)
          ** (i / (CALIBRATION_TEMPERATURE_STEPS - 1)), 4)
    for i in range(CALIBRATION_TEMPERATURE_STEPS)
)
# The readout letters a label answer is listed with (fast.alphabet's
# default): the 26 capitals, then the 26 small letters — one token each on
# both fast models (box probe 2026-11-13). A model's one-token label_cap is
# min(len(alphabet), fast.top_logprobs - 1); above it the readout writes
# number codes (ANSWER_CODE_TIERS).
FAST_DEFAULT_ALPHABET: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
# The fewest characters a fast.alphabet may have (yes / no needs two).
FAST_MIN_ALPHABET: int = 2
# A number-code readout's token field = the code's width + this (a lead
# token, or the end of the answer, has room).
FAST_CODES_EXTRA_TOKENS: int = 1
# The lowest headline a readout can report — the adaptive signal's floor, by
# answer type (GET /answer-types signal_floor; an escalate_below at or under
# it never escalates on confidence).
ANSWER_SIGNAL_FLOORS: dict[str, str] = {
    "rating": "34 (three bands: the winning band holds at least a third); 50 with no MARGINAL band — a "
              "fitted escalate_below.rating holds for the default bands only, so a non-default pass block "
              "under adaptive sends its own options.escalate_below",
    "hits": "none — the verdict reads the likeliest count, so its side can hold under half",
    "label": "judged: 50 (two sides: the verdict's side holds at least half); a choice / levels "
             "without pass.labels (no verdict): 100 / the number of labels (the top label holds at "
             "least an even share)",
    "value": "none — the signal is the probability of the whole written answer, a product over "
             "its tokens, which a long value can hold under half",
}
# The load-time floor on fast.top_logprobs: every digit, plus one more token.
FAST_MIN_TOP_LOGPROBS: int = len(FAST_DIGITS) + 1
# Alternatives asked for — vLLM's --max-logprobs default; never above the server's.
FAST_DEFAULT_TOP_LOGPROBS: int = 20
# Below this share of the answer position on the labels, the readout is incomplete.
FAST_DEFAULT_MIN_COVERAGE: float = 0.5
# The probability cap: an unseen_bound at or above it refuses the readout.
FAST_DEFAULT_MAX_UNSEEN_MASS: float = 0.02
# Merged into a fast body (greedy); copied per entry, never shared.
FAST_DEFAULT_EXTRA_BODY: dict = {"temperature": 0}
# A hits readout (llm/answers.hits_scheme, common.logprobs.codes): ONE digit when the answer's up_to
# is at most it (every count below up_to read exactly) — HITS_DIGIT_TOP means "HITS_DIGIT_TOP or
# more" — else the number written out, at most HITS_READOUT_MAX_DIGITS digits (one more digit reads
# as "10**max or more").
HITS_DIGIT_TOP: int = int(FAST_DIGITS[-1])                             # 9
HITS_READOUT_MAX_DIGITS: int = len(str(HITS_CAP))                      # 4 at the default cap
# The number path's first readout: the digits, a lead token and the end (FAST_CODES_EXTRA_TOKENS each).
HITS_NUMBER_MAX_TOKENS: int = HITS_READOUT_MAX_DIGITS + 2 * FAST_CODES_EXTRA_TOKENS
# The one-digit path's readout: the digit with the same allowance — a lead token, then the position
# after the digit, where a run past it is measured (with no room there a lead hid every run-past).
HITS_DIGIT_MAX_TOKENS: int = 1 + 2 * FAST_CODES_EXTRA_TOKENS
# A fast value answer's token ceiling (llm.client.call_written: the value WRITTEN out, greedy,
# posted once). Sized for a long text value — a service address, two account holders, an inverter
# make and model — with room to spare; an answer that reaches it (finish_reason length) is never
# read (VALUE_READOUT_CEILING: a unit error in mode fast, an escalation in mode adaptive).
VALUE_FAST_MAX_TOKENS: int = 64
# fast.prefill's defaults (llm/models.py PrefillConfig): the body keys that make the server continue
# the final assistant message (vLLM v0.27.1 and llama.cpp b10840 both take these two — API.md § Answers),
# the path probability under which an open digit branch stays unresolved, the extra calls per unit,
# and the token texts that END a written number besides an empty / whitespace-only token (the box
# probe reports each model's end entry; an entry whose end token differs sets its own end_tokens).
FAST_PREFILL_DEFAULT_BODY: dict = {"continue_final_message": True, "add_generation_prompt": False}
FAST_DEFAULT_RESOLVE_MIN_MASS: float = 0.005
FAST_DEFAULT_RESOLVE_MAX_CALLS: int = 8
FAST_PREFILL_DEFAULT_END_TOKENS: tuple[str, ...] = ("<|im_end|>", "<|endoftext|>")

# ── Adaptive: the escalation model and the threshold (llm/models.py
#    parse_registry / FastConfig.escalate_below, api/criterion_options.py
#    LLMOptions.escalate_below, analysis/llm_eval.py _adaptive) ───────────
# The env var naming the ONE models.yaml entry an adaptive criterion
# escalates to — read by llm/models.py parse_registry from the env mapping it
# is given (never at config import). Unset or empty = the registry `default`.
# An id that is not in models.yaml stops startup (decided on static facts —
# no DNS at load); an unavailable entry (its key unset) logs a startup WARN
# and makes adaptive a 400 at submit. It may be external (an https entry
# with a key): the operator designates it, and GET /models `escalation`
# reports where adaptive may send pages.
ESCALATION_MODEL_ENV: str = "CLASSIFIER_ESCALATION_MODEL"
# The bounds of a threshold — options.escalate_below and an entry's
# fast.escalate_below.<answer type>[.<label kind>]: the readout's 0-100 confidence under it
# escalates (0 = never on confidence, only an incomplete / capped readout;
# 100 = always, unless the readout says 100).
ESCALATE_BELOW_MIN: int = 0
ESCALATE_BELOW_MAX: int = 100
# fast.escalate_below for an answer type the entry does not set. A guess
# until bin/confidence_calibration.py --mode fast's escalation curve sets it
# per model.
FAST_DEFAULT_ESCALATE_BELOW: int = 80

# ── The wording a caller reads ──────────────────────────────────────────
# 400: a request-level `mode` (api/schemas.py, api/reference_schemas.py,
# api/assess.py and api/references.py's multipart forms).
MODE_NOT_REQUEST_LEVEL: str = (
    "mode is per criterion: set options.mode on each llm criterion. A request has a "
    "`model` default because job-wide calls (the references \"auto\" selection) need one; "
    "nothing job-wide has a mode"
)
# 400: `mode` at a criterion's top level (api/schemas.py CriterionInput).
MODE_IN_OPTIONS: str = (
    "mode belongs in options: options.mode on an llm criterion (reasoned | fast | adaptive)"
)
# 400: options.mode on a type that has none, by type (api/schemas.py).
MODE_REFUSED_BY_TYPE: dict[str, str] = {
    "text": "only an llm criterion has a mode (reasoned | fast | adaptive); a text criterion "
            "is a deterministic search of the text layer — no model answers it",
    "detector": "only an llm criterion has a mode (reasoned | fast | adaptive); a detector "
                "criterion is answered by the open-vocabulary detector — no model reasons "
                "about it",
    "cv": "only an llm criterion has a mode (reasoned | fast | adaptive); a cv criterion is "
          "answered by an OpenCV detector, the detector service or its llm fallback, which "
          "always runs reasoned — use an llm criterion for a fast readout",
}
# 400: options.escalate_below set (a value, not null) on an llm criterion
# whose mode is not 'adaptive' (api/criterion_options.py LLMOptions), and the
# key on another type, which has no such option (api/schemas.py
# CriterionInput).
ESCALATE_BELOW_NEEDS_ADAPTIVE: str = (
    "escalate_below is the adaptive mode's threshold (a readout whose confidence is under "
    "it escalates to the reasoned call); set options.mode 'adaptive' or drop escalate_below"
)
ESCALATE_BELOW_NOT_LLM: str = (
    "only an llm criterion with options.mode 'adaptive' has an escalation threshold; drop "
    "escalate_below"
)
# 400: options.mode 'fast' / 'adaptive' (both start with the readout) on an
# effective model with no `fast:` block (api/schemas.py check_model_rules).
# {name}, {mode}, {model}, {source} (READOUT_MODEL_SOURCE: where the model
# came from), {starts} (READOUT_ADAPTIVE_STARTS for adaptive, else empty) and
# {capable} (Registry.fast_ids(), else READOUT_NONE_CAPABLE) filled in.
READOUT_NO_FAST_BLOCK: str = (
    "criterion {name!r} has options.mode {mode!r}, and its model {model!r} ({source}) has no "
    "`fast` block in models.yaml — its reasoning cannot be turned off{starts}; fast-capable "
    "models: {capable} (GET /models supports.fast) — set options.model to one, or use mode "
    "'reasoned'"
)
READOUT_MODEL_SOURCE: dict[str, str] = {
    "option": "its options.model",
    "request": "the request's `model`",
    "default": "the registry default",
}
READOUT_ADAPTIVE_STARTS: str = " (adaptive starts with the fast readout)"
READOUT_NONE_CAPABLE: str = "none on this container"
# The role each model plays in api/assess.py's 400 for a text-only model on a
# photo with no OCR: the criterion's own model, and an adaptive criterion's
# escalation model, which must answer its items too ("'q' (escalation model
# 'x')").
TEXT_ONLY_MODEL_ROLES: dict[str, str] = {"model": "model", "escalation": "escalation model"}
# 400: an adaptive criterion while the escalation model is unavailable (its
# API key variable unset) — api/schemas.py check_model_rules.
ADAPTIVE_ESCALATION_UNAVAILABLE: str = (
    "criterion {name!r} has options.mode 'adaptive', and the escalation model {model!r} ("
    + ESCALATION_MODEL_ENV + "; GET /models escalation) is unavailable: {reason} — make it "
    "available, point " + ESCALATION_MODEL_ENV + " at an available entry, or use mode "
    "'fast' or 'reasoned'"
)
# A fast result's `reason` (llm/confidence.py rate_readout): a readout writes
# none, so the service writes the band probabilities — a reference-guided `mean` of
# readouts their POOL's, the readouts' averaged distribution (mean_readouts, rule C). A
# reference keeps it in its
# `observed` entry only — never as `expected.reason` (references/finalize.py
# observed_expected), so it never becomes an example's caption.
FAST_REASON: str = (
    "Fast readout (no reasoning): PASS {PASS:.2f}, MARGINAL {MARGINAL:.2f}, FAIL {FAIL:.2f}."
)
# A readout that failed its unit names the fix (analysis/llm_eval.py — an
# incomplete / capped readout in mode 'fast', a model that lost its fast
# block): appended after the message.
FAST_UNIT_ERROR_FIX: str = " — use mode 'reasoned' for this criterion"
# detail.escalation.why (analysis/llm_eval.py _adaptive) when the readout's
# confidence was under the threshold. An incomplete / capped readout's why is
# the readout's own summary ("readout incomplete: …" / "probability cap
# reached: …").
ESCALATION_WHY_CONFIDENCE: str = "confidence {signal} < {threshold}"
# detail.escalation.error when the escalation could not run at all
# (analysis/llm_eval.py _escalate): the entry lost its key after submit, or a
# text-only escalation model met a page with no text. A failed call's error
# is the call's own message.
ESCALATION_UNAVAILABLE_AT_RUN: str = "escalation model {model!r} is unavailable: {reason}"
ESCALATION_NO_TEXT: str = (
    "escalation model {model!r} is text-only and this page has no text layer (source "
    "{source!r})"
)
# The unit's error when the readout could not be read AND the escalation
# failed — the only adaptive case with no answer (analysis/llm_eval.py).
ADAPTIVE_BOTH_FAILED: str = (
    "{readout} — and the escalation to model {model!r} failed: {error}"
)
# detail.escalations.summary — the adaptive tally over the pages a result
# covers, rewritten at every aggregate level (analysis/llm_eval.py
# combine_escalations): "escalated on 2 of 5 pages", and — only when an
# escalation failed (the readout's answer stood there) — the tail, "escalated
# on 2 of 5 pages and 1 escalation failed". {escalated}, {units} and
# {failed} filled in; each noun is (singular, plural), the singular for a
# count of exactly 1. An llm unit is always one page (no document scope).
ESCALATIONS_SUMMARY: str = "escalated on {escalated} of {units} {unit_noun}"
ESCALATIONS_SUMMARY_FAILED: str = " and {failed} {failed_noun} failed"
ESCALATIONS_UNIT_NOUNS: tuple[str, str] = ("page", "pages")
ESCALATIONS_FAILED_NOUNS: tuple[str, str] = ("escalation", "escalations")
# GET /criterion-types `mode` block (api/criterion_options.py
# criterion_types): where options.mode applies, what each mode does, where
# the escalation model is described, how the threshold resolves, identity.
MODE_APPLIES_TO: str = (
    "llm criteria (a 400 on cv / text / detector, and at the top level of a request or a "
    "criterion)"
)
ESCALATION_CATALOG: str = "GET /models escalation"
MODE_FAST_SUMMARY: str = (
    "reasoning off, one token: a digit 0-9 read from its probabilities (score = digit + 1); "
    "a label answer: one letter (or digit / number code) per label; a hits answer: one digit "
    "0-9, or the number written out with its unwritten digit branches resolved by prefilled "
    "continuations (models.yaml fast.prefill); a value answer: the value written out greedily, "
    "its confidence the probability of the whole written answer; no model-written reason; with "
    "options.reference each readout is shown the reference examples (a fast rating's caption "
    "prints the score - 1, its 0-9 digit scale); the box loop runs per options.boxes.mode "
    "(default reasoned), on the criterion's own model"
)
MODE_ADAPTIVE_SUMMARY: str = (
    "the fast readout first; when its confidence is under the threshold, or it could not be "
    "read (incomplete / the probability cap), the reasoned scoring call on the escalation "
    "model (" + ESCALATION_MODEL_ENV + ", GET /models escalation) answers instead — its "
    "answer, detail.model and detail.confidence; detail.escalation says what happened. A "
    "failed escalation keeps a complete readout's answer. With options.reference the readout "
    "and the escalation's reasoned call are shown the same reference examples (the escalation "
    "planned for its own model's images per prompt); the box loop runs per options.boxes.mode "
    "(default reasoned), on the criterion's own model"
)
ESCALATE_BELOW_RESOLUTION: str = (
    "options.escalate_below (adaptive only), else the criterion's model's models.yaml "
    "fast.escalate_below.<answer type>[.<label kind>] (GET /models fast.escalate_below), else the service "
    "default"
)
MODE_IDENTITY_NOTE: str = (
    "options.mode and options.escalate_below are not part of a criterion's identity "
    "('reasoned' equals unset)"
)
# LLMOptions.mode's description (api/criterion_options.py; served in GET
# /criterion-types options_schema). "score = digit + 1" is written out here too
# (FAST_DIGITS' list).
LLM_MODE_FIELD_DESCRIPTION: str = (
    "How the model answers. 'reasoned' (the default; null is the same): the "
    "model reasons and writes {score, verdict, confidence, reason}. 'fast': "
    "reasoning off and ONE generated token — a digit 0-9 read from its "
    "probabilities (score = digit + 1; a label options.answer reads one letter, "
    "digit or number code per label instead, a hits answer one digit or the "
    "number written out, a value answer the value written out), ~0.2-0.6 s "
    "instead of seconds, no "
    "model-written reason; only on a model with a models.yaml `fast` block "
    "(GET /models supports.fast — a 400 otherwise); with options.reference "
    "each readout is shown the reference examples. 'adaptive': the fast "
    "readout first; when its confidence is "
    "under escalate_below, or it could not be read, the reasoned call on the "
    "escalation model (GET /models escalation — it may be an external host) "
    "answers instead; needs the fast block too and an available escalation "
    "model; with options.reference the readout and the escalation are shown "
    "the same reference examples. Per criterion only: there is no "
    "request-level mode. The box loop runs per options.boxes.mode (default "
    "reasoned), on the criterion's own model."
)
# GET /criterion-types mode.box_loop: the box loop's own mode is elsewhere.
MODE_BOX_LOOP_POINTER: str = (
    "the box loop has its own mode, options.boxes.mode (GET /criterion-types box_loop.mode); "
    "it never follows options.mode"
)

# ── Answers (options.answer: rating / hits / label — llm/answers.py,
#    api/criterion_options.py LLMOptions.answer, api/schemas.py,
#    api/reference_schemas.py, api/references.py, analysis/llm_eval.py,
#    analysis/aggregate.py) ──────────────────────────────────────────────
# The prompt wording is § Prompt wording, "Label answers" / "Hits answers"; the
# caps are § Criterion input caps. Every named 400 an answer can get, then the
# run-time wording. Where a 400 READS "options.answer: …" the location is
# added by pydantic (common.validation.format_errors writes the field path: the `answer` field
# validators' text — llm/answers.check_shape / check_answer — starts at
# "answer…", an options model validator's at the option name) or by the
# CriterionInput raise site — the constant holds only the text after it; the
# check_model_rules, _shape and from_job ones are whole. Placeholders are
# filled at the raise site; every refusal of an answer type, a kind, a pass
# block, a pass key, an up_to or a field's type ends with that type's accepted
# schema ({accepts}: ANSWER_ACCEPTS, below).
#
# 400s from the `answer` field validator, mode "before" (llm/answers.check_shape):
# the shape, before pydantic's union errors. {null_means}: ANSWER_NULL_MEANS;
# {types}: the criterion type's answer types; {criterion_accepts}: CRITERION_ACCEPTS.
ANSWER_SHAPE: str = "answer must be null ({null_means}) or an object; {accepts}; got {got}"
ANSWER_TYPE_UNKNOWN: str = (
    "answer.type must be one of {types}: {criterion_accepts} (GET /answer-types); got {got}"
)
# A list key on the wrong kind ({key}: labels / levels), with the hint for it.
ANSWER_LIST_KEY: str = "answer.{key} is not a {what} field: {hint}; {accepts}"
ANSWER_LIST_KEY_HINTS: dict[str, str] = {
    "yesno": "yesno's labels are fixed (yes, no) — describe them with yes_means / no_means",
    "choice": "a choice lists its answers in labels",
    "levels": "levels lists its answers in levels, lowest first",
}
# A key the type / kind does not take (other than labels / levels above) —
# `pass_` included: the field is `pass` — and a field of the wrong JSON type, so
# no 400 reaches the caller as pydantic's union-branch error
# ("options.answer.label.choice.labels: …"). {what}: rating, hits, label yesno, ….
ANSWER_UNKNOWN_KEY: str = "answer.{key} is not a {what} field; {accepts}"
# answer.debias on a type / kind that does not take it (DEBIAS_KINDS): {what} as above, {why}
# by the type / kind (ANSWER_DEBIAS_WHY).
ANSWER_DEBIAS_KIND: str = (
    "answer.debias is not a {what} field: debias reads a label list in both orders and "
    "averages the two readouts, which only a label yesno or choice takes ({why}); {accepts}"
)
ANSWER_DEBIAS_WHY: dict[str, str] = {
    "rating": "a 1-10 score has no list to reverse",
    "hits": "a count has no list to reverse",
    "label levels": "levels are listed lowest first, and reversing them would change what the "
                    "order means",
    "value": "a value read off the page has no list to reverse",
}
# answer.pass on a value answer (llm/answers.check_shape): its verdict is whether it was found.
VALUE_PASS_REFUSED: str = (
    "answer.pass is not a value field: a value's verdict is whether it was found (PASS, score "
    f"{SCORE_HI}) or not (FAIL, score {SCORE_LO}), so it takes no pass block; {{accepts}}"
)
ANSWER_FIELD_TYPE: str = "answer.{key} must be {expected}; got {got}; {accepts}"
ANSWER_FIELD_EXPECTED: dict[str, str] = {
    "labels": "a list of labels",
    "levels": "a list of levels, lowest first",
    "pass_rating": f"a number {SCORE_LO}-{SCORE_HI} (not a bool), or null",
    "pass_hits": "a whole number (not a bool), or null",
    "pass_labels": "a list of label strings, or null",
    "up_to": "a whole number (not a bool), or null",
    "yes_means": "a string or null",
    "no_means": "a string or null",
    "debias": "true, false or null",
    "format": "one of " + ", ".join(VALUE_FORMATS[:-1]) + " or " + VALUE_FORMATS[-1] + ", or null",
}
ANSWER_LABEL_SHAPE: str = (
    "answer.{key}[{i}] must be a string or {{\"label\": string, \"means\": string or null}}; "
    "got {got}; {accepts}"
)
# The {got} of ANSWER_SHAPE / ANSWER_FIELD_TYPE / ANSWER_LABEL_SHAPE
# (llm/answers.py _describe), JSON-flavoured: null / true / false as JSON
# writes them, a number as written, a string quoted and cut after
# ANSWER_GOT_MAX_CHARS characters (then "cut"), an object by its keys, a
# list by its length.
ANSWER_GOT: dict[str, str] = {
    "null": "null",
    "true": "true",
    "false": "false",
    "cut": "…",
    "object": "an object with keys {keys}",
    "no_type": "an object with no type",
    "no_kind": "no kind",
    "list": "a list of {n}",
}
ANSWER_GOT_MAX_CHARS: int = 40
ANSWER_LABEL_BLANK: str = (
    "answer.{key}[{i}] is blank once spaces, brackets, quotes, '.' and ':' are trimmed; a "
    "label needs 1-{max} characters; {accepts}"
)
ANSWER_LABEL_TOO_LONG: str = (
    "answer.{key}[{i}] is {n} characters; a label may have at most {max} (say more in its "
    "means); {accepts}"
)
# {where}: labels[2].label, labels[0].means, yes_means, no_means, … — a
# control character (Unicode category Cc: \n, \r, \t included) would fake a
# line of the readout list, and an invisible format character (Cf: a
# zero-width space, a bidi override, a soft hyphen) would make two labels
# that display alike pass as different.
ANSWER_TEXT_CONTROL: str = (
    "answer.{where} contains a control or invisible format character (U+{code:04X}); a "
    "label or a meaning is one line of plain text; {accepts}"
)
ANSWER_MEANS_TOO_LONG: str = "answer.{where} is {n} characters; at most {max}; {accepts}"
ANSWER_TOO_FEW_LABELS: str = "answer.{key} needs at least {min} labels; got {n}; {accepts}"
ANSWER_LIST_TOO_LONG: str = (
    "answer lists {n} characters of labels and meanings; at most {max} — every label is "
    "written into the prompt; {accepts}"
)
# 400s from the `answer` field validator, mode "after" (llm/answers.check_answer):
# labels and `pass.labels` against each other, by llm/answers.label_key (and
# RATING_PASS_ORDER, below).
ANSWER_LABELS_DUPLICATE: str = (
    "answer.{key} repeats a label: {a!r} and {b!r} are the same ignoring case, repeated "
    "spaces, Unicode compatibility forms (a fullwidth 'Ａ' is 'A'), and spaces, brackets, "
    "quotes, '.' and ':' at either end; {accepts}"
)
ANSWER_PASS_UNKNOWN: str = (
    "answer.pass.labels names {name!r}, which is not one of the labels; {accepts}"
)
ANSWER_PASS_DUPLICATE: str = "answer.pass.labels names one label twice: {a!r} and {b!r}; {accepts}"
ANSWER_PASS_ALL: str = (
    "answer.pass.labels names every label, so nothing could FAIL; leave at least one out; {accepts}"
)
# 400s from the LLMOptions model validator ("options: …"). {type}: hits, label choice, value, ….
# options.hint belongs to the rating answer alone: ANY hint (auto included) on another answer type
# is refused — unset, the echo shows hint null and options_used carries no hint.
ANSWER_HINT_REFUSED: str = (
    "hint {hint!r} picks a rating's 1-10 rubric, and a {type} answer (options.answer) has none; "
    "drop hint"
)
ANSWER_BOXES_REFUSED: str = (
    "boxes locates the feature a criterion asks about, and a {type} answer names no single "
    "feature; only a rating, a label yesno (where the answer is yes) or a value (where it was "
    "found) locates"
)
# answer.debias true on a criterion that makes no readout (mode reasoned, or unset). {mode}:
# the criterion's options.mode (reasoned when unset); {accepts}: the kind's accepted schema.
ANSWER_DEBIAS_NEEDS_READOUT: str = (
    "answer.debias reads the labels in both orders from two fast readouts, and options.mode "
    "{mode!r} makes no readout (a reasoned call states one answer); set options.mode 'fast' or "
    "'adaptive', or drop debias; {accepts}"
)
# 400s at CriterionInput (api/schemas.py; the raise site adds the location). options.answer on a
# criterion type that takes none (cv, detector) is ANSWER_FIXED_RATING, below.
ANSWER_TOO_MANY_LABELS: str = (
    "criterion {name!r} has {n} labels; this server allows at most {max} ("
    + ANSWER_MAX_LABELS_ENV + ") — merge rare labels into 'other' or raise it"
)
# A choice / levels without pass.labels has no verdict of its own, so it cannot count toward the
# overall verdict: only with score: false (which leaves the criterion out of the overall).
ANSWER_PASS_REQUIRED: str = (
    "criterion {name!r}: a label {kind} without pass.labels has no verdict, so it cannot count "
    "toward the overall verdict; name the labels that PASS, or set score: false to report the "
    "label without a verdict, left out of the overall; {accepts}"
)
ANSWER_PASS_EMPTY: str = (
    "criterion {name!r}: pass.labels is empty, so nothing could PASS; name the labels that PASS, "
    "or drop pass (a choice / levels then has no verdict and needs score: false); {accepts}"
)
# "options.aggregate: …"
ANSWER_UNJUDGED_CHOICE_MEAN_ONLY: str = (
    "criterion {name!r}: a choice without pass.labels has no verdict, so no best or worst label "
    "to pick; aggregate it by mean (the default), or name the labels that PASS — levels can take "
    "any / worst on their order; {accepts}"
)
# 400s from api/schemas.py check_model_rules (whole): the fast readout's
# scheme on the criterion's model (llm/answers.readout_scheme raises
# AnswerSchemeError; its reason picks one).
ANSWER_READOUT_LETTER_COLLIDES: str = (
    "criterion {name!r}: label {label!r} is itself a readout letter on model {model!r}, so "
    "its fast readout reads digits " + FAST_DIGITS[0] + "-" + FAST_DIGITS[-1] + ", which "
    "fit " + str(len(FAST_DIGITS)) + " labels; it has {n} — rename the single-letter labels "
    "(e.g. 'grade A'), or use mode 'reasoned'"
)
ANSWER_READOUT_DIGIT_COLLIDES: str = (
    "criterion {name!r}: its fast readout reads digits (a label is a readout letter), and "
    "label {label!r} is itself a digit or a number starting with a readout digit — rename "
    "it, or use mode 'reasoned'"
)
ANSWER_READOUT_CODE_COLLIDES: str = (
    "criterion {name!r}: its {n} labels are over model {model!r}'s one-token label_cap "
    "{cap}, so the fast readout writes the numbers {lo}-{hi}, and label {label!r} is a "
    "number the readout could take for one of them (equal to one, the start of some, or one "
    "followed by more digits) — rename it, or use mode 'reasoned'"
)
ANSWER_READOUT_TOO_MANY: str = (
    "criterion {name!r}: its {n} labels are more than a fast readout can number (at most "
    "{max}, the codes " + str(ANSWER_CODE_TIERS[-1][1]) + "-" + str(ANSWER_CODE_TIERS[-1][1] + ANSWER_CODE_TIERS[-1][0] - 1) + ") — use mode 'reasoned', or merge rare "
    "labels into 'other'"
)
# The fast prompt shows each label without the model's fast.strip_markers
# (llm/prompts.py), so the readout's rules read the labels as SHOWN: one that
# is blank, or the same as another, once the markers are gone is refused.
ANSWER_READOUT_MARKER_BLANK: str = (
    "criterion {name!r}: model {model!r}'s fast prompt removes its chat-template markers "
    "(fast.strip_markers) from the labels, and label {label!r} is blank without them — "
    "rename it, or use mode 'reasoned'"
)
ANSWER_READOUT_MARKER_SAME: str = (
    "criterion {name!r}: model {model!r}'s fast prompt removes its chat-template markers "
    "(fast.strip_markers) from the labels, and labels {a!r} and {b!r} are the same without "
    "them — rename one, or use mode 'reasoned'"
)
# 409: POST /references from_job on a completed job whose result records no
# request — no result.request.criteria, which from_job reads the job's criteria
# from (api/references.py _resolve_from_job); {job_id} filled in.
FROM_JOB_NO_REQUEST: str = (
    "the result of job {job_id!r} records no request (result.request.criteria), so from_job "
    "cannot read its criteria; send criteria explicitly, with the page as 'document'"
)
# A unit error at run time (analysis/llm_eval.py _answer_readout, for a label or a hits
# readout's scheme — llm/answers.hits_scheme): the scheme
# computed on the run-time registry no longer fits (a models.yaml change
# since submit); {why} is the scheme's own 400 wording. FAST_UNIT_ERROR_FIX
# is appended.
READOUT_SCHEME_CHANGED: str = (
    "model {model!r} can no longer read this criterion's answer in one readout ({why}; the "
    "registry changed after this job was submitted)"
)
# A debiased label answer's readout refused (incomplete / capped) in EITHER order is the
# readout's failure (analysis/llm_eval.py _answer_readout): its summary — and its
# service_summary — names the order ({order}: DEBIAS_ORDERS); then, as any refused readout,
# a fast unit's error (FAST_UNIT_ERROR_FIX appended) or an adaptive escalation's `why`.
DEBIAS_READOUT_REFUSED: str = "{summary} (the {order}-order readout of a debiased answer)"
# A number-code readout's probability cap (llm/client.py call_readout): the
# summary, then (after "; ") the knobs. The two together are the
# ReadoutCapped summary, read both as a fast unit's error (FAST_UNIT_ERROR_FIX
# appended) and as an adaptive escalation's `why` — worded for both.
CODES_CAP_SUMMARY: str = (
    "probability cap reached: the number answer ({n} labels, over this model's one-token "
    "label_cap {label_cap}) was not settled — {unresolved} went to number groups the model "
    "did not write and up to {unseen} to numbers not listed (fast.max_unseen_mass {cap})"
)
CODES_CAP_KNOBS: str = (
    "raising fast.top_logprobs does not help a number answer; a reasoned answer settles it "
    "(mode 'adaptive' escalates to one)"
)
# A label readout's `reason` (llm/answers.rate_label; a reference-guided `mean` of readouts
# over their pool, the averaged distribution — guided_mean, rule C): the top labels by
# probability (FAST_LABEL_REASON_TOP_N, ties in list order) and, judged,
# P(pass) — FAST_LABEL_REASON_UNJUDGED for a choice / levels without
# pass.labels (no verdict). Every number is printed with {decimals} places — the raise site
# passes DETAIL_FLOAT_DECIMALS — so the P(pass) shown is the stored, rounded
# one the verdict was read from (two PASS / FAIL sides never print alike).
FAST_LABEL_REASON: str = "Fast readout (no reasoning): {top}; P(pass) {p:.{decimals}f}."
FAST_LABEL_REASON_UNJUDGED: str = "Fast readout (no reasoning): {top}."
FAST_LABEL_REASON_LABEL: str = "'{label}' {p:.{decimals}f}"
FAST_LABEL_REASON_SEP: str = ", "
FAST_LABEL_REASON_TOP_N: int = 3
# A fast value answer's `reason` (llm/answers.rate_written_value): a written answer states no
# reason, so the service writes what was written — as a JSON string, so a line break shows as
# \n — and the probability of the whole written answer (its tokens' product, {decimals}:
# DETAIL_FLOAT_DECIMALS), or that it was not on the page (the model wrote an empty answer; {p}
# the probability of that answer — its end token's).
FAST_VALUE_REASON: str = "Fast readout (no reasoning): {written} {p:.{decimals}f}."
FAST_VALUE_REASON_NONE: str = "Fast readout (no reasoning): not on the page (an empty answer, {p:.{decimals}f})."
# A fast value answer that cannot be read (llm/answers.read_written_value → llm.client.ReadoutIncomplete,
# raised by analysis/llm_eval.py): a unit error in mode fast (FAST_UNIT_ERROR_FIX appended), an
# escalation in mode adaptive (its `why`, counted as `incomplete`). The answer's own text is never
# quoted here (its shape only): the readout's written text is detail.answer.written when it is read.
VALUE_READOUT_CEILING: str = (
    "readout incomplete: the written value reached its {n}-token ceiling (VALUE_FAST_MAX_TOKENS) "
    "and is never read"
)
# An empty answer (not found) whose content is empty but whose listed tokens, before the last
# (the end token), write text: the answer was filed outside the content (as reasoning) — never
# read as not found.
VALUE_READOUT_HIDDEN: str = (
    "readout incomplete: the written value was empty, but its listed tokens wrote text (an "
    "answer filed outside the content)"
)
VALUE_READOUT_NO_PROBABILITIES: str = (
    "readout incomplete: the response carried no token probabilities, so the written value's "
    "probability cannot be read"
)
VALUE_READOUT_UNPARSED: str = (
    "readout incomplete: the written value ({chars} characters) is not a {format} value — {why}"
)
# A number value (llm/answers.parse_value — reasoned and fast alike): an optional sign, then digits
# with optional, well-formed thousands separators (1,200 / 12,345,678) and an optional decimal
# point — no unit suffix, currency sign, credit marker ("12.30 CR") or range (the criterion's words
# name the unit; such a value uses format text). Its JSON number is a whole number (an int) or a
# decimal whose shortest JSON form has no exponent and equals what was written (a decimal under
# 0.0001, or one with more digits than a double keeps, uses format text): the service never writes
# a number with an exponent, and never rounds one.
VALUE_NUMBER_PATTERN: str = r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
VALUE_THOUSANDS_SEPARATOR: str = ","
# A date value: the ISO form the prompt asks for, and only a full, valid calendar date (a month
# and year alone, or another order, does not parse — such a facet uses format text).
VALUE_DATE_PATTERN: str = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
# Why a value did not parse as its format (llm/answers.parse_value; a reasoned answer's retry —
# llm.validate.value_validator, MAX_LLM_RETRIES, then the unit errors, never stored as text — and a
# fast answer's VALUE_READOUT_UNPARSED {why}). Each names the rule, never the text.
VALUE_UNPARSED: dict[str, str] = {
    "number": "a number is digits with an optional sign, thousands separators (1,200) and decimal "
              "point — no unit, currency sign, credit marker or range (use format text for those)",
    "number_plain": "the number has no exact plain JSON form (a decimal under 0.0001, or more digits "
                    "than a double keeps) — use format text",
    "date": "a date is a full, valid date written YYYY-MM-DD (a month and year alone, or another "
            "order, uses format text)",
    "type": "'value' is a string (a number may be a JSON number), or null when it is not on the page",
}
# A label aggregate's `reason` under mean (analysis/aggregate.py): {p} is the
# label's mixed probability ({decimals}: DETAIL_FLOAT_DECIMALS, as above);
# any / worst reuse the rating line.
LABEL_AGGREGATE_MEAN_REASON: str = (
    "mean of {n} {noun} answer(s){tail}: '{label}' {p:.{decimals}f}."
)
# GET /criterion-types `answer` block and GET /answer-types (llm/answers.py
# answer_types_payload): where options.answer applies, the catalogue, how it
# enters a criterion's identity (ANSWER_FIELD_DESCRIPTION, LLMOptions.answer's
# description, is below the accepted schemas).
ANSWER_APPLIES_TO: str = (
    "llm / text criteria; cv / detector are judged in a fixed rating (a 400); null = the "
    "criterion type's default (llm rating, text hits)"
)
ANSWER_CATALOG: str = "GET /answer-types"
ANSWER_IDENTITY_NOTE: str = (
    "options.answer is part of a criterion's identity in its resolved form, every default "
    "filled in (a rating's pass lines, hits' pass.min, yesno's pass.labels, a value's format; "
    "labels and meanings trimmed with inner spaces collapsed, a string label = {label, means: "
    "null}, pass.labels in label order); equal to the criterion type's null resolution = unset"
)
# A criterion's top-level `score` and `depends_on` (api/schemas.py CriterionInput's field
# descriptions — the generated POST /assess request schema). `score` means ONE thing: whether the
# criterion counts toward the overall weighted score and verdict (analysis/weighting.py, its one
# reader). Whether a criterion has its OWN verdict is its answer's (units.has_verdict).
SCORE_FIELD_DESCRIPTION: str = (
    "Whether the criterion counts toward the overall weighted score and verdict (default true). "
    "false leaves it out of the overall and changes nothing else: it is evaluated, judged and "
    "reported exactly as with true — its score, verdict, confidence, detail.unit, any "
    "detail.answer and regions. Required (false) by a label choice / levels without pass.labels, "
    "which has no verdict to count."
)
DEPENDS_ON_FIELD_DESCRIPTION: str = (
    "Name of another criterion that must PASS first — one with its own verdict (score: false is "
    "fine; a choice / levels without pass.labels has none). Until it does, this criterion is not "
    "evaluated at all; if it does not, this one is SKIPPED (no model call spent). Chains "
    "propagate."
)
# 400 (api/schemas.py check_criteria_rules): a depends_on target with no verdict of its own.
DEPENDS_ON_NO_VERDICT: str = (
    "criterion {name!r} depends_on {target!r}, which has no verdict (a choice / levels without "
    "pass.labels), so nothing could satisfy the dependency; give {target!r} pass.labels, or drop "
    "depends_on"
)
# What `score: false` does, on every answer type (GET /answer-types `allows.score_false` — each
# AnswerSpec's and each label KindSpec's — and `judging.score_false`): it ONLY leaves the overall
# weighted score and verdict (analysis/weighting.py); nothing of the criterion's own is withheld.
# A choice / levels has a verdict only with pass.labels (_LIST adds that).
ANSWER_ALLOWS_SCORE_FALSE: str = (
    "yes — leaves the overall verdict; its own answer, verdict and unit are reported"
)
ANSWER_ALLOWS_SCORE_FALSE_LIST: str = (
    ANSWER_ALLOWS_SCORE_FALSE + " (its verdict needs pass.labels; without them it has none and "
    "needs score: false)"
)
# GET /answer-types `allows.hint` of every answer type but the rating (and every label kind's):
# options.hint picks the rating's 1-10 rubric and nothing else reads it (ANSWER_HINT_REFUSED).
ANSWER_ALLOWS_NO_HINT: str = (
    "no — hint picks a rating's 1-10 rubric, which this answer has none of; any hint (auto "
    "included) is a 400"
)
ANSWER_SCORE_FALSE_JUDGING: str = (
    "score: false only leaves the criterion out of the overall weighted score and verdict; its "
    "score, verdict, confidence, detail.unit and answer are reported as with score: true"
)
# GET /answer-types `judging` and `readout`, by answer type (llm/answers.py
# answer_types_payload; each AnswerSpec serves its own).
ANSWER_JUDGING: dict[str, dict[str, str]] = {
    "rating": {
        "pass": f"answer.pass {{min, marginal_min}} — PASS from min ({SCORE_PASS_MIN} when unset), "
                f"MARGINAL from marginal_min ({SCORE_MARGINAL_MIN} when unset), FAIL under it; equal "
                "lines = no MARGINAL band; decimals allowed",
        "verdict": "the score's band under the criterion's pass block, compared exactly on the "
                   "unrounded score",
        "score": f"the {SCORE_LO}-{SCORE_HI} score, unrounded (a mean's is a decimal)",
        "confidence": "the stated or calibrated number (reasoned), or 100 × the verdict's band's "
                      "probability (a readout)",
        "score_false": ANSWER_SCORE_FALSE_JUDGING,
    },
    "hits": {
        "pass": "answer.pass {min} — PASS at min or more (1 when unset)",
        "verdict": f"llm: PASS ({SCORE_HI}) iff the count reaches pass.min, else FAIL ({SCORE_LO}); "
                   f"text: its rubric — {SCORE_HI} at pass.min, a fuzzy near miss 1-6 (4-6 MARGINAL), "
                   f"else {SCORE_LO}",
        "score": f"{SCORE_HI} / {SCORE_LO} (llm), the rubric's score (text)",
        "confidence": "llm: 100 × the probability on the verdict's side (a readout; may be under 50) "
                      "or the stated number; text: how far its text layer is trusted",
        "score_false": ANSWER_SCORE_FALSE_JUDGING,
    },
    "label": {
        "pass": "answer.pass {labels} — the labels that PASS (yesno: [\"yes\"] when unset; a "
                "choice / levels has a verdict only with it); P(pass) = the probability on them — a "
                "readout's, or 1 / 0 for a stated answer",
        "verdict": "PASS iff P(pass) > " + str(LABEL_PASS_ABOVE) + ", else FAIL — never MARGINAL "
                   "(P(pass) is rounded first, and the rounded number decides)",
        "score": str(SCORE_HI) + " / " + str(SCORE_LO) + " (PASS / FAIL), so weighting, "
                 "depends_on and any / worst work unchanged",
        "confidence": "a readout: 100 × the probability on the verdict's side, or — a choice / "
                      "levels without pass.labels, which has no verdict — on the label; reasoned: "
                      "the stated number",
        "score_false": ANSWER_SCORE_FALSE_JUDGING + "; a choice / levels without pass.labels has "
                       "no verdict (score and verdict null) and is accepted only with score: false",
    },
    "value": {
        "pass": "no pass block — a value's verdict is whether it was found",
        "verdict": f"PASS ({SCORE_HI}) when the value was found, FAIL ({SCORE_LO}) when it is not on "
                   "the page — never MARGINAL",
        "score": f"{SCORE_HI} / {SCORE_LO} (PASS / FAIL), so weighting, depends_on and any / worst "
                 "work unchanged",
        "confidence": "a readout: 100 × the probability of the whole written answer (its tokens' "
                      "product, the not-found answer included; uncalibrated); reasoned: the stated "
                      "number",
        "score_false": ANSWER_SCORE_FALSE_JUDGING,
    },
}
ANSWER_READOUT_SUMMARY: dict[str, dict[str, str]] = {
    "rating": {
        "digits": "one digit " + FAST_DIGITS[0] + "-" + FAST_DIGITS[-1] + " (score = digit + "
                  + str(FAST_SCORE_OFFSET) + "), read from one token's probabilities",
    },
    "hits": {
        "digit": "the model has no fast.prefill and the answer's up_to is " + str(HITS_DIGIT_TOP)
                 + " or less (every count below it read exactly): one digit 0-" + str(HITS_DIGIT_TOP)
                 + " (\""
                 + str(HITS_DIGIT_TOP) + "\" means " + str(HITS_DIGIT_TOP) + " or more), "
                 "exact under its instruction; the mass of a model that runs past the digit is "
                 "outside coverage (fast.min_coverage) and counts toward the probability cap",
        "number": f"a model with fast.prefill: the number written out (at most "
                  f"{HITS_READOUT_MAX_DIGITS} digits), every digit branch the model did not write "
                  "resolved by short prefilled continuation readouts (call kind resolve, at most "
                  "fast.prefill.max_calls, branches under fast.prefill.min_mass left unresolved); "
                  "what stays unresolved counts toward the probability cap, and the coverage is "
                  "checked again over every readout read",
    },
    "label": {
        "letters": "up to the model's label_cap labels: one letter each (fast.alphabet, A-Z "
                   "then a-z by default), read from one token's probabilities",
        "digits": (
            "when a label is itself a readout letter (energy ratings A-G): digits "
            + FAST_DIGITS[0] + "-" + FAST_DIGITS[-1] + ", so at most " + str(len(FAST_DIGITS))
            + " labels (a 400 above that)"
        ),
        "codes": (
            "above label_cap: number codes that never start with 0 — "
            + ", ".join(f"{lo}-{lo + cap - 1} up to {cap} labels" for cap, lo in ANSWER_CODE_TIERS)
            + " — written greedily over a few tokens; a readout torn between groups is the "
            "probability cap (an error in fast, an escalation in adaptive)"
        ),
        "label_cap": "min(len(fast.alphabet), fast.top_logprobs - 1) — GET /models "
                     "fast.label_cap",
    },
    "value": {
        "written": f"the value written out greedily (at most {VALUE_FAST_MAX_TOKENS} tokens, "
                   "VALUE_FAST_MAX_TOKENS), or nothing when it is not on the page (an empty "
                   "answer: the end token alone — not found); posted once, never retried; an "
                   "answer that reaches the ceiling, carries no token probabilities (an empty one "
                   "included) or does not parse as its format is never read (a unit error in "
                   "fast, an escalation in adaptive); its confidence is the probability of the "
                   "whole written answer, uncalibrated (no fast.calibration.value leaf yet)",
    },
}
# GET /criterion-types aggregate.rules.mean (api/criterion_options.py; the other rules are
# AGGREGATE_RULE_ANY / _WORST / _SUM below) and aggregate.label_answers.
AGGREGATE_RULE_MEAN: str = (
    "rating: the mean of the scores, unrounded, judged against the criterion's pass block; hits: "
    "the mean count (may be fractional), judged against answer.pass.min; label: the members' "
    "answer probabilities mixed (see label_answers); a 400 on a value (values do not average)"
)
LABEL_AGGREGATE_NOTE: str = (
    "a label answer (options.answer {type: label}): judged any / worst take the "
    "first member that passes / fails, whole — its own probability and confidence; mean mixes "
    "the members' answer probabilities (a stated answer votes one-hot), its verdict is "
    "P(pass) > " + str(LABEL_PASS_ABOVE) + " — never MARGINAL — and its label and confidence "
    "are the mixture's; "
    "without a verdict (a choice / levels without pass.labels) levels any / worst take the "
    "highest / lowest level, and a choice takes mean only — GET /answer-types"
)
# The rating AnswerSpec's `aggregate` (GET /answer-types): by its hint.
RATING_AGGREGATE_POINTER: str = "by options.hint, as today — GET /criterion-types aggregate.defaults"

# ── Answers and units (ZT-603 phase 3b): the accepted schemas, the 400s, the run-time wording ──
# The wordings the `answer` field
# validators raise (llm/answers.check_shape / check_answer) hold only the text after the
# "options.answer: " pydantic's location writes; the rest are whole at their raise sites.
#
# Each type's accepted schema, composed ONCE from the constants and appended to every refusal of
# that type ({accepts}); a label kind has its own line. GET /answer-types serves the same text.
def _rules_phrase(rules: tuple[str, ...]) -> str:
    """'any, worst / all, mean or sum' — a type's ANSWER_RULES as the wording states them."""
    items = ["any", "worst / all"] + [r for r in rules if r not in ("any", "worst", "all")]
    return ", ".join(items[:-1]) + " or " + items[-1]


ANSWER_ACCEPTS: dict[str, str] = {
    "rating": (
        f'a rating answer is {{"type": "rating", "pass": {{"min": {SCORE_LO}-{SCORE_HI}, '
        f'"marginal_min": {SCORE_LO}-{SCORE_HI}}}}} — pass optional (min {SCORE_PASS_MIN}, '
        f"marginal_min {SCORE_MARGINAL_MIN} when unset; marginal_min <= min, equal = no MARGINAL "
        f"band; decimals allowed); it aggregates by "
        f"{_rules_phrase(ANSWER_RULES['rating'])}"
    ),
    "hits": (
        f'a hits answer is {{"type": "hits", "pass": {{"min": 1-{HITS_CAP}}}, "up_to": '
        f"1-{HITS_CAP}}} — pass optional (min {HITS_DEFAULT_PASS_MIN} when unset); up_to optional, "
        f"llm only (counts below up_to are resolved exactly and up_to or more is one bucket — "
        f'"{HITS_DIGIT_TOP}+" at up_to {HITS_DIGIT_TOP}; at least pass.min, and never with a mean '
        f"level); it aggregates by {_rules_phrase(ANSWER_RULES['hits'])}"
    ),
    "label.yesno": (
        f'yesno: yes_means?, no_means?, pass labels ["{YESNO_DEFAULT_PASS[0]}"] (the default) or '
        f'["{YESNO_LABELS[1]}"], debias? (true: mode fast / adaptive only)'
    ),
    "label.choice": f"choice: labels ({ANSWER_MIN_LABELS}+), debias? (true: mode fast / adaptive only)",
    "label.levels": f"levels: levels ({ANSWER_MIN_LABELS}+, lowest first)",
}
ANSWER_ACCEPTS["value"] = (
    'a value answer is {"type": "value", "format": "' + '" | "'.join(VALUE_FORMATS) + '"} — format '
    f"optional ({VALUE_DEFAULT_FORMAT} when unset); no pass (its verdict is whether it was found: "
    f"PASS {SCORE_HI}, else FAIL {SCORE_LO}); llm only; it aggregates by "
    f"{_rules_phrase(ANSWER_RULES['value'])}"
)
ANSWER_ACCEPTS["label"] = (
    'a label answer is {"type": "label", "kind": "yesno" | "choice" | "levels", …, "pass": '
    '{"labels": [...]}} — ' + "; ".join(ANSWER_ACCEPTS[f"label.{k}"] for k in LABEL_KINDS)
    + "; choice / levels have a verdict only with pass (without it: score: false); it aggregates "
    "by " + _rules_phrase(ANSWER_RULES["label"]) + " (a choice without pass by mean only)"
)
# A label kind's own accepted schema (a refusal that knows the kind ends with it; GET /answer-types
# types.label.kinds.<kind>.accepts): the label sentence narrowed to the kind's line.
ANSWER_ACCEPTS_KIND: dict[str, str] = {
    k: (
        'a label ' + k + ' answer is {"type": "label", "kind": "' + k + '", …, "pass": {"labels": [...]}} — '
        + ANSWER_ACCEPTS[f"label.{k}"]
        + ("" if k == "yesno" else "; a verdict only with pass (without it: score: false)")
        + "; it aggregates by " + _rules_phrase(ANSWER_RULES["label"])
        + (" (without pass by mean only)" if k == "choice" else "")
    )
    for k in LABEL_KINDS
}
# cv / detector take no options.answer: their refusals state their fixed rating instead — an
# options.answer refusal (api/schemas.py CriterionInput._typed_options, which adds "options.answer: ")
# and an aggregate rule's (AGGREGATE_RULE_REFUSED's {accepts}). No location of its own.
ANSWER_FIXED_RATING: dict[str, str] = {
    t: (
        f"a {t} criterion is judged in a fixed rating — the {SCORE_LO}-{SCORE_HI} "
        f"score {what}, PASS {SCORE_PASS_MIN} and up, MARGINAL {SCORE_MARGINAL_MIN} to under "
        f"{SCORE_PASS_MIN}, FAIL under {SCORE_MARGINAL_MIN} — and takes no options.answer; aggregate "
        f"it by {_rules_phrase(ANSWER_RULES['rating'])}; use an llm criterion for hits or a label"
    )
    for t, what in (("cv", "its OpenCV detector's curve (or its fallback) gives"),
                    ("detector", "its best box earns"))
}
CRITERION_ACCEPTS: dict[str, str] = {
    "llm": "an llm criterion answers in rating (the default), hits, label or value",
    "text": ("a text criterion answers in hits (the default: its matches, judged against pass.min) "
             f"or rating (how close its best match comes, {SCORE_LO}-{SCORE_HI})"),
    "cv": ANSWER_FIXED_RATING["cv"],
    "detector": ANSWER_FIXED_RATING["detector"],
}
# What options.answer null means, per criterion type (ANSWER_SHAPE's {null_means}).
ANSWER_NULL_MEANS: dict[str, str] = {
    "llm": f"the {SCORE_LO}-{SCORE_HI} rating, default bands",
    "text": f"hits, pass.min {HITS_DEFAULT_PASS_MIN}",
}
# 400s (llm/answers.check_shape / check_answer, api/criterion_options.py, api/schemas.py). Every
# one ends with its type's {accepts}.
TEXT_ANSWER_TYPE_REFUSED: str = (
    "answer.type {type!r} is not a text answer ({why}): {criterion_accepts}; {accepts_hits}; "
    "{accepts_rating}"
)
# Why, by the llm-only answer type a text criterion was sent.
TEXT_ANSWER_TYPE_WHY: dict[str, str] = {
    "label": "a deterministic search has no label distribution",
    "value": "a deterministic search counts a pattern's matches; it reads no value off the page",
}
ANSWER_KIND_UNKNOWN: str = (
    "a label answer names its kind: answer.kind must be yesno, choice or levels; got {got}; {accepts}"
)
ANSWER_PASS_SHAPE: str = "answer.pass must be an object or null; got {got}; {accepts}"
ANSWER_PASS_KEY: str = "answer.pass.{key} is not a {type} pass key; {accepts}"
RATING_PASS_OUT_OF_RANGE: str = (
    "answer.pass.{key} {got} is out of range: a rating line is a number "
    f"{SCORE_LO}-{SCORE_HI}; " + "{accepts}"
)
RATING_PASS_ORDER: str = (
    "answer.pass.marginal_min {marginal_min}{marginal_default} is above min "
    "{min}{min_default}: MARGINAL starts at marginal_min and PASS at min, so marginal_min <= min "
    "(equal = no MARGINAL band); send both; {accepts}"
)
RATING_PASS_DEFAULT_MARK: str = " (the default)"
HITS_OUT_OF_RANGE: str = (
    "answer.{key} {got} is out of range: a hits count is a whole number 1-{max} "
    "({env}); {accepts}"
)
HITS_UP_TO_TEXT: str = (
    "answer.up_to is the range a model's count must resolve; a text search counts "
    "every match exactly — drop it; {accepts}"
)
# An llm hits answer's up_to (api/schemas.py CriterionInput._check_answer): its "up_to or more"
# bucket is read as at or above pass.min (the verdict), so it may not sit under pass.min, and a
# mean of bucketed counts cannot be read against pass.min (any / worst / all / sum stay decidable:
# a bucketed member is at or above up_to, so at or above pass.min).
HITS_UP_TO_BELOW_PASS: str = (
    "criterion {name!r}: up_to {up_to} is under pass.min {min}, so its 'up_to or more' bucket would "
    "straddle the pass line; raise up_to to pass.min or more, or drop it; {accepts}"
)
HITS_UP_TO_MEAN: str = (
    "criterion {name!r}: up_to reads every count at up_to or more as one bucket, and a mean of "
    "bucketed counts cannot be read against pass.min; drop up_to, or aggregate by any, worst / all "
    "or sum; {accepts}"
)
# The same rule on a guided hits answer's options.reference.combine (ZT-603 phase 7b): its guided
# calls combine by the hits formulas exactly as a level does, so their mean is refused beside an
# up_to too (a readout's "up_to or more" bucket is a lower bound, not a count to average).
HITS_UP_TO_REFERENCE_MEAN: str = (
    "criterion {name!r}: up_to reads every count at up_to or more as one bucket, and a mean of "
    "bucketed counts cannot be read against pass.min; drop up_to, or combine the guided calls by "
    "any or all; {accepts}"
)
HITS_NEEDS_PREFILL: str = (
    "criterion {name!r}: its fast readout needs {need}, more than one digit, so the model writes the "
    "number and the readout resolves the digits it did not write, which needs a model with "
    "fast.prefill (GET /models: {ids}); model {model!r} has none — send an up_to of "
    f"{HITS_DIGIT_TOP} or less (counts below it exact, {HITS_DIGIT_TOP} or more one bucket), mode "
    "'reasoned', or one of those models; {accepts}"
)
# What a fast count needs read exactly (llm/answers.hits_scheme → HitsSchemeError.reason).
HITS_NEED_WORDING: dict[str, str] = {
    "up_to": "every count under up_to {n}",
    "every": "every count exactly (no up_to)",
}
ADAPTIVE_RATING_PASS_THRESHOLD: str = (
    "criterion {name!r}: mode 'adaptive' escalates when the readout's confidence is under a "
    "threshold, and every fitted escalate_below.rating (GET /models) is fitted on the default bands "
    f"(PASS {SCORE_PASS_MIN}, MARGINAL {SCORE_MARGINAL_MIN}); this criterion's pass block is "
    "{block} — send options.escalate_below (" + f"{ESCALATE_BELOW_MIN}-{ESCALATE_BELOW_MAX}" + ") "
    "for it; {accepts}"
)
# Raised by the options model validator (_Options._rules_fit_the_type): pydantic's location
# writes the "options: " before it.
AGGREGATE_RULE_REFUSED: str = "aggregate {rule!r} is not a {type} rule ({why}): {accepts}"
ANSWER_RULE_WHY: dict[str, str] = {"rating": "scores do not add", "label": "labels do not add",
                                    "value": "values do not average or add"}
#
# Run-time wording: the text match record's reasons (analysis/text_eval.py — the found and near-miss
# sentences are today's, moved byte-identically; the shortfall's; the absent tail), the levels'
# reasons (analysis/aggregate.py — today's inline lines, moved byte-identically, the mean's number
# now units.score_text of the exact mean), the hits readouts (llm/answers.rate_hits).
TEXT_REASON_FOUND: str = "Found {count}x via {match} match{ratio}."
TEXT_REASON_RATIO: str = " (best ratio {best:.2f})"
TEXT_REASON_UNDER_MIN: str = "Found {count}x via {match} match{ratio}, under min {min}."
TEXT_REASON_NEAR_MISS: str = "Best fuzzy match scored {best:.2f}, below the {threshold:.2f} threshold."
TEXT_REASON_ABSENT: str = (
    "'{pattern}' not found in {searched} characters of document text ({match} match, min {min})."
)
# A text RATING answer's sentence when nothing matched (no hits line to name).
TEXT_REASON_ABSENT_NO_MIN: str = (
    "'{pattern}' not found in {searched} characters of document text ({match} match)."
)
TEXT_RATING_REASON: str = (
    "Found {count}x via fuzzy match (best ratio {best:.2f}, threshold {threshold:.2f}): closeness {score}."
)
HITS_COMBINED_REASON: str = "{rule} over {n} {noun}(s){tail}: {reason}"
AGGREGATE_PICK_REASON: str = "{rule} of {n} {noun}(s) → {label}{tail}: {reason}"
AGGREGATE_NONE_REASON: str = "No {noun} could be evaluated; {label}: {reason}"
AGGREGATE_MEAN_REASON: str = "mean of {n} {noun} score(s) = {mean}{tail}."
# A level's {tail} when some members errored (they are excluded from its rule).
AGGREGATE_ERRORED_TAIL: str = " ({n} {noun}(s) errored and are excluded)"
# A text unit with no text to search (analysis/text_eval.py _no_text).
TEXT_REASON_NO_TEXT: str = (
    "No text available for this document under ocr={ocr} (no native text layer, and OCR did not run "
    "or found nothing — ocr=never, or the OCR engine is disabled/unavailable)."
)
# The overall score's breakdown (analysis/weighting.py, weighted_score_breakdown.formula): each
# criterion's score normalised onto the default bands, weighted — the same numbers as
# sum(score * weight) at every default block.
WEIGHTED_SCORE_FORMULA: str = "sum(normalised * weight) / total_weight"
HITS_AGGREGATE_REASON: str = "{rule} over {n} {noun} count(s){tail}: {count}{mark} — PASS at {min} or more."
HITS_CENSORED_MARK: str = "+"
# A hits readout's `reason` (llm/answers.rate_hits; a reference-guided `mean` of readouts over
# their pool, the averaged distribution — guided_mean, rule C): the likeliest count buckets, then
# P(count >= pass.min).
FAST_HITS_REASON: str = "Fast readout (no reasoning): {top}; P(count >= {min}) {p:.{decimals}f}."
FAST_HITS_REASON_ITEM: str = "{count}{mark} {p:.{decimals}f}"
# A hits readout's probability cap (llm/client.py call_hits_readout): the unseen_bound at or over
# fast.max_unseen_mass, told part by part — each part with mass, named with what moves it
# (HITS_CAP_PARTS, joined by HITS_CAP_PART_SEP in this order; a part with none is left out).
HITS_CAP_SUMMARY: str = (
    "probability cap reached: the count was not settled — {parts} (fast.max_unseen_mass {cap})"
)
HITS_CAP_PART_SEP: str = "; "
HITS_CAP_PARTS: dict[str, str] = {
    # The number path: a sendable branch no continuation read (the budget, the floor, a failed call).
    "unfollowed": "{mass} stayed on digit branches the resolution did not read ({calls} of "
                  "fast.prefill.max_calls {max_calls} continuations used; branches under "
                  "fast.prefill.min_mass {min_mass} are not followed, and a failed continuation is "
                  "not retried)",
    # The number path: a branch written after whitespace, which chat templates trim, so no
    # continuation can send it (nothing to tune).
    "unsendable": "{mass} on digit branches written after whitespace, which no continuation can send "
                  "(chat templates trim it)",
    # The number path with no "C or more" bucket: a count past the digits a readout writes.
    "ceiling": "{mass} on counts of {ceiling} or more, past the {digits} digits a readout writes "
               "({env} sets them)",
    # The one-digit path: a longer number the one-digit readout cannot read.
    "run_past": "{mass} ran past the one digit (a longer number the one-digit readout cannot read)",
    "unlisted": "up to {mass} on digits not listed among the top {top_logprobs} alternatives "
                "(fast.top_logprobs)",
}
HITS_CAP_KNOBS: str = "mode 'adaptive' escalates such a count; mode 'reasoned' states it"
# A hits readout's incomplete readout (llm/client.py call_hits_readout): too little of the answer on
# a number — the first readout's position, and again once the continuations are read (theirs can
# fall outside too: the ',' of 1,200) — FAST_UNIT_ERROR_FIX appended in mode fast; adaptive escalates.
HITS_READOUT_INCOMPLETE: str = (
    "readout incomplete: coverage {coverage} < {min_coverage} (models.yaml fast.min_coverage; the "
    "model wrote {first!r}{why})"
)
HITS_READOUT_RUN_PAST: str = " — a one-digit answer that runs past its digit is outside coverage"
HITS_READOUT_RESOLVED_OUTSIDE: str = (
    " — after {calls} continuation(s), which read part of their branches' mass as no number (a ',' "
    "or '.' after a digit: 1,200, 1.5)"
)
FAST_REASON_TWO_BANDS: str = "Fast readout (no reasoning): PASS {PASS:.2f}, FAIL {FAIL:.2f}."
# What detail.unit / aggregate.units report (GET /answer-types and GET /criterion-types `unit`).
UNIT_NOTE: str = (
    "detail.unit is the unit the verdict was judged from: its point (rating: the unrounded score; "
    "hits: the count, censored when it is a lower bound such as 9+; label: the label), its own "
    "distribution (a bucket list — lo == hi a point, hi null 'lo or more', else an interval holding "
    "the mass somewhere inside — or, for a label, the probability of each label) and its bands (the "
    "probability of each verdict under the criterion's pass block; a bucket that straddles a line is "
    "'unsettled', never guessed). An aggregate level applies its rule — any / worst / all keep a "
    "member, mean averages the members' points, sum adds them, a label mean mixes the members' "
    "distributions — judges the result once, and reports the rule and its result (a label level "
    "also the distribution and P(pass) its rule read). aggregate.units hands every member's unit "
    "up unchanged, nested level by level, so a result keeps every unit. score: false changes none "
    "of it (it only leaves the overall verdict); a choice / levels without pass.labels has no "
    "verdict, so its bands are null. A value's unit is its format, the value read (null when not "
    "found) and whether it was found — no distribution and no bands; a level keeps a member whole "
    "(any: the first that found it; worst / all: the first that did not)."
)
# The unit guard (analysis/scheduler.py, on the evaluator's own return): an `ok` outcome without
# its unit fails that unit alone ("Evaluation failed: …"), never reaches a level.
UNIT_MISSING: str = (
    "the {evaluator} evaluator returned an ok outcome with no unit for criterion {name!r} — every "
    "evaluator sets the unit it judged from (outcome.unit); this is a bug in that evaluator"
)
# LLMOptions.answer's and TextOptions.answer's descriptions, composed from the accepted-schema
# sentences their 400s carry.
ANSWER_FIELD_DESCRIPTION: str = (
    f"The answer's type (null = {ANSWER_NULL_MEANS['llm']}; options.hint picks the rating's "
    "rubric): " + CRITERION_ACCEPTS["llm"] + "; " + ANSWER_ACCEPTS["rating"] + "; "
    + ANSWER_ACCEPTS["hits"] + "; " + ANSWER_ACCEPTS["label"] + "; " + ANSWER_ACCEPTS["value"]
    + ". detail.answer carries a hits, label or value answer, detail.unit every unit — GET "
    "/answer-types"
)
TEXT_ANSWER_FIELD_DESCRIPTION: str = (
    f"The answer's type (null = {ANSWER_NULL_MEANS['text']}): " + CRITERION_ACCEPTS["text"] + "; "
    + ANSWER_ACCEPTS["hits"] + "; " + ANSWER_ACCEPTS["rating"] + "; a label is a 400 (a "
    "deterministic search has no label distribution) — GET /answer-types"
)
# _Options.aggregate's description (api/criterion_options.py; was an inline literal) and the
# GET /criterion-types aggregate.rules entries (any, worst — all its alias —, sum; mean is
# AGGREGATE_RULE_MEAN above), worded per answer type: what each rule does with its members (each
# type's formula, nothing new — API.md § Aggregation).
AGGREGATE_FIELD_DESCRIPTION: str = (
    "How the per-item results (one per page of every document) collapse: a rule for both levels, "
    "or {\"pages\": rule, \"documents\": rule}. Each level applies the rule to its members and "
    "judges the result once; every member's unit is kept (detail.aggregate.units). Rules: 'any' "
    "(the highest member — PASS if any passes), "
    "'worst' / 'all' (the lowest — every member must pass), 'mean' (rating: the mean score, "
    "unrounded; hits: the mean count; label: the members' answers mixed), 'sum' (hits only: the "
    f"counts added). rating takes {_rules_phrase(ANSWER_RULES['rating'])}, hits "
    f"{_rules_phrase(ANSWER_RULES['hits'])}, label {_rules_phrase(ANSWER_RULES['label'])}, value "
    f"{_rules_phrase(ANSWER_RULES['value'])} (any: the first member that found it; worst / all: "
    "the first that did not). Omitted levels default from the criterion's answer type — see GET "
    "/criterion-types."
)
AGGREGATE_RULE_ANY: str = (
    "the highest member, kept whole — PASS if any member passes. rating: the max score; hits: the "
    "max count (a lower bound such as 9+ over an exact 9; text: then the higher best ratio); label, "
    "with a verdict: the first member that passes; levels without pass.labels: the highest level; "
    "value: the first member that found it (page, then document, order), else the first"
)
AGGREGATE_RULE_WORST: str = (
    "the lowest member, kept whole — every member must pass ('all' is its alias). rating: the min "
    "score; hits: the min count (an exact count under a lower bound; text: then the lower best "
    "ratio); label with a verdict: the first member that fails; levels without pass.labels: the "
    "lowest level; value: the first member that did not find it, else the first"
)
AGGREGATE_RULE_SUM: str = (
    "hits only (text and llm): the members' counts added, judged against answer.pass.min — a 400 "
    "on rating, label and value (" + "; ".join(
        f"{t}: {why}" for t, why in ANSWER_RULE_WHY.items()) + ")"
)

# ---------------------------------------------------------------------------
# State: the classifier-db Postgres, and the files beside it on /data
# ---------------------------------------------------------------------------
# Every row the classifier keeps — the job queue (`jobs`), saved references
# (`reference_examples`) and one row per vision-model request (`llm_calls`) —
# lives in ONE Postgres database, the compose-managed `classifier-db`
# container — a networked database, so Trino can federate all of it as the
# `postgres_classifier` catalog and Superset can chart it. `db.py` owns the
# one connection pool all three stores share.
#
# CLASSIFIER_DB_HOST is REQUIRED — there is no default and no other store:
# `db.database.init()` (main's lifespan) refuses to start with a
# message naming the variables when it is empty. The compose file sets it to
# `classifier-db`; the unit tests point it at a throwaway database on
# TEST_POSTGRES_DSN. User / password / name default to `classifier`, the
# same dev-default convention as ROOFIX_DB_*.
#
# The DSN is built with urllib.parse.quote on the user and the password, so
# a password containing `@`, `:` or `/` cannot break it.
#
# DATA_DIR is the volume root for everything that stays on FILES: the
# payloads of queued jobs, the per-job artifact directories, and the
# reference files.
#
# JOB_TTL_HOURS is the retention window the artifact sweeper enforces (see
# § Region layers below): past it, a terminal job's artifact directory AND
# its row are both deleted. A job still pending or processing is never
# swept, however old.
DATA_DIR: str = os.environ.get("CLASSIFIER_DATA_DIR", "/data")
DB_HOST: str = os.environ.get("CLASSIFIER_DB_HOST", "").strip()
DB_PORT: int = int(os.environ.get("CLASSIFIER_DB_PORT", "5432") or "5432")
DB_USER: str = os.environ.get("CLASSIFIER_DB_USER", "classifier")
DB_PASSWORD: str = os.environ.get("CLASSIFIER_DB_PASSWORD", "classifier")
DB_NAME: str = os.environ.get("CLASSIFIER_DB_NAME", "classifier")


def build_dsn(host: str, port: int, user: str, password: str, name: str) -> str:
    """``postgresql://user:password@host:port/name`` with the user, password
    and database name percent-quoted (``safe=""``), so no character in a
    credential can be read as DSN punctuation."""
    auth = quote(user, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    return f"postgresql://{auth}@{host}:{int(port)}/{quote(name, safe='')}"


DB_DSN: Optional[str] = (
    build_dsn(DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME) if DB_HOST else None
)
JOB_TTL_HOURS: int = int(os.environ.get("JOB_TTL_HOURS", "24"))

# ---------------------------------------------------------------------------
# Job queue + workers
# ---------------------------------------------------------------------------
# The jobs table in classifier-db is the queue (see common.jobs.postgres.claim_next,
# FOR UPDATE SKIP LOCKED).
# CLASSIFIER_MAX_CONCURRENT worker tasks each claim one pending job at a
# time, so at most that many jobs run simultaneously; CLASSIFIER_QUEUE_LIMIT
# (QUEUE_LIMIT, below) bounds how many may be waiting or running at all.
#
# Inside a job, the unit of work is (criterion, item): one criterion on one
# page of one document (a `text` criterion with options.scope "document" is
# one unit per DOCUMENT instead). Three more limits bound what those units
# may do at once; the last two are process-wide (every worker runs in this
# one process, so an asyncio.Semaphore is the whole mechanism):
#
#   MAX_UNITS_PER_JOB     units ONE job evaluates at once. A job with ten
#                         criteria on twenty pages still holds only this many
#                         in flight. A unit waiting on its depends_on holds no
#                         slot. Defaults to the default model's 6
#                         max_concurrent, so a lone job can fill every slot
#                         that model has. Lower it to keep
#                         one big job from crowding out the others.
#   model calls           requests in flight to ONE model, across ALL jobs and
#                         every call type — scoring, box ask, refine, verify,
#                         select, describe. Per model: models.yaml
#                         `max_concurrent`, one ConcurrencyLimit each,
#                         acquired in llm/client.py around the HTTP request
#                         itself, so no call path can go around it.
#   OCR_WORKERS          OCR passes at once. Each is one ONNX inference in a
#                         worker thread; the engine is shared.
#
# PAYLOAD_DIR holds one JSON file per queued job (document bytes + the
# validated request) so a job survives a container restart. Files are
# deleted the moment the job reaches a terminal phase. Defaults to a
# directory under DATA_DIR, on the classifier_data volume.
#
# WORKER_POLL_INTERVAL_S is the fallback wake-up for idle workers. New jobs
# posted to this process wake a worker instantly; the poll only matters for
# rows written by another process (or left behind by a crash).
#
# QUEUE_LIMIT (CLASSIFIER_QUEUE_LIMIT) is the end of the line: how many jobs
# may be OPEN at once — every unfinished row, staging + pending + processing,
# so waiting AND running. A submit (POST /assess, POST /references) that
# would make more is refused with a 429 and a Retry-After before anything is
# queued (jobs/queue.py: check_room, then admit — common.jobs'
# register(max_open=), atomic across connections). Counting running jobs is
# what makes the three cases work:
#   = MAX_CONCURRENT   every accepted job starts at once; nothing waits.
#   < MAX_CONCURRENT   at most QUEUE_LIMIT jobs ever run; the other workers
#                      stay idle (startup logs a WARNING saying so).
#   > MAX_CONCURRENT   QUEUE_LIMIT − MAX_CONCURRENT jobs may wait — the old
#                      behaviour with an end to the line.
# 0 (the default) = no limit: every submit is admitted, as before. A cancelled
# or deleted job frees its slot at once (cancelled is terminal); rows a
# restart requeues still count, so a container that comes back above the
# limit answers 429 until they drain. Lower it only once every caller treats
# a 429 as "wait Retry-After, resubmit".
#
# The Retry-After a refusal carries is an ESTIMATE, not a constant: jobs run
# from ~2 s (route-policy's) to minutes (multi-page documents), and through
# LiteLLM's /v1/classifier every retry is a metered request. It is the median
# of the last QUEUE_RETRY_AFTER_HISTORY finished jobs' run time (claim to
# result; completed and failed — a cancel's says nothing about how long a job
# takes) × how many slots must free up (open − limit + 1: 1, unless a restart
# or a lowered limit left more open) / the jobs that can run at once
# (min(limit, MAX_CONCURRENT)), rounded up, clamped to
# [QUEUE_RETRY_AFTER_MIN_S, QUEUE_RETRY_AFTER_MAX_S] — and
# QUEUE_RETRY_AFTER_DEFAULT_S (the edge's own 503 value) until a job has
# finished since startup. Constants, not env vars: nothing about a deployment
# changes them.
MAX_CONCURRENT: int = max(1, int(os.environ.get("CLASSIFIER_MAX_CONCURRENT", "4")))
QUEUE_LIMIT: int = max(0, int(os.environ.get("CLASSIFIER_QUEUE_LIMIT", "0") or "0"))
QUEUE_RETRY_AFTER_DEFAULT_S: int = 10
QUEUE_RETRY_AFTER_MIN_S: int = 2
QUEUE_RETRY_AFTER_MAX_S: int = 60
QUEUE_RETRY_AFTER_HISTORY: int = 50
MAX_UNITS_PER_JOB: int = max(
    1, int(os.environ.get("CLASSIFIER_MAX_UNITS_PER_JOB", "6"))
)
OCR_WORKERS: int = max(1, int(os.environ.get("CLASSIFIER_OCR_WORKERS", "4")))
PAYLOAD_DIR: str = os.environ.get(
    "PAYLOAD_DIR", os.path.join(DATA_DIR, "payloads")
)
WORKER_POLL_INTERVAL_S: float = float(os.environ.get("WORKER_POLL_INTERVAL_S", "1.0"))

# Job progress (common.jobs.progress, wired in jobs/queue.py). A running job's
# gauge is written to the database — the snapshot into the job row's
# metadata.progress, one job_progress row per checkpoint — at most once per
# this many seconds, in one transaction, and only when something moved. The
# terminal state is always written when the job ends, whatever the interval.
# Lower makes GET /jobs/{id}/progress fresher at the cost of more writes per
# job; the floor keeps a mis-set value from turning every checkpoint of every
# running job into its own round trip.
PROGRESS_FLUSH_INTERVAL_S: float = max(
    0.2, float(os.environ.get("CLASSIFIER_PROGRESS_FLUSH_INTERVAL_S", "1"))
)

# The most GET /jobs/{id}?wait= may hold a request (common.jobs.router's
# long-poll; a larger wait is clamped to it). A waiting caller asks once or
# twice per job instead of every second or two — through LiteLLM's
# /v1/classifier pass-through each poll is one metered request, and the polls
# were 94% of them (Oct 2026). 60 s because the tightest timeout in front of
# the service is Cloudflare's ~100 s origin response limit (a 524) on
# api.zeoenergy.com; the edge's `listen classifier` and LiteLLM's pass-through
# both allow 600 s. A constant, not an env var: raising it past Cloudflare's
# limit breaks every caller off the LAN.
JOB_WAIT_MAX_S: float = 60.0

# How often a worker re-reads its running job's row to see whether it was
# cancelled (POST /jobs/{id}/cancel) or deleted (DELETE /jobs/{id}) —
# common.jobs.worker.WorkerPool's cancel_check_interval, wired in
# jobs/queue.py. A cancelled job's runner is cancelled within about this long,
# which frees its worker, its model and OCR slots, and drops its HTTP request
# to the model server. The cost is one primary-key read per second per RUNNING
# job — at most CLASSIFIER_MAX_CONCURRENT at once — inside DB_POOL_HEADROOM
# below. A constant, not an env var: nothing about a deployment changes it.
CANCEL_CHECK_INTERVAL_S: float = 1.0

# A job's failure when its row's metadata.type is not a type this container runs
# (jobs/queue.py handle_job, before any runner): {job_type} the row's type,
# {types} the types it runs (jobs.queue.JOB_TYPES, sorted).
JOB_TYPE_UNKNOWN: str = (
    "job type {job_type!r} is not one this classifier runs ({types}); resubmit the request"
)
# A job's failure when its payload's schema is not jobs.payloads.PAYLOAD_SCHEMA
# (jobs/runners.py StalePayloadError): {got} the payload's schema, {expected}
# PAYLOAD_SCHEMA. STALE_REFERENCE_PAYLOAD is a reference creation job's, whose
# payload must also say type "reference" ({type} what it says).
STALE_PAYLOAD: str = (
    "this job's payload has schema {got!r}, and this classifier runs schema {expected}; "
    "resubmit the request"
)
STALE_REFERENCE_PAYLOAD: str = (
    "this reference job's payload has schema {got!r} and type {type!r}, and this classifier "
    "runs schema {expected}, type 'reference'; POST /references again"
)

# The one asyncpg pool's ceiling is computed in db.py (``pool_max()``):
# MAX_CONCURRENT + the model registry's Σ max_concurrent + DB_POOL_HEADROOM —
# every worker, every model slot (each call writes one llm_calls row), plus
# headroom. It needs the registry, which config.py does not load.
#
# The headroom is the connections that are neither a worker nor a model slot:
# the HTTP routes (GET /jobs polls, /references, /usage), each running job's
# progress flush and cancel check (CANCEL_CHECK_INTERVAL_S — a short read,
# once a second), and the artifact sweeper. A round number, not a measured
# one: a pool that is too small never errors (a caller waits for a
# connection), and the whole ceiling sits far under Postgres's default
# max_connections of 100 — classifier-db's only client is this service.
DB_POOL_HEADROOM: int = 8

# Seconds the pool's close() (db.Database.close, main's lifespan on shutdown)
# waits for borrowed connections to come back before it terminates the pool.
# Shutdown cancels the workers first, so this only bites on a request that is
# still mid-query when the container stops.
DB_POOL_CLOSE_TIMEOUT_S: float = 10.0

# ---------------------------------------------------------------------------
# Region layers and the artifact directory (regions/, api/artifacts.py)
# ---------------------------------------------------------------------------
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
ARTIFACT_SWEEP_INTERVAL_S: float = max(
    30.0, float(os.environ.get("CLASSIFIER_ARTIFACT_SWEEP_INTERVAL_S", "600"))
)
ARTIFACT_MAX_BYTES: int = max(
    0, int(os.environ.get("CLASSIFIER_ARTIFACT_MAX_BYTES", "50000000"))
)
INLINE_REGIONS_MAX: int = max(
    0, int(os.environ.get("CLASSIFIER_INLINE_REGIONS_MAX", "50"))
)

# Rendered layer formats the artifact endpoint can produce (lazily, on first
# fetch).
REGION_LAYER_FORMATS: frozenset[str] = frozenset({"svg", "png", "preview"})

# JPEG quality for `p{n}.preview.jpg` and for the `p{n}.base.jpg` copies kept
# alongside it. The base is what a filtered preview is re-rendered from — the
# burned-in preview cannot be un-burned.
PREVIEW_JPEG_QUALITY: int = 85

# Layer file naming (regions/artifacts.py, api/artifacts.py). Every layer is
# `p{n}.<suffix>`, n being the job's global ITEM index (every page of every
# document, in order — the manifest's `items` map says which document and
# page n is), or `p{n}.<slug>.<suffix>` for one criterion. LAYER_FILE_SUFFIXES maps a format to
# the suffix it is written under, and it is the one table both the lazy
# renderer and the per-criterion `artifacts` URLs are built from.
LAYER_FILE_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("svg", "svg"), ("png", "layer.png"), ("preview", "preview.jpg")
)

# ── CV detectors (cv/) ─────────────────────────────────────────────────────
# Three kinds of number live in a detector. The MEASUREMENT parameters — which
# hues count as green, how big a blue blob must be, the Haar cascade's search
# settings, the text block size — are here, because they are what an operator
# retunes for a new site or camera. The VERDICT CUT POINTS — the ratio above
# which a detector PASSes and from which it is MARGINAL — are here too, because
# every result REPORTS them (detail.thresholds): the scoring branch and the
# report read the same constant, so a result can never state a threshold the
# detector does not use. The CURVE SHAPE between the cut points (the slopes,
# and the confidence formulas) stays inside each detector next to the
# docstring that explains it; it is never reported, and it is the detector's
# definition, not its configuration.
#
# Coverage cut points: PASS when the ratio is above *_PASS_ABOVE, MARGINAL
# from *_MARGINAL_FROM up to it, FAIL below. The ratio is the detector's
# headline metric (green_ratio, sky_ratio of the top band, water_ratio,
# dense_block_ratio).
CV_VEGETATION_PASS_ABOVE: float = 0.15
CV_VEGETATION_MARGINAL_FROM: float = 0.05
CV_SKY_PASS_ABOVE: float = 0.60
CV_SKY_MARGINAL_FROM: float = 0.30
CV_WATER_PASS_ABOVE: float = 0.15
CV_WATER_MARGINAL_FROM: float = 0.05
CV_TEXT_PASS_ABOVE: float = 0.10
CV_TEXT_MARGINAL_FROM: float = 0.03
# detect_faces PASSes (strict pass) or is MARGINAL (loose pass) at this many
# faces or more.
CV_FACE_PASS_MIN_COUNT: int = 1
# A cv criterion no OpenCV detector matches, answered by its `fallback` (analysis/cv_eval.py): the
# note its `reason` opens with, before the answering path's own reason ({name} the criterion,
# {fallback} detector | llm). A SERVICE sentence: a reference keeps only the model's words after
# it as an llm fallback's expected.reason (references/finalize.py observed_expected), so a caption
# never quotes it.
CV_FALLBACK_NOTE: str = "No OpenCV detector matches '{name}'; answered by the {fallback} fallback."
#
# Decimal places every float in a structured result is rounded to — the cv
# measurements (cv/result.py) and aggregated values (analysis/result_specs.py,
# analysis/aggregate.py). Enough to compare two pages; not so many that a
# job result is noise.
DETAIL_FLOAT_DECIMALS: int = 4
#
#
# detect_vegetation — HSV range for "green" (H 35-85 covers grass through
# conifer) and the open/close kernel that removes speckle from the mask.
CV_VEGETATION_HSV_LOWER: tuple[int, int, int] = (35, 40, 40)
CV_VEGETATION_HSV_UPPER: tuple[int, int, int] = (85, 255, 255)
CV_VEGETATION_MORPH_KERNEL: int = 5

# detect_sky — only the top CV_SKY_TOP_FRACTION of the page is examined; clear
# sky is the blue range, overcast sky is low-saturation bright grey.
CV_SKY_TOP_FRACTION: float = 0.35
CV_SKY_BLUE_HSV_LOWER: tuple[int, int, int] = (100, 30, 100)
CV_SKY_BLUE_HSV_UPPER: tuple[int, int, int] = (130, 200, 255)
CV_SKY_GREY_HSV_LOWER: tuple[int, int, int] = (0, 0, 150)
CV_SKY_GREY_HSV_UPPER: tuple[int, int, int] = (179, 60, 255)

# detect_faces — Haar cascade search settings. The strict pass
# (MIN_NEIGHBORS_HIGH) decides PASS; the loose pass (MIN_NEIGHBORS_LOW) only
# runs when the strict one found nothing and can at best reach MARGINAL.
CV_FACE_SCALE_FACTOR: float = 1.05
CV_FACE_MIN_NEIGHBORS_HIGH: int = 5
CV_FACE_MIN_NEIGHBORS_LOW: int = 3
CV_FACE_MIN_SIZE: tuple[int, int] = (30, 30)

# detect_water — the blue/teal range, the contour area (in working-image
# pixels) below which a blue blob is ignored, and the Laplacian variance a
# blob must stay UNDER to count as flat water rather than a blue car.
CV_WATER_HSV_LOWER: tuple[int, int, int] = (90, 40, 40)
CV_WATER_HSV_UPPER: tuple[int, int, int] = (130, 255, 255)
CV_WATER_MIN_CONTOUR_AREA_PX: int = 500
CV_WATER_MAX_TEXTURE_VARIANCE: float = 200.0

# detect_text — Sobel magnitude threshold for an "edge" pixel, the square
# block size the page is gridded into, and the fraction of edge pixels a block
# needs to count as text. CV_TEXT_MERGE_KERNEL closes one-cell gaps (the space
# between two words) before adjacent hot blocks are merged into one box, and
# a merged block smaller than CV_TEXT_MIN_BLOCKS cells is dropped as a stray
# high-contrast edge.
CV_TEXT_EDGE_THRESHOLD: int = 50
CV_TEXT_BLOCK_SIZE: int = 32
CV_TEXT_BLOCK_DENSITY: float = 0.35
CV_TEXT_MERGE_KERNEL: tuple[int, int] = (2, 3)
CV_TEXT_MIN_BLOCKS: int = 2

# Region extraction shared by the mask-based detectors. Detectors already
# compute masks and contours to produce their scores; these control how much
# of that becomes a region rather than being discarded.
#
# CV_REGION_MIN_AREA_FRAC drops specks: a contour under this fraction of the
# image is noise in the mask, not a finding worth drawing.
# CV_REGION_MAX_PER_DETECTOR bounds a pathological mask (a photo of a hedge
# can produce thousands of contours) so one criterion cannot fill the layer.
# CV_REGION_POLY_EPSILON_FRAC is the approxPolyDP tolerance as a fraction of
# the contour's perimeter — higher means fewer, straighter vertices.
CV_REGION_MIN_AREA_FRAC: float = 0.002
CV_REGION_MAX_PER_DETECTOR: int = 40
CV_REGION_POLY_EPSILON_FRAC: float = 0.01

# How close a `cv` criterion name must be to a registered detector alias for
# `get_detector` to treat it as that detector (difflib ratio, 0-1). 0.8 lets
# typos and small variants through — "has textt" → "has text", "exposed" →
# "is exposed", "has a pool" → "has pool" — while unrelated names fall
# through to the detector service / LLM as they should. The old 0.6 mapped
# "has solar panels" → "has plants", "has meter" → "has water", "has bicycle"
# → "has faces", "has car" → "has water": wrong detector, wrong answer,
# silently. Do not lower it without checking those pairs.
CV_NAME_FUZZY_CUTOFF: float = 0.8

# ── Open-vocabulary detector service (detector/client.py) ──────────────────
# The `ai/detector` container (OWLv2 by default) turns a free-text label into
# boxes, which is what lets an arbitrary "has bicycle" criterion localise
# without a vision LLM. Used by `detector` criteria, and by `cv` criteria with
# no OpenCV detector when their `fallback` resolves to "detector".
#
# DETECTOR_URL empty = the feature is off. A `detector` criterion (or a `cv`
# criterion whose `fallback` is explicitly "detector") is then refused at
# submit with a 400, and a `cv` criterion's default fallback resolves to "llm"
# instead. A detector that IS configured but fails at run time fails only the
# criterion that asked it (status "error"), never the job.
#
# DETECTOR_MIN_SCORE is the default confidence floor (a `detector`
# criterion's `options.threshold` overrides it) — sent as the detector's
# `threshold` AND used to decide whether the criterion passes on the
# detector's evidence alone. It is deliberately the same number: two floors
# would mean boxes that count as regions but not as evidence.
#
# DETECTOR_TIMEOUT_S bounds one /detect call. A page image on the shared GPU
# answers in a few hundred ms; the CPU fallback takes a few seconds, and 30 s
# is generous for either without letting a wedged service hold a worker.
#
# DETECTOR_MAX_LABELS_PER_CALL bounds how many labels go in one request. The
# detector embeds every label as its own query, so its cost is linear and its
# own DETECTOR_MAX_LABELS caps the list; a page needing more labels than this
# is split across several calls rather than rejected.
DETECTOR_URL: str = os.environ.get("DETECTOR_URL", "").strip().rstrip("/")
DETECTOR_MIN_SCORE: float = float(os.environ.get("DETECTOR_MIN_SCORE", "0.25"))
DETECTOR_TIMEOUT_S: float = float(os.environ.get("DETECTOR_TIMEOUT_S", "30"))
DETECTOR_MAX_LABELS_PER_CALL: int = max(
    1, int(os.environ.get("DETECTOR_MAX_LABELS_PER_CALL", "16"))
)

# Detector score at or above which a detector-scored `cv` criterion earns a
# full SCORE_HI (10) rather than SCORE_PASS_MIN (7) (analysis/detector_eval.py).
# Between DETECTOR_MIN_SCORE and this the finding is real but not confident,
# which is what a 7 means everywhere else in this service (PASS, but do not
# build on it).
DETECTOR_STRONG_SCORE: float = 0.5

# ── LLM bounding-box enforcement loop (llm/boxes.py) ───────────────────────
# A vision model asked "where is X" answers with a box that is often wrong and
# occasionally a non-answer (the whole frame). The loop therefore never trusts
# one: it ASKS for a box on a 0-1000 grid, VALIDATES the numbers, VERIFIES by
# cropping that box out of the ORIGINAL page and asking whether the feature is
# visible in the crop alone, and RETRIES with the failure as feedback. Every
# attempt is returned, accepted or not — a rejected box is evidence about the
# model, and the `?attempt=n` artifact filter renders it on its own.
#
# The loop runs only for `llm` criteria with `options.boxes` (true, or an
# object of the loop's settings) and hint presence/auto, and only when the
# model already scored the criterion at or above ITS PASS line (its rating
# pass block's min, llm/boxes.wants_boxes) — there is nothing to
# locate about a feature the model just said is absent. It never changes a
# score or a verdict: it runs AFTER the scoring call and only adds keys.
#
# LLM_BBOX_MAX_ATTEMPTS bounds the cost, and is also the server cap on a
# criterion's `options.boxes.max_attempts` (which may lower it, never raise
# it). Each attempt is one ask plus (when the box validates) one refine and
# one verify call — a marks refine that falls back to the grid is one more —
# so at most 4 small calls per attempt (3 attempts: at most 12 per criterion,
# on top of that criterion's one scoring call); under options.boxes.mode
# "fast" with verify_partial, one more yes / no readout per read verify: at
# most 5 per attempt.
#
# LLM_BBOX_VERIFY_PASS is the 1-10 score the crop has to earn. Its default is
# SCORE_PASS_MIN (7), the same line PASS means everywhere else in this
# service; the value is clamped to SCORE_LO..SCORE_HI.
# Under options.boxes.mode "fast" the verify is a one-digit readout, rated by
# llm.confidence.rate_readout under the two-band block {min:
# LLM_BBOX_VERIFY_PASS, marginal_min: LLM_BBOX_VERIFY_PASS}
# (llm/boxes._verify_fast_pass): accepted when the scores at or over this
# line hold more probability than those under it (a tie rejects);
# verify_score is the likeliest score on the winning side, so the acceptance
# line `verify_score >= LLM_BBOX_VERIFY_PASS` is the reasoned one. Never the
# criterion's pass block (the verify judges a location, not the criterion).
# The entry's models.yaml fast.calibration.verify (FAST_VERIFY_CALIBRATION), when
# fitted, scales the digits first (unset: the raw readout). The block is built at call time from the one
# LLM_BBOX_VERIFY_PASS binding llm/boxes.py reads — never a second constant,
# so the rule and the acceptance can never split.
#
# LLM_BBOX_MIN_AREA / _MAX_AREA are the box's area as a fraction of the page.
# Under the floor it is a speck the crop cannot confirm; over the ceiling it
# is the whole frame, which is a refusal dressed up as an answer.
#
# The completion budget for ONE ask / refine / verify call is per model
# (models.yaml `max_tokens.box`): a reasoning model spends it before the ~60
# tokens of JSON it has to produce, so it is deliberately larger than that.
#
# LLM_BBOX_CROP_PAD widens the crop by this fraction of the box on each side
# before the verify call, clamped to the page. A box that clips the feature is
# common and a padded crop still answers the question that was asked; a padded
# crop is NOT what gets stored as the region. 0.25 rather than 0.10 because
# the refine pass draws TIGHT boxes: on a bill header it boxed "before $193.33"
# — three units off the line, two-thirds of its width — and a 10% crop showed
# the verifier a line with no "Amount due" on it, which it rightly failed.
LLM_BBOX_MAX_ATTEMPTS: int = max(
    1, int(os.environ.get("CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS", "3"))
)
LLM_BBOX_VERIFY_PASS: int = max(
    SCORE_LO,
    min(SCORE_HI, int(os.environ.get("CLASSIFIER_LLM_BBOX_VERIFY_PASS", str(SCORE_PASS_MIN)))),
)
LLM_BBOX_MIN_AREA: float = float(
    os.environ.get("CLASSIFIER_LLM_BBOX_MIN_AREA", "0.002")
)
LLM_BBOX_MAX_AREA: float = float(
    os.environ.get("CLASSIFIER_LLM_BBOX_MAX_AREA", "0.95")
)
LLM_BBOX_CROP_PAD: float = max(
    0.0, float(os.environ.get("CLASSIFIER_LLM_BBOX_CROP_PAD", "0.25"))
)

# LLM_BBOX_GRIDLINES draws a labelled 0-1000 coordinate grid — lines every
# LLM_BBOX_GRID_STEP units, numbered along every edge — on the copy of the
# page the ASK call sees, so the model reads a position off a ruler instead
# of estimating a fraction of the frame. Measured on photographed utility
# bills (unit-tests/classifier/documents/utility_bill*.jpeg): the bare image
# put a text line's box 25-100 grid units off on one axis; with the grid the
# mean error halved. The scoring call and the verify crop never see the grid
# and it is never stored.
#
# LLM_BBOX_REFINE re-asks after a coarse box validates, on a crop of the
# ORIGINAL page around that box — LLM_BBOX_REFINE_ZOOM × the box on each
# axis, never less than LLM_BBOX_REFINE_MIN_SPAN of the page — with its own
# grid, and maps the answer back into the page frame. Same measurement: hits
# on text lines went from 0/8 to 7/8 and the mean y error from 48 units to
# 2.4. Costs one extra call per attempt whose coarse box validated; the
# coarse box is kept when the second answer is unusable, and both are
# recorded on the attempt (`coarse_bbox_grid`, `refined`).
LLM_BBOX_GRIDLINES: bool = env.env_flag("CLASSIFIER_LLM_BBOX_GRIDLINES", "true")
LLM_BBOX_GRID_STEP: int = max(
    10, int(os.environ.get("CLASSIFIER_LLM_BBOX_GRID_STEP", "100"))
)
LLM_BBOX_REFINE: bool = env.env_flag("CLASSIFIER_LLM_BBOX_REFINE", "true")
LLM_BBOX_REFINE_ZOOM: float = max(
    1.0, float(os.environ.get("CLASSIFIER_LLM_BBOX_REFINE_ZOOM", "2.5"))
)
LLM_BBOX_REFINE_MIN_SPAN: float = min(
    1.0, max(0.05, float(os.environ.get("CLASSIFIER_LLM_BBOX_REFINE_MIN_SPAN", "0.2")))
)

# ── The loop's per-criterion settings: these env vars are SERVICE DEFAULTS ──
# LLM_BBOX_REFINE_MODE, LLM_BBOX_VERIFY_PARTIAL, LLM_BBOX_VERIFY_MIN_SPAN and
# REFERENCE_BOX_ASK / _REFINE / _VERIFY / _TEXT below are each the default for
# one criterion option — `options.boxes.refine`, `options.boxes.verify_partial`,
# `options.boxes.verify_min_span`, `options.reference.boxes.{ask,refine,verify}`,
# `options.reference.boxes.text` — used when an llm criterion with
# `options.boxes` leaves it unset (api.criterion_options resolves them;
# `options_used` shows the value that ran). A criterion that sets one wins;
# all off by default. `options.boxes.mode` (BOX_MODES below) has no env
# default: unset is "reasoned" on every container.
# LLM_BBOX_MARKS_MAX is service-wide (no option). bin/grounding_experiment.py
# defaults its flags to them too.
#
# LLM_BBOX_REFINE_MODE is HOW the refine pass asks. `grid` (the default) is
# the pass above: the zoomed crop with its own grid, a box on it. `marks`
# draws a numbered tag on every text line in the refine window instead and
# asks which mark(s) are the feature; the refined box is the union of the
# chosen lines' boxes, so it fits the text exactly. The lines are the first
# of three tiers with one in the window (`marks_lines` on the attempt): a
# digital PDF / SVG page's own lines (exact, no OCR), the OCR text layer the
# criterion's options.ocr already produced, then an OCR pass of the window
# alone (never under ocr: "never"). Measured misses are mostly PLACEMENT —
# the right line, 15 px off, or "$193.33" boxed without its "Amount due"
# label — and a measured line cannot be misplaced. Several marks may be
# chosen (a label line and its value line). The grid pass runs instead, and
# the attempt records why (`marks_fallback`, naming each tier tried), when
# no tier has a line in the window (a logo), the chosen tier holds more
# than LLM_BBOX_MARKS_MAX there, or the answer is unusable or says none of
# the lines is the feature. Anything but "marks" reads as "grid".
# CLASSIFIER_LLM_BBOX_REFINE=false turns both off.
#
# LLM_BBOX_MARKS_MIN_INSIDE (not an env knob): the share of a line's area
# that must lie inside the window for it to be marked — a long line the
# window clips in half is still the line the feature may be on.
LLM_BBOX_REFINE_MODE: str = (
    os.environ.get("CLASSIFIER_LLM_BBOX_REFINE_MODE", "grid").strip().lower() or "grid"
)
LLM_BBOX_MARKS_MAX: int = max(1, int(os.environ.get("CLASSIFIER_LLM_BBOX_MARKS_MAX", "40")))
LLM_BBOX_MARKS_MIN_INSIDE: float = 0.5

# options.boxes.mode (api/criterion_options.py BoxMode, whose Literal a test
# pins to BOX_MODES): how the loop's calls answer. reasoned = every call
# reasons (unset = this, on every container — no env default); fast =
# reasoning off on the criterion's own fast-capable model (llm/boxes.py; a
# models.yaml `fast` block and vision — llm.models.Registry.box_fast_ids).
BOX_MODES: tuple[str, ...] = ("reasoned", "fast")
DEFAULT_BOX_MODE: str = "reasoned"
# The fast marks answer's token ceiling (fast_body max_tokens): a ceiling, not
# a budget — the model stops after the digits. Sized for the costliest
# tokenizer: one token per digit (Qwen; a tokenizer that merges digits spends
# fewer) and ", " as two, so 24 holds six two-digit marks and the end on any
# model; a truncated answer is never parsed (a grid fallback). Floor 2 (a
# digit and the end).
LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV: str = "CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS"
LLM_BBOX_FAST_MARKS_MAX_TOKENS: int = max(
    2, int(os.environ.get(LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV, "24"))
)

# LLM_BBOX_VERIFY_PARTIAL adds a `partial` field to the verify answer: the
# crop shows the right thing but cuts part of it off (its label, a digit).
# It never moves the score — the 1-10 scale and LLM_BBOX_VERIFY_PASS mean
# what they always did — but when such an attempt is REJECTED, the retry is
# told it was on the right thing and to box the same place larger
# (VERIFY_PARTIAL_REJECT) instead of "look elsewhere". No extra call in
# reasoned mode (one more field in the verify's answer); under
# options.boxes.mode "fast", one yes / no readout per read verify (the
# visibility readout answers one question). Recorded as `verify_partial` on
# the attempt.
#
# LLM_BBOX_VERIFY_MIN_SPAN grows the verify crop (after LLM_BBOX_CROP_PAD),
# centred and kept inside the page, to at least this fraction of the page on
# EACH axis — so the crop of a one-line field keeps its label beside it. The
# box, and everything recorded, are unchanged; only what the verify sees
# grows. 0 is the crop as it always was.
LLM_BBOX_VERIFY_PARTIAL: bool = env.env_flag("CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL", "false")
LLM_BBOX_VERIFY_MIN_SPAN: float = min(
    1.0, max(0.0, float(os.environ.get("CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN", "0")))
)

# REFERENCE_BOX_ASK / _REFINE / _VERIFY show a criterion's reference examples
# to the loop's ask, refine and verify calls (ZT-527) — until now they guided
# only the scoring call. Only examples WITH a region, at most one PASS-side
# and (at three images per prompt) one FAIL whose reference criterion's hint
# is presence; the ask sees composites, refine and verify see region crops
# (analysis.references.box_selection). The loop's documented weakness is IDENTIFICATION — asked
# for a logo, it precisely boxes the heading naming the same company — and an
# outlined example of the right thing is what fixes that; the verify crop has
# the same blind spot. Calls per attempt are unchanged; each carries 1 +
# examples images, and the ask loses the cross-criterion prefix cache. All
# three off is exactly the loop without references. Measured on real utility
# bills (ZT-527): the three together took the amount due on the hardest pages
# from 14% to 74% hit with no page that already passed made worse, and with a
# FAIL reference of a look-alike chart the usage history's wrong boxes fell
# from 98% to 7% on bills without the real chart; VERIFY alone made 5 passing
# pages worse, so the three go on together. They stay OFF as service
# defaults: a document opts in per criterion (options.reference.boxes.{ask,
# refine,verify}). Never applied under options.boxes.mode "fast" (a sent step
# is a 400; a default resolves false). Numbers: API.md § The LLM enforcement
# loop.
REFERENCE_BOX_ASK: bool = env.env_flag("CLASSIFIER_REFERENCE_BOX_ASK", "false")
REFERENCE_BOX_REFINE: bool = env.env_flag("CLASSIFIER_REFERENCE_BOX_REFINE", "false")
REFERENCE_BOX_VERIFY: bool = env.env_flag("CLASSIFIER_REFERENCE_BOX_VERIFY", "false")

# REFERENCE_BOX_TEXT describes each box-loop example in words as well: its
# caption adds what the text inside its region says (BOX_CAPTION_TEXT, e.g.
# `The outlined area reads: "Meter #: 4471 0923".`), cut to
# REFERENCE_BOX_TEXT_MAX_CHARS. A reference keeps no text layer, so the
# region is OCR'd from the reference's page.jpg once per job
# (analysis.references.region_text), under the CLASSIFIER_OCR_WORKERS limit,
# with context around it — padded by REFERENCE_BOX_TEXT_PAD and grown to at
# least REFERENCE_BOX_TEXT_MIN_SPAN of the page on each axis — and only the
# lines centred inside the region itself kept. The context is for the OCR
# detector: on the fixture bills it found nothing at all in a 427×65 crop of
# a perfectly legible "Account #078-360-268-2-8" line, and read it once the
# crop was 5% of the page tall. A region with no legible text (a logo) gets
# no sentence; a failure never fails the unit. Only matters with a
# REFERENCE_BOX_* knob on.
REFERENCE_BOX_TEXT: bool = env.env_flag("CLASSIFIER_REFERENCE_BOX_TEXT", "false")
REFERENCE_BOX_TEXT_MAX_CHARS: int = 80
REFERENCE_BOX_TEXT_PAD: float = 0.1
REFERENCE_BOX_TEXT_MIN_SPAN: float = 0.05
# Why the box loop is shown no example for a unit (analysis/references.py box_selection —
# localization.references[].note), checked in this order: no example has a region at all; only
# examples on the side the loop is never shown have one (a label yesno's "no", a value not found —
# box_polarity); no room beside the candidate ({max_images}); a FAIL outline alone at two images; a
# FAIL outline whose reference criterion's hint is not presence.
REFERENCE_BOX_NO_REGION_NOTE: str = (
    "no example has a region to show the box loop (a whole-page example teaches no location)"
)
REFERENCE_BOX_WRONG_SIDE_NOTE: str = (
    "only a label yesno's 'no' examples or a value's not-found ones have regions, and the box "
    "loop is shown the 'yes' / found side only"
)
REFERENCE_BOX_NO_ROOM_NOTE: str = (
    "the model takes {max_images} image(s) per prompt — no room for an example beside the "
    "candidate"
)
REFERENCE_BOX_FAIL_AT_TWO_NOTE: str = (
    "only a FAIL example has a region, and at {max_images} images per prompt the box loop is "
    "shown a PASS-side example only"
)
REFERENCE_BOX_FAIL_NOT_PRESENCE_NOTE: str = (
    "only FAIL examples have regions, and the box loop is shown a FAIL only when its reference "
    "criterion's hint is presence"
)
# The other localization.references[].note wording: every step off for the unit — while a
# CLASSIFIER_REFERENCE_BOX_* default is on, the criterion's own options.reference.boxes turned
# them off; else the knobs are (analysis/llm_eval.py _box_reference_entry) — and an example that
# could not be loaded (analysis/references.py JobReferences.box_examples: dropped from every step,
# {dropped} each one's "{reference_id}: why", joined by "; "; LOAD_FAILED when none was left).
REFERENCE_BOX_STEPS_OFF_NOTE: str = "options.reference.boxes turns every step off for this criterion"
REFERENCE_BOX_KNOBS_OFF_NOTE: str = "the CLASSIFIER_REFERENCE_BOX_* knobs are off"
REFERENCE_BOX_LOAD_FAILED_NOTE: str = "no example could be loaded for the box loop — {dropped}"
REFERENCE_BOX_DROPPED_NOTE: str = "dropped from the box loop, could not be loaded — {dropped}"
REFERENCE_BOX_PAGE_MISSING: str = "its page image ({file}) is missing or unreadable"

# GET /document-kinds regions.llm_boxes.presence_gate (api/introspection.py): which score the box
# loop locates from — the criterion's own PASS line (llm/boxes.wants_boxes).
LLM_BBOX_PRESENCE_GATE: str = (
    f"the criterion's answer.pass.min (default {SCORE_PASS_MIN}): the loop locates when the scoring "
    "call's score reaches the criterion's PASS line"
)

# The normalised square the model is asked to answer on. 0-1000 rather than
# 0-1 because models emit integers far more reliably than decimals; shared
# with common.vision.geometry.DEFAULT_GRID, which does the conversion.
LLM_BBOX_GRID: float = 1000.0

# ── The box loop's options as a caller reads them (api/criterion_options.py,
#    api/schemas.py, analysis/llm_eval.py, llm/boxes.py) ─────────────────────
# The request fields' descriptions (served in GET /criterion-types
# options_schema), the GET /criterion-types `box_loop` strings, the
# box loop's 400s and its reference note, and
# the fast marks answer's fallback sentences.
#
# The fields' descriptions: LLMOptions.boxes, BoxOptions.max_attempts /
# .refine / .verify_partial / .verify_min_span (BoxOptions.mode:
# BOX_MODE_FIELD_DESCRIPTION below), ReferenceOptions.boxes, ReferenceBoxes.ask /
# .refine / .verify / .text.
LLM_BOXES_FIELD_DESCRIPTION: str = (
    "Run the bounding-box enforcement loop after scoring: ask for a box "
    "on a labelled 0-1000 grid, refine on a zoomed crop, verify the "
    "crop alone, retry with the rejection as feedback. true runs it with every "
    "default; an object sets the loop's own settings (mode, max_attempts, refine, "
    "verify_partial, verify_min_span — GET /criterion-types box_loop); false or "
    "absent: no loop. Only for hint presence / auto (hint quality with boxes is a "
    "400) or a label yesno answered yes, only when the score reaches the "
    "criterion's PASS line (answer.pass.min, 7 by default), only on a page image. "
    "Never changes the score. Costs at most 4 small model calls per attempt (a "
    "marks refine falling back to the grid), 5 with mode 'fast' and verify_partial."
)
BOX_MAX_ATTEMPTS_FIELD_DESCRIPTION: str = (
    "Attempts the enforcement loop gets. Defaults to, and may not "
    "exceed, the server's CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS."
)
BOX_REFINE_FIELD_DESCRIPTION: str = (
    "How the loop's refine pass asks. 'grid': the zoomed crop with its own "
    "grid, a box on it. 'marks': every text line in the window (a digital "
    "PDF's own, else the OCR layer's, else an OCR pass of the window) outlined "
    "and numbered, 'which mark(s)?', the box the union of those lines — "
    "exact on a text field (an amount due), wrong for a chart or a logo "
    "(it picks text lines); falls back to the grid (one more call) when the "
    "window holds no lines or more than CLASSIFIER_LLM_BBOX_MARKS_MAX. "
    "Unset: CLASSIFIER_LLM_BBOX_REFINE_MODE (grid)."
)
VERIFY_PARTIAL_FIELD_DESCRIPTION: str = (
    "The verify also answers whether the crop cuts the feature off; a "
    "rejected cut-off crop's retry is told 'same place, larger' instead of "
    "'look elsewhere'. Never moves the score; no extra call in reasoned mode; "
    "one yes / no readout per read verify under mode fast. Unset: "
    "CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL (false)."
)
BOX_VERIFY_MIN_SPAN_FIELD_DESCRIPTION: str = (
    "Grow the verify crop, centred and inside the page, to at least this "
    "share of the page on each axis (0-1; ~0.08 keeps a one-line field's "
    "label in view). The box itself is unchanged. Unset: "
    "CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN (0, the padded box)."
)
REFERENCE_BOX_ASK_DESCRIPTION: str = (
    "Show the examples to the ASK call — composites (the reference page with "
    "the feature outlined). The fix for IDENTIFICATION: the model boxing a "
    "look-alike. Unset: CLASSIFIER_REFERENCE_BOX_ASK."
)
REFERENCE_BOX_REFINE_DESCRIPTION: str = (
    "Show the examples' region crops to the REFINE call (grid or marks). "
    "Unset: CLASSIFIER_REFERENCE_BOX_REFINE."
)
REFERENCE_BOX_VERIFY_DESCRIPTION: str = (
    "Show the examples' region crops to the VERIFY call. Unset: "
    "CLASSIFIER_REFERENCE_BOX_VERIFY."
)
REFERENCE_BOXES_FIELD_DESCRIPTION: str = (
    "How the request's references guide the box loop: "
    "{\"ask\", \"refine\", \"verify\"} — which box-loop calls are shown the "
    "examples, each a boolean, each unset = its CLASSIFIER_REFERENCE_BOX_* "
    "service default (off) — plus \"text\". Same "
    "calls, more images: each guided call carries 1 + examples images. Examples "
    "with regions only: a rating's PASS / MARGINAL ones (a FAIL only when its "
    "reference criterion's hint is presence), a label yesno's 'yes' ones, a "
    "value's found ones. The same in both box modes (options.boxes.mode). Needs "
    "options.boxes (true or an object); refused on cv."
)
REFERENCE_BOX_TEXT_DESCRIPTION: str = (
    "Each box-loop example's caption also quotes the text inside its region "
    "(OCR'd from the reference page once per job, cut to 80 characters). "
    "Only matters when an ask / refine / verify step is on. Unset: "
    "CLASSIFIER_REFERENCE_BOX_TEXT (off). Needs options.boxes (true or an "
    "object); refused on cv."
)
# GET /criterion-types `box_loop` (api/criterion_options.py criterion_types):
# where the loop's settings apply, one line per setting (keyed by its path
# under options), how a value resolves, and that the loop never moves a
# score.
BOX_LOOP_APPLIES_TO: str = (
    "llm criteria with options.boxes (true, or an object of these settings); refused "
    "with hint quality, and on cv, whose llm fallback never locates"
)
BOX_LOOP_OPTION_SUMMARIES: dict[str, str] = {
    "boxes.mode": "reasoned | fast — fast: reasoning off; the marks written greedily, the "
                  "verify read from token probabilities (box_loop.mode)",
    "boxes.max_attempts": "1 to CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS — the attempts the loop "
                          "gets",
    "boxes.refine": "grid | marks — how the refine pass asks",
    "boxes.verify_partial": "bool — the verify also says whether the crop cuts the "
                            "feature off",
    "boxes.verify_min_span": "0-1 — grow the verify crop to this share of the page",
    "reference.boxes.ask": "bool — the ask call is shown the criterion's reference examples",
    "reference.boxes.refine": "bool — the refine call is shown the criterion's reference "
                              "examples",
    "reference.boxes.verify": "bool — the verify call is shown the criterion's reference "
                              "examples",
    "reference.boxes.text": "bool — each example's caption quotes its region's text",
}
BOX_LOOP_PRECEDENCE: str = (
    "the criterion's value, else this container's service default "
    "(the env var); options_used shows the value that ran"
)
BOX_LOOP_SCORE: str = "never changes a score or a verdict — the loop runs after scoring"
# ReferenceOptions' docstring paragraph about `boxes` (part of its JSON
# schema's description, GET /criterion-types reference.options_schema).
REFERENCE_OPTIONS_DOC: str = (
    "`boxes` holds the box loop's reference guidance (`text` included); it needs "
    "`options.boxes` and is refused on cv"
)
# BoxOptions' and ReferenceBoxes' descriptions (set as their __doc__ — pydantic serves a
# model's __doc__ as its JSON schema's description: GET /criterion-types
# box_loop.options_schema and the $defs of types.llm.options_schema /
# reference.options_schema).
BOX_OPTIONS_DOC: str = (
    "``options.boxes`` — the bounding-box loop and its own settings. ``{}`` (or ``true``) is "
    "the loop with every default; each setting unset is its service default."
)
REFERENCE_BOXES_DOC: str = (
    "``options.reference.boxes`` — how the request's references guide the box loop: which of "
    "its calls are shown the criterion's reference examples (``ask`` / ``refine`` / "
    "``verify``) and whether their captions quote the region's text (``text``). Each unset "
    "is the service default (its CLASSIFIER_REFERENCE_BOX_* knob, off unless the deployment "
    "turned it on); ``{}`` therefore means \"the defaults\". Needs ``options.boxes``."
)
# options.boxes.mode (BoxOptions.mode's description; GET /criterion-types
# box_loop.mode — its fast summary and identity note).
BOX_MODE_FIELD_DESCRIPTION: str = (
    "How the loop's calls answer. 'reasoned' (unset is the same; no env default): every call "
    "reasons. 'fast': reasoning off on the criterion's own model — the ask and the grid refine "
    "write the reasoned loop's JSON box, the marks refine writes the mark number(s), the verify "
    "is a one-digit readout of the crop (accepted when the scores at "
    "CLASSIFIER_LLM_BBOX_VERIFY_PASS or above hold more probability than those below), and "
    "verify_partial adds a yes / no readout — at most 5 calls per attempt with verify_partial; "
    "needs a vision model with a models.yaml `fast` block (GET /criterion-types "
    "box_loop.mode.fast_models — a 400 otherwise); shown reference examples exactly where a "
    "reasoned loop is (options.reference.boxes: the ask and the grid refine the composites, the "
    "marks refine and the verify readouts the region crops). Never follows options.mode."
)
BOX_MODE_FAST_SUMMARY: str = (
    "reasoning off on the criterion's own model: the ask and the grid refine write the reasoned "
    "loop's JSON box; the marks refine writes the mark number(s) (greedy, at most "
    "fast_marks_max_tokens tokens); the verify is a one-digit readout of the crop, accepted when "
    "the scores at CLASSIFIER_LLM_BBOX_VERIFY_PASS or above hold more probability than those "
    "below (after the model's fast.calibration.verify temperature when one is fitted — GET "
    "/models fast.calibrated.verify); verify_partial adds a yes / no readout; at most 5 calls "
    "per attempt; shown reference examples where a reasoned loop is (options.reference.boxes); "
    "needs a model in fast_models"
)
BOX_MODE_IDENTITY_NOTE: str = (
    "part of a criterion's identity, like every box-loop setting (resolved: unset = "
    "'reasoned') — a reference holding a criterion under one box mode does not answer it under "
    "the other"
)
# 400 (api/schemas.py CriterionInput, on its value — every cv dump carries
# boxes: null): options.reference.boxes on a cv criterion. ReferenceOptions is
# shared with llm, and a cv criterion's llm fallback never runs the box loop.
BOX_OPTION_ON_CV: str = (
    "options.reference.boxes belongs to the bounding-box loop (on an llm criterion with "
    "options.boxes), and a cv criterion's llm fallback runs without boxes; use an llm "
    "criterion with options.boxes"
)
# 400 (api/criterion_options.py LLMOptions): options.boxes with hint quality.
BOXES_NEED_LOCATABLE_HINT: str = (
    "options.boxes locates the feature, and hint 'quality' asks how good the page is, which "
    "has no location — use hint 'presence' or 'auto', or drop options.boxes"
)
# 400 (LLMOptions): options.reference.boxes with the loop off — the one check
# across the two objects (these settings need the loop and references).
REFERENCE_BOXES_NEED_BOXES: str = (
    "options.reference.boxes guides the bounding-box loop, which runs only with options.boxes "
    "(true, or an object of loop settings); set options.boxes or drop options.reference.boxes"
)
# 400 (api/schemas.py check_model_rules): boxes.mode 'fast' on an effective
# model with no `fast:` block. {name}, {model}, {source}
# (READOUT_MODEL_SOURCE) and {capable} (Registry.box_fast_ids(), else
# READOUT_NONE_CAPABLE) filled in.
BOX_MODE_NO_FAST_BLOCK: str = (
    "criterion {name!r} has options.boxes.mode 'fast', and its model {model!r} ({source}) has "
    "no `fast` block in models.yaml — the fast box loop turns its reasoning off; fast-capable "
    "vision models: {capable} (GET /criterion-types box_loop.mode.fast_models) — set "
    "options.model to one, or use boxes.mode 'reasoned'"
)
# A fast marks answer's grid fallback (llm/boxes.py read_fast_marks;
# attempt.marks_fallback). Each describes the answer's SHAPE, never its text:
# the model's words are in marks_tokens, and the bin tools copy
# marks_fallback off the box as the service's own sentences.
FAST_MARKS_CEILING: str = (
    "the fast marks answer hit the " + LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV
    + " ceiling ({n} tokens) before it ended — never read"
)
FAST_MARKS_EMPTY: str = "the fast marks answer was empty"
FAST_MARKS_NONE: str = "the model answered 0 — none of the marked lines is the feature"
FAST_MARKS_NOT_NUMBERS: str = (
    "the fast marks answer was not mark numbers ({chars} characters, {pieces} piece(s) that are "
    "not a number)"
)
# A fast verify / partial readout the client returned with NO probability on its labels
# (coverage 0 — only reachable with models.yaml fast.min_coverage 0, which refuses nothing):
# nothing to rate, so the readout is unreadable (llm/boxes.py; attempt.verify_error /
# verify_partial_error, the service's own words like a refusal's). {min_coverage} filled in.
BOX_READOUT_NO_MASS: str = (
    "readout incomplete: no probability on the labels (coverage 0; models.yaml "
    "fast.min_coverage {min_coverage} let it through)"
)

# ── References (references/, api/references.py, analysis/references.py) ────
# A REFERENCE is a stored, reviewed example: one page, the criteria asked of
# it, the answer each one should get (score / verdict / reason) and where on
# the page the feature is. It is shown to the vision model beside a
# candidate as a worked example (a FAIL reference as a counter-example), so
# the model knows what a criterion means HERE. References are for the llm
# only; see API.md § References.
#
# REFERENCE_DIR is one directory per reference (page.jpg, working.jpg, the
# per-criterion composites c.<slug>.jpg, regions.json, record.json). It is
# deliberately NOT under ARTIFACT_DIR: the artifact sweeper deletes every
# directory whose job row is gone, and a reference must outlive the job that
# created it. Nothing sweeps this root — a reference is kept until DELETE.
#
# REFERENCE_MAX_COUNT caps how many references may exist at once (pending,
# ready and failed alike); POST /references past it is a 409. With no TTL the
# count cap is the only thing bounding the disk this root can take.
#
# How many images one request may carry is per model (models.yaml
# `max_images_per_prompt`, which must match the server's
# --limit-mm-per-prompt). 3 lets one call carry a PASS example, a FAIL
# example and the candidate; 2 sends each example in its own call; 1 (or a
# text-only model) means an /assess whose criteria would use references on it
# is refused at submit.
#
# REFERENCE_MAX_PER_REQUEST bounds the explicit ids one /assess may list;
# REFERENCE_MAX_PER_CRITERION bounds how many examples (and so how many
# scoring calls) one criterion may use.
#
# REFERENCE_AUTO_POOL_MAX bounds the candidates `references: "auto"` ranks
# (newest first; `pool_truncated` says when it cut). The selection call puts
# a text catalogue of the pool beside the candidate page and asks which
# apply; REFERENCE_AUTO_MIN_CONFIDENCE (0-100) is the line a match must clear
# to be used; the call's completion budget is the job model's
# `max_tokens.select`.
#
# REFERENCE_DESCRIBE: when a reference is created without a `description`,
# one single-image call describes the page (for the `auto` catalogue), cut
# to REFERENCE_DESCRIPTION_MAX_CHARS — which is also the longest description
# a caller may send.
REFERENCE_DIR: str = os.environ.get(
    "CLASSIFIER_REFERENCE_DIR", os.path.join(DATA_DIR, "references")
)
REFERENCE_MAX_COUNT: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_MAX_COUNT", "500"))
)
REFERENCE_MAX_PER_REQUEST: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_MAX_PER_REQUEST", "10"))
)
REFERENCE_MAX_PER_CRITERION: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_MAX_PER_CRITERION", "3"))
)
REFERENCE_AUTO_POOL_MAX: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_AUTO_POOL_MAX", "20"))
)
REFERENCE_AUTO_MIN_CONFIDENCE: int = max(
    0, min(100, int(os.environ.get("CLASSIFIER_REFERENCE_AUTO_MIN_CONFIDENCE", "60")))
)
REFERENCE_DESCRIBE: bool = env.env_flag("CLASSIFIER_REFERENCE_DESCRIBE", "true")
REFERENCE_DESCRIPTION_MAX_CHARS: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_DESCRIPTION_MAX_CHARS", "500"))
)

# Code constants for references (not env knobs). The describe call's
# completion budget is per model (models.yaml `max_tokens.describe`). Title /
# tag bounds keep a catalogue line short. REFERENCE_REASON_MAX_CHARS is the
# longest `reason` a caller may store with an expected answer (PATCH
# /references/{id} `answers` — api/reference_schemas.py AnswerPatch): it is
# pasted into the example's caption, so it is kept to a few sentences.
# REFERENCE_JPEG_QUALITY is for page.jpg / working.jpg / the composites: a
# composite is what the model will SEE as the example, so it is kept higher
# than a preview. REFERENCE_JPEG_ENCODE_FAILED is the ValueError
# common.vision.codec.encode_jpeg raises when page.jpg / working.jpg cannot be
# encoded (references/render.py render_files passes both).
REFERENCE_TITLE_MAX_CHARS: int = 120
REFERENCE_MAX_TAGS: int = 20
REFERENCE_TAG_MAX_CHARS: int = 40
REFERENCE_REASON_MAX_CHARS: int = 1000
REFERENCE_JPEG_QUALITY: int = 90
REFERENCE_JPEG_ENCODE_FAILED: str = "could not encode the reference image as JPEG"

# ── How a reference guides a criterion (ZT-603 phase 7b: references/model.py fit,
#    references/resolve.py, analysis/references.py, analysis/llm_eval.py) ───────
# Every criterion the model answers can be guided — every answer type, every mode (reasoned;
# fast; adaptive's readout AND its escalation). An example FITS a criterion when its expected
# answer is the same answer type and kind — a choice / levels the same label SET (compared by
# llm.answers.label_key; order, meanings and pass.labels may differ), a value the same format;
# a rating never fits a typed criterion, nor the reverse. An example that does not fit is
# skipped and named in detail.reference.note (REFERENCE_UNFIT_NOTE, each REFERENCE_UNFIT_ITEM),
# or is a 400 when options.reference.criterion names it (REFERENCE_CRITERION_UNFIT).
# REFERENCE_ANSWER_WHAT says what an answer is ({kind}: a label's; {format}: a value's).
# GET /criterion-types reference.fits — the rule, as a caller reads it.
# GET /criterion-types reference.requires_model — what a guided criterion's model needs.
REFERENCE_REQUIRES_MODEL: str = (
    "a vision model with max_images_per_prompt >= 2 (3 pairs two examples in one call: a PASS "
    "and a FAIL, two different labels, a found and a not-found value) — GET /models; an "
    "adaptive criterion's escalation model too"
)
REFERENCE_FITS: str = (
    "a usable reference criterion is an example for a criterion that answers the same type: a "
    "rating for a rating, a hits count for hits, a label of the same kind (a choice / levels: "
    "the same labels, compared case- and space-insensitively — order, meanings and pass.labels "
    "may differ), a value of the same format; one that does not fit is skipped with a note "
    "(detail.reference.note), a 400 when options.reference.criterion names it"
)
REFERENCE_ANSWER_WHAT: dict[str, str] = {
    "rating": "a rating",
    "hits": "a hits count",
    "label": "a label {kind}",
    "value": "a {format} value",
}
REFERENCE_UNFIT_TYPE: str = "it records {theirs}, and this criterion answers {ours}"
# A choice / levels whose label sets differ: up to REFERENCE_UNFIT_LABELS_SHOWN labels of each
# side's own (REFERENCE_UNFIT_NONE when a side has none of its own).
REFERENCE_UNFIT_LABELS: str = (
    "its labels are not this criterion's (only in the example: {theirs}; only here: {ours})"
)
REFERENCE_UNFIT_LABELS_SHOWN: int = 5
REFERENCE_UNFIT_NONE: str = "none"
# A stored answer that no longer resolves (a registry or label rule changed since it was stored).
REFERENCE_UNFIT_UNREADABLE: str = "its stored answer no longer validates ({error})"
REFERENCE_UNFIT_ITEM: str = "{reference_id} '{criterion}' ({why})"
REFERENCE_UNFIT_NOTE: str = "skipped {n} example(s) that do not fit this criterion: {items}"
REFERENCE_CRITERION_UNFIT: str = (
    "criterion {name!r}: options.reference.criterion {value!r} names reference {reference_id}'s "
    "criterion {criterion!r}, which does not fit: {why} — an example guides only a criterion "
    "answering the same type (a choice / levels: the same labels; a value: the same format)"
)
# Inheriting (`criteria` omitted, references/resolve.py _inherit) a stored criterion today's
# request rules refuse — its options.model since removed from models.yaml or made unavailable, a
# rule tightened since it was stored: the same 400 on /assess and on its dry run.
REFERENCE_INHERITED_INVALID: str = (
    "reference {reference_id}'s criterion {criterion!r} is not a valid criterion any more: "
    "{error}; send `criteria` explicitly to choose"
)
# The same 400 when every inherited criterion is valid alone but the REBUILT request is not
# (references/resolve.py _inherit's last step; {error} is the request model's own message, e.g.
# REFERENCE_NEEDS_PAIR_MODEL for a criterion stored on a one-image model, or REFERENCES_UNUSED).
# Inheriting added options.reference to every criterion a model answers, so {error} may advise
# dropping a block the caller never sent: the fix is to send `criteria` explicitly.
REFERENCE_INHERITED_REQUEST_INVALID: str = (
    "the criteria inherited from the references are not a valid request: {error}; send "
    "`criteria` explicitly to choose (inheriting adds options.reference to every criterion a "
    "model answers)"
)
# detail.reference.note when the plan holds no example for a criterion (analysis/references.py
# JobReferences.guide): {rule} REFERENCE_MATCHED_BY_KEY / REFERENCE_MATCHED_BY_NAME. When every
# matched example was skipped as unfit, the note is REFERENCE_UNFIT_NOTE alone (it names them).
REFERENCE_NOT_IN_PLAN_NOTE: str = "this criterion was not in the submitted plan"
REFERENCE_NO_EXAMPLE_NOTE: str = "no listed reference has a usable criterion {rule}"
REFERENCE_MATCHED_BY_KEY: str = "with key {value!r}"
REFERENCE_MATCHED_BY_NAME: str = "named {value!r}"
# The same under `auto` (JobReferences._auto_guide): no selection for the item, a failed selection
# call ({error}), or a selection that kept no match at or above {min} (REFERENCE_AUTO_MIN_CONFIDENCE)
# with a usable criterion {rule} — REFERENCE_UNFIT_NOTE alone when the matches it kept do not fit.
REFERENCE_AUTO_NO_SELECTION_NOTE: str = "no selection was made for this item"
REFERENCE_AUTO_SELECTION_FAILED_NOTE: str = "the selection call failed: {error}"
REFERENCE_AUTO_NO_EXAMPLE_NOTE: str = (
    "the selection matched no reference with a usable criterion {rule} at confidence >= {min}"
)
# A guided unit some of whose calls failed (analysis/llm_eval.py): the answer combines the rest.
REFERENCE_CALLS_FAILED_NOTE: str = (
    "{failed} of {calls} reference-guided calls failed; the answer combines the rest"
)
# The same for a guided adaptive criterion's escalation (detail.reference.escalation_calls).
REFERENCE_ESCALATION_CALLS_FAILED_NOTE: str = (
    "{failed} of {calls} reference-guided escalation calls failed"
)
# A guided ADAPTIVE criterion that escalated, some (or every one) of its guided readouts failed:
# the answer is the escalation's, so nothing "combines the rest" (replaces
# REFERENCE_CALLS_FAILED_NOTE for its readout calls).
REFERENCE_READOUTS_FAILED_ESCALATED_NOTE: str = (
    "{failed} of {calls} reference-guided readouts failed; the unit escalated"
)
# A guided stage planned at RUN time on a model that no longer takes an example beside the
# candidate — its max_images_per_prompt lowered below 2, or made text-only, since submit (which
# refuses such a model: REFERENCE_NEEDS_PAIR_MODEL / REFERENCE_ESCALATES_TO): the unit errors with
# it; an adaptive escalation fails with it, so a complete readout's answer stands.
REFERENCE_NO_ROOM_AT_RUN: str = (
    "model {model!r} takes {images} image(s) per prompt now (the registry changed since this job "
    "was submitted), so no reference example fits beside the candidate; resubmit"
)
# detail.reference.calibration (analysis/llm_eval.py; A): the confidence of a guided answer was
# calibrated by a curve fitted on UNGUIDED answers — a readout's fast.calibration leaf (applied to
# every guided readout before they combine), or a reasoned answer's confidence.calibration
# headline. Null when nothing calibrated it. Measured later. The same mark is a fast box-loop
# attempt's `verify_calibration` (llm/boxes.py _verify_fast): its verify readout was shown
# reference crops AND fast.calibration.verify (fitted on unguided readouts) rated it.
REFERENCE_CALIBRATION_UNGUIDED: str = "unguided"

# options.reference.combine — how several guided calls' answers become one: any / all each
# answer type's own aggregate formula (units.combine / pick and llm.answers.combine, exactly what
# an aggregate level does over the same units; a rating's: any the best, all the lowest); mean
# POOLS the calls into ONE answer judged as one is (the user's rule C, 2026-12-04 —
# units.pool_readouts / pool_stated: readouts' distributions averaged then the type's own
# single-readout rule; reasoned calls' confidences as support for their own band, the most
# supported band winning — a tie to the lower — with its calls' mean score / count), never an
# aggregate level's mean. REFERENCE_COMBINES is the field's values (a Literal in
# api/criterion_options.py — a test pins them equal); REFERENCE_COMBINE_RULES what each answer
# type takes: hits no `sum` (a sum of guided calls counts one page several times — and no `mean`
# beside an up_to, HITS_UP_TO_REFERENCE_MEAN, as a level refuses it), a value no
# `mean`, a choice without pass.labels mean only (no best or worst label — REFERENCE_COMBINE_
# UNJUDGED_CHOICE). Unset = REFERENCE_COMBINE_DEFAULT, or the type's own default where it refuses
# that (a verdict-less choice: mean). Another is a 400 (REFERENCE_COMBINE_REFUSED: {combine},
# {what} REFERENCE_ANSWER_WHAT's, {rules} and {why} REFERENCE_COMBINE_WHY's).
REFERENCE_COMBINES: tuple[str, ...] = ("any", "all", "mean")
REFERENCE_COMBINE_RULES: dict[str, tuple[str, ...]] = {
    "rating": ("any", "all", "mean"),
    "hits": ("any", "all", "mean"),
    "label": ("any", "all", "mean"),
    "value": ("any", "all"),
}
REFERENCE_COMBINE_UNJUDGED_CHOICE: tuple[str, ...] = ("mean",)
REFERENCE_COMBINE_DEFAULT: str = "any"
REFERENCE_COMBINE_REFUSED: str = (
    "reference.combine {combine!r} is not a rule {what} combines its guided calls by ({rules}): "
    "{why}"
)
REFERENCE_COMBINE_WHY: dict[str, str] = {
    "value": "a value has no mean — any keeps the first call that found it, all the first that "
             "did not",
    "choice": "a choice without pass.labels has no best or worst label — mean pools the calls' "
              "answers",
}
REFERENCE_COMBINE_DESCRIPTION: str = (
    "How several examples' calls become one answer: 'any' the best (a rating's highest score "
    "with its reason, a hits count's highest, a label's first passing answer, a value's first "
    "found) and 'all' the worst — the answer type's own aggregate formula, the chosen call kept "
    "whole; 'mean' POOLS the calls into ONE answer judged as one answer of the type is — readouts "
    "(fast, adaptive) average their distributions and read the verdict, score / count / label, "
    "confidence and reason off that average as one readout's are; reasoned calls count each "
    "call's confidence as support for its own verdict band (a label: its label), the band with "
    "the most support wins (a tie to the lower band), with the mean score / count of its calls, "
    "that support as its confidence and the reason of its call nearest that mean (a label: the "
    "first call that stated it) — so a mean never reports a verdict no call gave. A value takes "
    "any / all, a choice without pass.labels mean only, a hits count with an up_to any / all "
    "(its 'up_to or more' bucket is no count to average); unset = 'any', or 'mean' for that "
    "choice."
)

# The `auto` selection's catalogue (references/render.py catalogue_text): one line per usable
# criterion of a pool reference, in its answer type's words, its verdict re-judged under the
# request criterion it matches and fits (else as stored; a typed score follows it —
# api/criterion_options.rejudged_expected). {name} the reference criterion; a rating's {score} as
# stored, a count's {count} (REFERENCE_CAPTION_CENSORED when a lower bound; no verdict when a lower
# bound is below the request's pass.min).
CATALOGUE_LINES: dict[str, str] = {
    "rating": "'{name}' was {verdict} ({score})",
    "hits": "'{name}' counted {count} ({verdict})",
    "hits_unjudged": "'{name}' counted {count}",
    "label": "'{name}' was '{label}' ({verdict})",
    "label_unjudged": "'{name}' was '{label}'",
    "value": "'{name}' was '{value}'",
    "value_not_found": "'{name}' was not on the page",
}

# GET /answer-types `allows.references` — each answer type's (and label kind's): what a guided
# call is shown and how its calls combine (§ How a reference guides above).
ANSWER_ALLOWS_REFERENCES: dict[str, str] = {
    "rating": (
        "yes, every mode (reasoned, fast, adaptive's readout and escalation): rating examples, "
        "captioned with their verdict and score re-judged under this criterion's pass block (a "
        "fast prompt prints the score - 1, its 0-9 digit scale); a three-image call pairs a "
        "PASS / MARGINAL example with a FAIL one; combine any (the best) / all (the lowest) / "
        "mean (the calls pooled and judged as one rating)"
    ),
    "hits": (
        "yes, every mode: hits-count examples, captioned with the count and its verdict under "
        "this criterion's pass.min (a lower bound below it has none, and rides alone); a "
        "three-image call pairs a PASS example with a FAIL one; "
        "combine any / all (the hits formulas) / mean (the calls pooled and judged as one "
        "count) — never sum; mean never beside an up_to"
    ),
    "label": (
        "yes, every mode and kind: examples of the same kind (a choice / levels: the same labels "
        "— order, meanings and pass.labels may differ), captioned with their label (and its "
        "verdict under this criterion's pass.labels); a three-image call pairs two DIFFERENT "
        "labels; combine any / all / mean (the calls pooled and judged as one label; a choice "
        "without pass.labels: mean only)"
    ),
    "yesno": (
        "yes, every mode: yes / no examples, captioned with their answer and its verdict under "
        "this criterion's pass.labels; a three-image call pairs a yes with a no; combine any / "
        "all / mean; the box loop is shown the 'yes' examples only"
    ),
    "choice": (
        "yes, every mode: choice examples with the same labels (order, meanings and pass.labels "
        "may differ), captioned with their label (and its verdict when this criterion has "
        "pass.labels); a three-image call pairs two different labels; combine any / all / mean "
        "with pass.labels, mean only without"
    ),
    "levels": (
        "yes, every mode: levels examples with the same levels, captioned with their level (and "
        "its verdict when this criterion has pass.labels); a three-image call pairs two different "
        "levels; combine any / all / mean"
    ),
    "value": (
        "yes, every mode: examples of a value of the same format, captioned with the value read "
        "or 'not on the page'; a three-image call pairs a found example with a not-found one; "
        "combine any (the first found) / all (the first not found) — mean is a 400; the box "
        "loop is shown the found examples only"
    ),
}

# ── The reference record and its edits (references/finalize.py,
#    api/reference_schemas.py, api/references.py) ───────────────────────────
# A record's warnings (references/finalize.py merge). {name}, {status} and
# {error} (" (<the unit's error>)" or "") filled in.
REFERENCE_NO_EXPECTED: str = (
    "{name!r}: no expected answer — the pipeline returned status {status!r}{error}; set one "
    "with PATCH /references/{{id}} answers"
)
REFERENCE_WHOLE_PAGE: str = (
    "{name!r}: no region was supplied or located, so the whole page is the example"
)
# The creation job's one hard failure (references/finalize.py ReferenceIncomplete): no
# criterion ended with an expected answer. {why} is the warnings, joined.
REFERENCE_INCOMPLETE: str = (
    "no criterion of this reference has an expected answer: the pipeline answered none of "
    "them (and from_job supplied none) — {why}"
)
REFERENCE_INCOMPLETE_SEE_JOB: str = "see the creation job"
# 400s on a reference's regions, POST and PATCH alike (api/reference_schemas.py,
# api/references.py _regions_px). {field} is "regions[<name>]" / "regions[<name>][<i>]".
REFERENCE_REGION_GRID_RANGE: str = "{field}: grid coordinates run 0-{grid}"
REFERENCE_REGION_OFF_PAGE: str = (
    "{field} falls outside the {width}×{height} page (at {at}); pixel regions are in "
    "ORIGINAL page pixels — use region_units 'grid' for 0-1000"
)
# PATCH /references/{id} (api/reference_schemas.py ReferencePatch / AnswerPatch,
# api/references.py patch_reference). The editable fields, as the empty-patch and
# unknown-key 400s name them.
REFERENCE_PATCH_FIELDS: tuple[str, ...] = (
    "title", "description", "tags", "criteria_keys", "answers", "regions",
)
REFERENCE_PATCH_EMPTY: str = "send at least one of " + ", ".join(
    f"'{f}'" for f in REFERENCE_PATCH_FIELDS
)
REFERENCE_PATCH_UNKNOWN_KEY: str = (
    " — the editable fields are " + ", ".join(REFERENCE_PATCH_FIELDS)
    + " (with region_units); the criteria and the page are fixed: a new question is a new "
    "reference"
)
# A map field sent as null, or empty ({field}: criteria_keys / answers / regions; {what}: what
# a null value clears).
REFERENCE_PATCH_MAP_NULL: str = (
    "{field} is an object {{criterion name: …}}; null {what}, not the map"
)
REFERENCE_PATCH_MAP_EMPTY: str = "{field} is empty; name at least one criterion"
REFERENCE_PATCH_NULL_CLEARS: dict[str, str] = {
    "criteria_keys": "clears one criterion's key",
    "answers": "clears one criterion's expected answer",
    "regions": "is not a region list — [] means the whole page",
}
REFERENCE_PATCH_REGION_UNITS_ALONE: str = (
    "region_units says what `regions` is in; send it with regions"
)
# 400: a name in criteria_keys / answers / regions that is not a criterion of the reference.
REFERENCE_PATCH_NOT_CRITERIA: str = (
    "{field} names {unknown}, which are not criteria of reference {id!r} (known: {known})"
)
# 409: criteria_keys / answers / regions on a reference that is not ready ({fields} the ones sent),
# or whose stored criterion no longer validates on this container.
REFERENCE_PATCH_NOT_READY: str = (
    "reference {id!r} is {status}; {fields} needs a ready reference (its criteria are fixed "
    "when it is ready)"
)
REFERENCE_PATCH_STALE_CRITERION: str = (
    "reference {id!r}'s criterion {name!r} does not validate on this container ({why}); it "
    "cannot be edited — save a new reference"
)
# 409: regions on a reference whose working image (working.jpg, what a composite is drawn on)
# is missing or unreadable.
REFERENCE_PATCH_NO_WORKING_IMAGE: str = (
    "reference {id!r}'s working image (working.jpg) is missing or unreadable, so its "
    "composites cannot be drawn again — save a new reference"
)
# answers: one entry is {<the answer's field>, "reason"?} — the field named by the reference
# criterion's answer type (REFERENCE_PATCH_ANSWER_FIELD) — or null (clears it).
REFERENCE_PATCH_ANSWER_FIELD: dict[str, str] = {
    "rating": "score", "hits": "count", "label": "label", "value": "value",
}
# What each answer type takes, as its refusals end ("… takes {accepts}").
REFERENCE_PATCH_ACCEPTS: dict[str, str] = {
    "rating": f'{{"score": {SCORE_LO}-{SCORE_HI} (a decimal allowed), "reason"?}}',
    "hits": f'{{"count": 0-{HITS_CAP}, "reason"?}}',
    "label": '{"label": one of its labels, "reason"?}',
    "value": '{"value": a value in its format, or null when it is not on the page, "reason"?}',
}
REFERENCE_PATCH_VERDICT: str = (
    "'verdict' is never sent — it is derived from the answer under the criterion's own pass "
    "block; send the answer alone"
)
REFERENCE_PATCH_ONE_ANSWER: str = (
    "send exactly one answer field — score (a rating), count (hits), label or value — and "
    "optionally reason; or null instead of the object to clear the expected answer (got {got})"
)
# What a criterion answers, as REFERENCE_PATCH_WRONG_FIELD names it ({kind} / {format} filled in).
REFERENCE_PATCH_ANSWERS_WHAT: dict[str, str] = {
    "rating": "a rating", "hits": "a hits count", "label": "a label ({kind})",
    "value": "a value (format {format})",
}
REFERENCE_PATCH_WRONG_FIELD: str = (
    "answers[{name!r}]: criterion {name!r} answers {what}, which takes {accepts}; got "
    "{field!r}"
)
REFERENCE_PATCH_LABEL_UNKNOWN: str = (
    "answers[{name!r}]: {label!r} is not one of its labels ({labels})"
)
REFERENCE_PATCH_VALUE_UNPARSED: str = (
    "answers[{name!r}]: not a {format} value — {why}"
)

# ── options.reference as a caller reads it (api/criterion_options.py,
#    api/schemas.py) ─────────────────────────────────────────────────────────
# A criterion is guided by the request's references only when it has
# options.reference (ZT-603 phase 4, B21): true or {} is the defaults, false
# or absent is not guided. The field's description (LLMOptions / CVOptions
# .reference), the first paragraph of ReferenceOptions' description (its
# JSON schema's, GET /criterion-types reference.options_schema; the `boxes`
# paragraph is REFERENCE_OPTIONS_DOC) and GET /criterion-types
# reference.guided.
REFERENCE_FIELD_DESCRIPTION: str = (
    "Guide this criterion with the request's `references`: true or {} for the defaults, an "
    "object for settings; absent or false = not guided. Only with `references` on the "
    "request — see GET /criterion-types `reference`."
)
# The request's `references` field (api/schemas.py RequestReferences, on AssessRequest and the
# dry run's AssessValidateRequest; the generated POST /assess and /assess/validate request
# schemas).
REFERENCES_FIELD_DESCRIPTION: str = (
    "Stored worked examples (POST /references) to show the vision model beside each "
    "criterion that has options.reference (a criterion is guided only with it): a list of "
    "reference ids, \"auto\", or {\"auto\": true, \"tags\": [...], \"tags_match\": \"all\" | "
    "\"any\"}."
)
REFERENCE_OPTIONS_INTRO: str = (
    "``options.reference`` — how the request's references guide one criterion.\n\n"
    "A criterion is guided only when it has this block: true or ``{}`` is the defaults, "
    "false or absent is not guided. Only meaningful when the request lists "
    "``references``; sending it without them is a 400."
)
REFERENCE_GUIDED_ONLY_WITH: str = (
    "only a criterion with options.reference (true or {} for the defaults, an object for "
    "settings); absent or false = not guided — a request listing references with no such "
    "criterion is a 400"
)
# 400 (api/schemas.py CriteriaRequest._reference_rules): references listed, and
# no criterion of the request has options.reference.
REFERENCES_UNUSED: str = (
    "the request lists references, and no criterion has options.reference, so they would "
    "guide nothing — add options.reference (true or {} for the defaults) to each criterion "
    "they should guide, or drop references"
)
# 400 (api/schemas.py check_model_rules): a guided criterion on a model that
# cannot carry an example beside the candidate. {where} ("criterion 'x' runs on
# model 'y'") and {why} ("is text-only" / "takes 1 image per prompt") filled in.
REFERENCE_NEEDS_PAIR_MODEL: str = (
    "{where}, which {why}, so a reference example cannot be shown beside the candidate; "
    "pick a model with max_images_per_prompt >= 2, drop options.reference, or drop "
    "`references`"
)
# REFERENCE_NEEDS_PAIR_MODEL's {where} for a guided adaptive criterion's escalation model (its
# reasoned call is shown the same examples — CLASSIFIER_ESCALATION_MODEL).
REFERENCE_ESCALATES_TO: str = (
    "criterion {name!r} (options.mode 'adaptive') escalates to model {model!r} "
    "(CLASSIFIER_ESCALATION_MODEL)"
)

# ── Text aggregation (analysis/aggregate.py) ────────────────────────────────
# A text hits mean / sum record keeps the first this-many snippets of its members, each tagged with
# the member it came from (analysis/aggregate.py _hits_level) — the matcher's own MAX_SNIPPETS
# (common.documents.textmatch; a test pins them equal).
TEXT_AGGREGATE_MAX_SNIPPETS: int = 8

# ── Text-hit regions (analysis/text_eval.py) ───────────────────────────────
# Cap on regions derived from one text criterion's matches, per page. A regex
# like `\d` on a dense scan would otherwise localise every digit.
TEXT_REGION_MAX_HITS: int = 200

# ── Grounding experiment (bin/grounding_experiment.py) ─────────────────────
# Defaults for the operator script that measures how well the vision model
# boxes things (plan § 3.3, step 0). GROUNDING_IMAGE_SUFFIXES is what counts
# as an input image when a directory is scanned; GROUNDING_DEFAULT_CRITERIA
# names the repo fixtures and criteria worth asking about each — defaults
# rather than requirements, since the point of the experiment is the
# operator's own documents.
GROUNDING_IMAGE_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png"})
GROUNDING_DEFAULT_CRITERIA: dict[str, list[str]] = {
    "Neighborhood.jpeg": [
        "a house", "a tree", "a parked car", "a roof", "the sky",
        "solar panels", "a swimming pool",
    ],
    "greenery_and_sky.png": ["a swimming pool", "the sky", "vegetation"],
    "text_blocks.png": ["a heading", "a dollar amount", "an email address"],
    "photo_of_letter.png": ["a heading", "a signature", "a printed paragraph"],
}
# bin/grounding_experiment.py --gate (ZT-603 phase 4): a paired bootstrap over
# (set, page, criterion) pairs, stratified by set; per check PASS / FAIL /
# INCONCLUSIVE against the tolerance δ (--max-rate-loss), NOT MEASURED under
# GROUNDING_GATE_MIN_PAIRS pairs. δ 0.05 is the user's decision (B11), not a
# measured value.
GROUNDING_GATE_MAX_RATE_LOSS: float = 0.05
GROUNDING_GATE_BOOTSTRAP_DRAWS: int = 10_000
GROUNDING_GATE_BOOTSTRAP_SEED: int = 603        # fixed: a re-run prints the same bounds
GROUNDING_GATE_BOUND: float = 0.95              # one-sided: the 5th / 95th percentiles of Δ
GROUNDING_GATE_MIN_PAIRS: int = 10

# ---------------------------------------------------------------------------
# SSRF blocklist (analysis/loading.py)
# ---------------------------------------------------------------------------
# Private/internal IP ranges a caller-supplied document URL must never resolve
# to. analysis.loading.validate_url() resolves the hostname and rejects the
# fetch if any resolved address falls in one of these. The list is
# common.net.DEFAULT_BLOCKED_NETWORKS — the same one the detector service
# uses, so the two cannot drift. Append a network here to fence off more of
# this deployment's infrastructure; never remove the RFC1918 or loopback
# entries — on ai_shared that would let a URL reach litellm, the databases, or
# the vLLM containers.
BLOCKED_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = list(
    DEFAULT_BLOCKED_NETWORKS
)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
# Set LOG_LEVEL=DEBUG in docker-compose.classifier.yml to see per-step debug
# output across all modules.  INFO (default) shows the key decision points.
LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO").upper()

# ---------------------------------------------------------------------------
# Default criteria (used when the caller omits the criteria field)
# ---------------------------------------------------------------------------
# `type` is the evaluation path (llm | text | cv | detector); everything
# type-specific — here the rubric the LLM applies — lives in `options`.
DEFAULT_CRITERIA: list[dict] = [
    {"name": "document legibility",  "type": "llm", "options": {"hint": "quality"}},
    {"name": "image sharpness",      "type": "llm", "options": {"hint": "quality"}},
    {"name": "proper exposure",      "type": "llm", "options": {"hint": "quality"}},
    {"name": "absence of artifacts", "type": "llm", "options": {"hint": "quality"}},
]
