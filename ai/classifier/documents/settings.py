"""MIN_IMAGE_WIDTH / _HEIGHT, MAX_ITEMS, PDF_RENDER_DPI, OCR_ENGINE, OCR_MIN_NATIVE_CHARS,
OCR_WORKERS, SVG_FETCH_*, ACCEPTED_CONTENT_TYPES, MAX_WORKING_DIMENSION, FETCH_TIMEOUT,
FETCH_USER_AGENT, BLOCKED_NETWORKS.
"""

from __future__ import annotations

import ipaddress
import os

from common import env
from common.net import DEFAULT_BLOCKED_NETWORKS

# Page images smaller than this on EITHER axis are rejected before any
# processing (HTTP 400, "Image too small"). A thumbnail-catcher, nothing
# more: OCR upscales small pages itself, the vision model takes any size,
# and the working-image step only ever shrinks — so the floor is set where
# an image stops being a document at all, not where it gets hard. It was
# 100 × 100, which refused a legitimate input: a crop of one text line
# submitted as its own document (the utility-bill pipeline's stage 3) is
# often under 100 px tall and perfectly readable.
MIN_IMAGE_WIDTH: int = env.env_int("CLASSIFIER_MIN_IMAGE_WIDTH", 32, minimum=1)
MIN_IMAGE_HEIGHT: int = env.env_int("CLASSIFIER_MIN_IMAGE_HEIGHT", 32, minimum=1)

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
MAX_ITEMS: int = env.env_int("CLASSIFIER_MAX_ITEMS", 20, minimum=1)
PDF_RENDER_DPI: int = env.env_int("CLASSIFIER_PDF_RENDER_DPI", 150, minimum=72)
OCR_MIN_NATIVE_CHARS: int = env.env_int("CLASSIFIER_OCR_MIN_NATIVE_CHARS", 20, minimum=0)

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
#     their URLs to the same bound: documents.loading passes it as
#     common.documents.load_document's max_warning_url_chars (the library's
#     own default, DEFAULT_MAX_WARNING_URL_CHARS, is also 200).
#
# OFF by default because every fetch is a beacon: it tells whoever wrote the
# SVG when, and from where, the document was processed. On customer
# documents that is a privacy cost the deployment should choose to pay.
SVG_FETCH_IMAGES: bool = env.env_flag("CLASSIFIER_SVG_FETCH_IMAGES", "false")
SVG_FETCH_MAX_IMAGES: int = env.env_int("CLASSIFIER_SVG_FETCH_MAX_IMAGES", 10, minimum=0)
SVG_FETCH_MAX_BYTES: int = env.env_int("CLASSIFIER_SVG_FETCH_MAX_BYTES", 5000000, minimum=1)
SVG_FETCH_TIMEOUT_S: float = env.env_float("CLASSIFIER_SVG_FETCH_TIMEOUT_S", 10, minimum=0.1)
# The characters of a URL a "not fetched" warning quotes (documents.svg
# resolve_svg_images); a longer one is cut and ends in "…".
SVG_WARNING_URL_MAX_CHARS: int = 200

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

# FETCH_TIMEOUT: seconds to fetch a `type: "url"` document
#   (documents.intake). Separate from the model timeouts on purpose — a
#   slow remote file server is not a reason to hold a submit request for four
#   minutes.
# FETCH_USER_AGENT: the User-Agent sent with every document-URL and SVG
#   <image> fetch (documents.intake, documents.svg) — some servers 403 httpx's default.
FETCH_TIMEOUT: float = 120.0
FETCH_USER_AGENT: str = "Classifier/1.0"

# OCR passes in flight at once (CLASSIFIER_OCR_WORKERS; config.py § Job queue + workers).
OCR_WORKERS: int = env.env_int("CLASSIFIER_OCR_WORKERS", 4, minimum=1)

# Private/internal IP ranges a caller-supplied document URL must never resolve
# to. documents.intake.validate_url() resolves the hostname and rejects the
# fetch if any resolved address falls in one of these. The list is
# common.net.DEFAULT_BLOCKED_NETWORKS — the same one the detector service
# uses, so the two cannot drift. Append a network here to fence off more of
# this deployment's infrastructure; never remove the RFC1918 or loopback
# entries — on ai_shared that would let a URL reach litellm, the databases, or
# the vLLM containers.
BLOCKED_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = list(
    DEFAULT_BLOCKED_NETWORKS
)
