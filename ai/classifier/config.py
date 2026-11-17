"""Central configuration for the Document Classifier service.

All tuneable values live here — environment-driven settings AND the
module-level constants the pipeline used to keep next to the code that used
them (the 1-10 score scale and its verdict bands, content-type allowlist,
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

from common.net import DEFAULT_BLOCKED_NETWORKS


def _env_flag(name: str, default: str) -> bool:
    """A boolean environment knob: 1 / true / yes / on (any case) is True."""
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# The models — see models.yaml and llm/models.py, not this file
# ---------------------------------------------------------------------------
# Every model a request may select (endpoint, served name, API key variable,
# vision or text-only, images per prompt, reasoning setting, token budgets
# per call kind, timeout, concurrency, text budget) is an entry in the
# checked-in registry ai/classifier/models.yaml, validated at startup by
# llm/models.py and served as GET /models. The env vars that used to set one
# global model here (VISION_LLM_API, VISION_LLM_MODEL,
# CLASSIFIER_REASONING_STRENGTH, VISION_LLM_MAX_TOKENS,
# VISION_LLM_MAX_IMAGES_PER_PROMPT, CLASSIFIER_MAX_LLM_CALLS,
# CLASSIFIER_HTTP_TIMEOUT_S, CLASSIFIER_LLM_BBOX_MAX_TOKENS,
# CLASSIFIER_REFERENCE_SELECT_MAX_TOKENS, CLASSIFIER_TEXT_CHAR_BUDGET) were
# removed with no fallback; startup warns about any still set.

# ---------------------------------------------------------------------------
# The score scale and the verdict bands (utils.py verdict_from_score; the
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
# (the readout's digits are this scale moved down by one), the BreakdownInput
# descriptions (api/reference_schemas.py), classifier.schemas.json's score
# bounds and API.md — and each CV detector's curve places its scores in these
# bands (cv/features.py, cv/quality.py: the curve is the detector's own, only
# its clamp to the scale reads these). Change all of them together. A clamp
# to the scale reads SCORE_LO / SCORE_HI; a line that IS the PASS line reads
# SCORE_PASS_MIN (LLM_BBOX_PRESENCE_MIN, LLM_BBOX_VERIFY_PASS's default, a
# detector hit under DETECTOR_STRONG_SCORE, a fuzzy near miss's ceiling).
#
# The lowest score: absent, unreadable, nothing found.
SCORE_LO: int = 1
# The highest score: clearly present, a full hit.
SCORE_HI: int = 10
# The lowest PASS score; the PASS band is SCORE_PASS_MIN..SCORE_HI.
SCORE_PASS_MIN: int = 7
# The lowest MARGINAL score; below it is FAIL, from SCORE_LO.
SCORE_MARGINAL_MIN: int = 4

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
#
# TEXT_MIN_COUNT_CAP bounds a `text` criterion's `options.min_count` (how many
# matches the text layer must contain). It mirrors the matcher's own guards in
# common.documents.textmatch; the pattern-length cap (MAX_PATTERN_CHARS) stays
# there because the matcher enforces it for every caller, not just this one.
CRITERION_NAME_MAX_CHARS: int = max(
    1, int(os.environ.get("CLASSIFIER_CRITERION_NAME_MAX_CHARS", "200"))
)
TEXT_MIN_COUNT_CAP: int = max(1, int(os.environ.get("CLASSIFIER_TEXT_MIN_COUNT_CAP", "1000")))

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
SVG_FETCH_IMAGES: bool = _env_flag("CLASSIFIER_SVG_FETCH_IMAGES", "false")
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
# llm/validate.py parses, not wording) and ReferenceExample.caption() (built
# from the example's score and reason).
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

# ── The box loop's examples (BoxExample; build_bbox_prompt / build_verify_prompt)
# All the wording the loop's guided prompts add, in one place so it is tuned
# here. With no examples none of it is sent.
#
# The caption shown before each example image, by (verdict, crop). A composite
# is the reference's working page with the criterion's outline drawn on it; a
# crop is cut from its ORIGINAL page around the first region and has no
# outline drawn, so it cannot say "the coloured box outlines it".
#
# The crop captions (refine and verify, and the ask under the position check)
# say the example is FROM ANOTHER DOCUMENT and was PASS "there", not "here": a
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
MARKS_SYSTEM_PROMPT: str = (
    "You pick numbered marks in images. You answer with mark numbers and nothing else. "
    f"{JSON_ONLY_SENTENCE}"
)
MARKS_PROMPT: str = (
    "Find this feature in {attached}: {name}\n\n"
    "{crop_is} a zoomed-in crop of a larger document. Every line of text found in it is "
    "outlined and numbered: the number is on a coloured tab at the left end of its line. "
    "There are {count} marks, numbered 1 to {count}.\n"
    "{feedback}\n"
    "Rules:\n"
    "  - Answer with the number of every mark whose line IS part of the feature, and no "
    "others. A feature written over several lines (a label on one line, its value on the "
    "next) is all of those numbers.\n"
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
# the LLMOptions.mode description and criterion_types()'s mode block
# (api/criterion_options.py), LLM_RESULT's confidence FieldSpec
# (analysis/llm_eval.py) and API.md § Fast mode — change all of them together.
FAST_DIGITS: tuple[str, ...] = tuple("0123456789")
FAST_SCORE_OFFSET: int = SCORE_LO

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
# criterion's model and are never guided by references
# (api/criterion_options.py reads_out, guided_by_references).
READOUT_MODES: tuple[str, ...] = ("fast", "adaptive")
# The prompts build_llm_prompt writes (llm/prompts.py `style`; llm/ never
# imports api/). Adaptive has none of its own: its readout is the fast prompt
# and its escalation the reasoned one.
PROMPT_STYLES: tuple[str, ...] = ("reasoned", "fast")

# ── A `fast:` block's defaults and bounds (llm/models.py FastConfig) ──────
# The answer types fast.calibration may be fitted for and fast.escalate_below
# set per (the 1-10 rating only).
FAST_ANSWER_TYPES: tuple[str, ...] = ("rating",)
# The answer type of every criterion today — the 1-10 rating (typed answers
# are ZT-603 phase 3): whose calibration and threshold a readout reads
# (analysis/llm_eval.py, bin/confidence_calibration.py).
DEFAULT_ANSWER_TYPE: str = "rating"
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
# fast.escalate_below.<answer type>: the readout's 0-100 confidence under it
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
# 400: options.reference on a fast / adaptive criterion (api/schemas.py
# CriterionInput).
FAST_NOT_GUIDED: str = (
    "references guide the reasoned scoring call, and options.mode 'fast' is a one-token "
    "readout with no reasoning for an example to steer; drop options.reference or use "
    "mode 'reasoned'"
)
ADAPTIVE_NOT_GUIDED: str = (
    "references guide the reasoned scoring call, and options.mode 'adaptive' starts with a "
    "one-token readout (its escalation is never guided either); drop options.reference or "
    "use mode 'reasoned'"
)
# detail.reference.note on a fast / adaptive criterion in a request with
# references (analysis/references.py JobReferences.guide): answered, never
# guided.
FAST_NOT_GUIDED_NOTE: str = (
    "options.mode 'fast' is not guided by references: a one-token readout has no "
    "reasoning for an example to steer — use mode 'reasoned' for a guided criterion"
)
ADAPTIVE_NOT_GUIDED_NOTE: str = (
    "options.mode 'adaptive' is not guided by references: it starts with a one-token "
    "readout, and its escalation is never guided either — use mode 'reasoned' for a "
    "guided criterion"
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
# 400: POST /references with an explicit fast / adaptive criterion
# (api/reference_schemas.py ReferenceRequest); {mode} and {names} filled in.
REFERENCE_REFUSES_READOUT_MODE: str = (
    "options.mode {mode!r} on {names}: a reference records reasoned 1-10 answers (its "
    "expected answer becomes a later prompt's caption); drop options.mode or use 'reasoned'"
)
# A reference's warning when from_job does not copy a unit's answer and
# observation (api/references.py _resolve_from_job): the job ran the
# criterion fast, or adaptive and its readout stood (it did not escalate — or
# the unit errored). {name}, {job_id}, {ran} (FROM_JOB_RAN_AS by mode) and
# {then} (FROM_JOB_THEN_BREAKDOWN / FROM_JOB_THEN_RESCORED) filled in.
FROM_JOB_READOUT_NOT_COPIED: str = (
    "{name!r}: job {job_id!r} {ran}, which is never copied as an expected answer or an "
    "observation — {then}"
)
FROM_JOB_RAN_AS: dict[str, str] = {
    "fast": "ran it as a fast readout (options.mode 'fast')",
    "adaptive": "ran it adaptive (options.mode 'adaptive') and has no reasoned answer for it "
                "— the fast readout stood (it did not escalate) or the unit errored",
}
FROM_JOB_THEN_BREAKDOWN: str = "your breakdown is the answer"
FROM_JOB_THEN_RESCORED: str = (
    "the creation job scores it reasoned; send breakdown[{name!r}] to set it yourself"
)
# A fast result's `reason` (llm/confidence.py rate_readout): a readout writes
# none, so the service writes the band probabilities — and, for a `score:
# false` criterion whose judgement they are, only FAST_REASON_UNJUDGED
# (analysis/llm_eval.py). Never copied into a reference's caption.
FAST_REASON: str = (
    "Fast readout (no reasoning): PASS {PASS:.2f}, MARGINAL {MARGINAL:.2f}, FAIL {FAIL:.2f}."
)
FAST_REASON_UNJUDGED: str = "Fast readout (no reasoning)."
# A readout that failed its unit names the fix (analysis/llm_eval.py — an
# incomplete / capped readout in mode 'fast', a model that lost its fast
# block): appended after the message.
FAST_UNIT_ERROR_FIX: str = " — use mode 'reasoned' for this criterion"
# detail.escalation.why (analysis/llm_eval.py _adaptive) when the readout's
# confidence was under the threshold; under `score: false` (whose judgement
# the number is — detail.escalation.signal is null there) the line without
# it. An incomplete / capped readout's why is the readout's own summary
# ("readout incomplete: …" / "probability cap reached: …").
ESCALATION_WHY_CONFIDENCE: str = "confidence {signal} < {threshold}"
ESCALATION_WHY_CONFIDENCE_UNJUDGED: str = "confidence < {threshold}"
# detail.escalation.error when the escalation could not run at all
# (analysis/llm_eval.py _escalate): the entry lost its key after submit, or a
# text-only escalation model met a page with no text. A failed call's error
# is the call's own message — except an unparseable answer under `score:
# false`: that message quotes the start of the model's answer, which can
# carry the verdict and confidence the criterion does not report, so the
# unit says only this (the service log keeps the full message).
ESCALATION_UNAVAILABLE_AT_RUN: str = "escalation model {model!r} is unavailable: {reason}"
ESCALATION_NO_TEXT: str = (
    "escalation model {model!r} is text-only and this page has no text layer (source "
    "{source!r})"
)
ESCALATION_UNPARSED_UNJUDGED: str = (
    "model {model!r}'s answer could not be parsed after {attempts} attempts (not quoted: a "
    "`score: false` criterion reports no judgement)"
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
    "no model-written reason; never guided by references; the box loop still runs reasoned"
)
MODE_ADAPTIVE_SUMMARY: str = (
    "the fast readout first; when its confidence is under the threshold, or it could not be "
    "read (incomplete / the probability cap), the reasoned scoring call on the escalation "
    "model (" + ESCALATION_MODEL_ENV + ", GET /models escalation) answers instead — its "
    "answer, detail.model and detail.confidence; detail.escalation says what happened. A "
    "failed escalation keeps a complete readout's answer. Never guided by references; the "
    "box loop runs on the criterion's own model, reasoned"
)
ESCALATE_BELOW_RESOLUTION: str = (
    "options.escalate_below (adaptive only), else the criterion's model's models.yaml "
    "fast.escalate_below.rating (GET /models fast.escalate_below), else the service default"
)
MODE_IDENTITY_NOTE: str = (
    "options.mode and options.escalate_below are not part of a criterion's identity "
    "('reasoned' equals unset)"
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
#                         that model has (it was 2, then 4). Lower it to keep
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
# The loop runs only for `llm` criteria with `options.boxes: true` and hint
# presence/auto, and only when the model already
# scored the criterion at or above LLM_BBOX_PRESENCE_MIN — there is nothing to
# locate about a feature the model just said is absent. It never changes a
# score or a verdict: it runs AFTER the scoring call and only adds keys.
#
# LLM_BBOX_MAX_ATTEMPTS bounds the cost, and is also the server cap on a
# criterion's `options.max_attempts` (which may lower it, never raise it).
# Each attempt is one ask plus (when the box validates) one refine and one
# verify call, so 3 attempts is at most 9 small calls per criterion on top of
# that criterion's one scoring call.
#
# LLM_BBOX_VERIFY_PASS is the 1-10 score the crop has to earn. Its default is
# SCORE_PASS_MIN (7), the same line PASS means everywhere else in this
# service; the value is clamped to SCORE_LO..SCORE_HI.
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
LLM_BBOX_GRIDLINES: bool = _env_flag("CLASSIFIER_LLM_BBOX_GRIDLINES", "true")
LLM_BBOX_GRID_STEP: int = max(
    10, int(os.environ.get("CLASSIFIER_LLM_BBOX_GRID_STEP", "100"))
)
LLM_BBOX_REFINE: bool = _env_flag("CLASSIFIER_LLM_BBOX_REFINE", "true")
LLM_BBOX_REFINE_ZOOM: float = max(
    1.0, float(os.environ.get("CLASSIFIER_LLM_BBOX_REFINE_ZOOM", "2.5"))
)
LLM_BBOX_REFINE_MIN_SPAN: float = min(
    1.0, max(0.05, float(os.environ.get("CLASSIFIER_LLM_BBOX_REFINE_MIN_SPAN", "0.2")))
)

# ── The loop's per-criterion settings: these env vars are SERVICE DEFAULTS ──
# LLM_BBOX_REFINE_MODE, LLM_BBOX_VERIFY_PARTIAL, LLM_BBOX_VERIFY_MIN_SPAN and
# REFERENCE_BOX_ASK / _REFINE / _VERIFY / _TEXT below are each the default for
# one criterion option — `options.refine`, `options.verify_partial`,
# `options.verify_min_span`, `options.reference.boxes.{ask,refine,verify}`,
# `options.reference.text` — used when an llm criterion with `boxes: true`
# leaves it unset (api.criterion_options resolves them; `options_used` shows
# the value that ran). A criterion that sets one wins; all off by default.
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

# LLM_BBOX_VERIFY_PARTIAL adds a `partial` field to the verify answer: the
# crop shows the right thing but cuts part of it off (its label, a digit).
# It never moves the score — the 1-10 scale and LLM_BBOX_VERIFY_PASS mean
# what they always did — but when such an attempt is REJECTED, the retry is
# told it was on the right thing and to box the same place larger
# (VERIFY_PARTIAL_REJECT) instead of "look elsewhere". No extra call;
# recorded as `verify_partial` on the attempt.
#
# LLM_BBOX_VERIFY_MIN_SPAN grows the verify crop (after LLM_BBOX_CROP_PAD),
# centred and kept inside the page, to at least this fraction of the page on
# EACH axis — so the crop of a one-line field keeps its label beside it. The
# box, and everything recorded, are unchanged; only what the verify sees
# grows. 0 is the crop as it always was.
LLM_BBOX_VERIFY_PARTIAL: bool = _env_flag("CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL", "false")
LLM_BBOX_VERIFY_MIN_SPAN: float = min(
    1.0, max(0.0, float(os.environ.get("CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN", "0")))
)

# REFERENCE_BOX_ASK / _REFINE / _VERIFY show a criterion's reference examples
# to the loop's ask, refine and verify calls (ZT-527) — until now they guided
# only the scoring call. Only examples WITH a region, at most one PASS-side
# and (at three images per prompt) one FAIL whose reference criterion's hint
# is presence; the ask sees composites (region crops under the position
# check), refine and verify see region crops (analysis.references
# .box_selection). The loop's documented weakness is IDENTIFICATION — asked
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
# defaults: a document opts in per criterion (options.reference.boxes).
# Numbers: API.md § The LLM enforcement loop.
REFERENCE_BOX_ASK: bool = _env_flag("CLASSIFIER_REFERENCE_BOX_ASK", "false")
REFERENCE_BOX_REFINE: bool = _env_flag("CLASSIFIER_REFERENCE_BOX_REFINE", "false")
REFERENCE_BOX_VERIFY: bool = _env_flag("CLASSIFIER_REFERENCE_BOX_VERIFY", "false")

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
REFERENCE_BOX_TEXT: bool = _env_flag("CLASSIFIER_REFERENCE_BOX_TEXT", "false")
REFERENCE_BOX_TEXT_MAX_CHARS: int = 80
REFERENCE_BOX_TEXT_PAD: float = 0.1
REFERENCE_BOX_TEXT_MIN_SPAN: float = 0.05

# Presence score at or above which a criterion is worth locating. Not an env
# knob: it is the service-wide PASS line, SCORE_PASS_MIN, and a deployment
# that moved it here alone would locate features the same result calls FAIL.
LLM_BBOX_PRESENCE_MIN: int = SCORE_PASS_MIN

# The normalised square the model is asked to answer on. 0-1000 rather than
# 0-1 because models emit integers far more reliably than decimals; shared
# with common.vision.geometry.DEFAULT_GRID, which does the conversion.
LLM_BBOX_GRID: float = 1000.0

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
# REFERENCE_POSITION_* drive the opt-in position check (`options.reference.
# position: "check"` on an llm criterion with boxes): the candidate's located
# box and the example's, each as a fraction of its own page, HIT when their
# IoU reaches POSITION_MIN_IOU (a criterion's `min_iou` overrides it) or
# their centres are within POSITION_MAX_OFFSET (0-1, centre distance / √2).
# A MISS caps the score at POSITION_CAP; the cap never raises a score.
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
REFERENCE_POSITION_MIN_IOU: float = max(
    0.0, min(1.0, float(os.environ.get("CLASSIFIER_REFERENCE_POSITION_MIN_IOU", "0.3")))
)
REFERENCE_POSITION_MAX_OFFSET: float = max(
    0.0, min(1.0, float(os.environ.get("CLASSIFIER_REFERENCE_POSITION_MAX_OFFSET", "0.15")))
)
REFERENCE_POSITION_CAP: int = max(
    SCORE_LO, min(SCORE_HI, int(os.environ.get("CLASSIFIER_REFERENCE_POSITION_CAP", "5")))
)
REFERENCE_DESCRIBE: bool = _env_flag("CLASSIFIER_REFERENCE_DESCRIBE", "true")
REFERENCE_DESCRIPTION_MAX_CHARS: int = max(
    1, int(os.environ.get("CLASSIFIER_REFERENCE_DESCRIPTION_MAX_CHARS", "500"))
)

# Code constants for references (not env knobs). The describe call's
# completion budget is per model (models.yaml `max_tokens.describe`). Title /
# tag bounds keep a catalogue line short. REFERENCE_REASON_MAX_CHARS is the
# longest breakdown `reason` a caller may store (api/reference_schemas.py
# BreakdownInput): it is pasted into the example's caption, so it is kept to
# a few sentences. REFERENCE_JPEG_QUALITY is for page.jpg / working.jpg / the
# composites: a composite is what the model will SEE as the example, so it is
# kept higher than a preview.
REFERENCE_TITLE_MAX_CHARS: int = 120
REFERENCE_MAX_TAGS: int = 20
REFERENCE_TAG_MAX_CHARS: int = 40
REFERENCE_REASON_MAX_CHARS: int = 1000
REFERENCE_JPEG_QUALITY: int = 90

# ── Text aggregation (api/criterion_options.py TextOptions) ───────────────
# 400: a text criterion's pages `mean` (an average score) under documents `sum`
# (hit counts added) — the documents would have no hits to add. An omitted
# documents level after a pages `mean` defaults to `mean` instead.
AGGREGATE_MEAN_THEN_SUM: str = (
    "aggregate: pages 'mean' averages the pages' scores and documents 'sum' adds hit "
    "counts, so the documents would have no hits to add; use documents 'mean' (or leave "
    "documents unset), or pages 'sum', 'any' or 'worst'. For both answers, send two text "
    "criteria, one per rule"
)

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
