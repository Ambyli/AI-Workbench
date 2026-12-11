# `documents`

Document intake and text: content-type and size checks, decoding, base64 / URL / text input through the SSRF guard, SVG <image> inlining, OCR, the working image and page geometry, text layers, joined document text, a submitted document's record.

## Modules

| Module | What it holds |
|---|---|
| `decoding.py` | Image bytes to BGR (with the cv2 fallback) and an image's size after EXIF orientation. |
| `intake.py` | A submitted document's bytes: base64, url (validate_url through common.net, SSRF guard) or text. |
| `joining.py` | A document's pages' text joined for a document-scope search: PAGE_SEPARATOR, JoinedText, JoinedSink, join_pages and split_hits (hits back to pages). |
| `loading.py` | Bytes to a Document (load_document_bytes, load_document_page), the declared-type allowlist, the thumbnail check. |
| `ocr.py` | The process-wide OCR engine (get_ocr_engine, ocr_engine_status), OCR_PASSES (the OCR concurrency limit), the OCR modes (OcrMode), configured_engine (CLASSIFIER_OCR_ENGINE as configured, never loading it) and running_engine_name (the running engine's name). |
| `receipt.py` | A document as received at submit: Upload (its bytes and the name the caller gave it; the api routes build it), SubmittedDocument, its recorded file name (json_filename), its '#i filename' label in a 400 (document_label). |
| `scaling.py` | The working image (working_image_of) and a page's geometry (page_geometry). |
| `settings.py` | MIN_IMAGE_WIDTH / _HEIGHT, MAX_ITEMS, PDF_RENDER_DPI, OCR_ENGINE, OCR_MIN_NATIVE_CHARS, OCR_WORKERS, SVG_FETCH_*, ACCEPTED_CONTENT_TYPES, MAX_WORKING_DIMENSION, FETCH_TIMEOUT, FETCH_USER_AGENT, BLOCKED_NETWORKS. |
| `svg.py` | SVG <image> inlining at submit (opt-in): resolve_svg_images, one image fetch, the warning URL cut, and the submit-side pass over the request's documents (inline_svg_images). |
| `textlayer.py` | A text layer's identity: ocr_settings, layer_key, the LayerSink type. |
| `wording.py` | none: the intake 400s are written inline at their raise sites |

## Environment variables

- CLASSIFIER_OCR_ENGINE
- CLASSIFIER_OCR_WORKERS
- CLASSIFIER_OCR_MIN_NATIVE_CHARS
- CLASSIFIER_PDF_RENDER_DPI
- CLASSIFIER_MIN_IMAGE_WIDTH / _HEIGHT
- CLASSIFIER_MAX_ITEMS
- CLASSIFIER_SVG_FETCH_IMAGES / _MAX_IMAGES / _MAX_BYTES / _TIMEOUT_S

## Rules

- The worker never touches the network for input: URLs and SVG <image> links are fetched at SUBMIT through common.net.fetch_url (SSRF guard, no redirects)

## From analysis/loading.py

Bytes in, ``common.documents.Document`` out — plus the checks on the way (documents.loading,
documents.decoding, documents.intake, documents.svg).

Everything the pipeline needs before a criterion can run: the declared-type
allowlist, the image decode (EXIF orientation applied once, here, so every
image page in the service goes through the same path), the kind detection and
per-kind load, and the fetch for a caller-supplied URL.

    validate_content_type()      — allowlist check on the declared upload type.
                                   Advisory: the magic bytes have the final say.
    validate_image_dimensions()  — reject page images too small to assess.
    _decode_image_bgr()          — raw image bytes → BGR numpy array.
    load_document_bytes()        — raw bytes → Document (kind detection, every
                                   page up to ``max_pages``, PDF render DPI).
    load_document_page()         — raw bytes → a ONE-page Document: page
                                   ``page`` of a PDF (only the pages up to it
                                   are rendered), the image, or the SVG. What
                                   a reference — always one page — is built on.
    validate_url()               — the SSRF check on a caller-supplied URL. The
                                   rule itself is ``common.net`` (the detector
                                   service needs the identical one); this is the
                                   classifier-side adapter that supplies
                                   ``documents.settings.BLOCKED_NETWORKS`` and turns a
                                   refusal into the HTTP 400 the endpoints return.
    load_input_bytes()           — base64, URL, or inline text → raw bytes.
                                   The URL fetch is ``common.net.fetch_url``
                                   (SSRF check first, no redirects).
    resolve_svg_images()         — an SVG's external ``<image>`` links fetched
                                   (``common.net.fetch_url``, bounded by the
                                   CLASSIFIER_SVG_FETCH_* knobs) and inlined as
                                   ``data:`` URIs, each failure a warning. Runs
                                   AT SUBMIT, only when
                                   CLASSIFIER_SVG_FETCH_IMAGES is on.

Process flow position: below the pipeline. The documents modules import each
other, the core packages, ``common``, ``artifacts.textlayer`` (``documents.joining``:
the text-layer file names) and fastapi's ``HTTPException`` (the intake 400s);
``documents.decoding.image_size`` imports ``api.references`` inside the function
(its 400 helper ``_bad``), and two annotation-only imports sit under
``TYPE_CHECKING`` (``api.schemas`` in ``documents.receipt``, ``analysis.context`` in
``documents.joining``). ``load_input_bytes`` / ``validate_content_type`` are called
at submit by ``api.assess`` and ``api.references`` (the bytes are needed there,
for the item cap — a PDF counts its pages); ``resolve_svg_images`` by
``api.references`` and, for ``api.assess``, by ``documents.svg.inline_svg_images``;
``load_document_bytes`` by ``jobs.runners`` in the worker, once per document
(``load_document_page`` once per reference).
