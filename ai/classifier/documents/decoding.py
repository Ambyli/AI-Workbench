"""Image bytes to BGR (with the cv2 fallback) and an image's size after EXIF orientation."""

from __future__ import annotations

import io

import numpy as np
from common.documents import UnsupportedDocumentError, ensure_image_support, image_format
from fastapi import HTTPException
from PIL import Image, ImageOps

from service.log import logger

# Formats headless OpenCV cannot read: a PIL failure on one of these is the
# answer, not a reason to try cv2.imdecode (which would only return None and
# hide PIL's message behind "Failed to decode image.").
_NO_CV2_FALLBACK = frozenset({"heic", "heif", "avif"})


def _decode_image_bgr(raw: bytes):
    """Decode raw image bytes to a BGR numpy array suitable for OpenCV.

    Passed to ``load_document`` as its image decoder, so every image page in
    the system goes through the same path:

      1. ``common.documents.ensure_image_support`` — registers pillow-heif's
         opener on first use, and refuses a HEIC/HEIF/AVIF this process has
         no decoder for with a message naming the missing package.
      2. Open with PIL and apply EXIF orientation correction.
         Phone cameras embed orientation metadata; without this step a portrait
         photo may load sideways, producing wrong CV scores. For HEIC/HEIF and
         AVIF the container's rotation is applied exactly once (pillow-heif
         applies it and resets the EXIF tag; Pillow's AVIF plugin reports it
         AS the EXIF tag) — see ``common.documents.loaders``.
      3. Convert the PIL RGB array to OpenCV BGR format.
      4. Fall back to direct cv2.imdecode() if PIL fails on a JPEG or PNG —
         never for HEIC/HEIF/AVIF (OpenCV cannot read them), and never for an
         image over Pillow's decompression-bomb limit (cv2 has no such guard).

    Magic-byte validation happens in common.documents.detect before this is
    reached, so there is no format check here.

    Args:
        raw: Raw JPEG, PNG, HEIC/HEIF or AVIF file bytes.

    Returns:
        BGR numpy array (H×W×3).

    Raises:
        UnsupportedDocumentError: No decoder for the format, a HEIC/HEIF/AVIF
            PIL cannot decode, or a decompression bomb (both callers turn it
            into a 400).
        HTTPException(400): If a JPEG/PNG fails PIL and cv2 alike.
    """
    import cv2

    ensure_image_support(raw)
    fmt = image_format(raw)
    logger.debug("_decode_image_bgr: decoding %d bytes (format=%s)", len(raw), fmt)

    try:
        # PIL handles EXIF orientation (cv2 does not)
        pil_img = Image.open(io.BytesIO(raw))
        pil_img = ImageOps.exif_transpose(pil_img)  # rotate to match camera orientation
        rgb = np.array(pil_img.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        logger.debug(
            "_decode_image_bgr: PIL decode + EXIF correction succeeded shape=%s", bgr.shape
        )
    except Image.DecompressionBombError as exc:
        # Over 2 × Image.MAX_IMAGE_PIXELS. Handing it to cv2 would decode the
        # bomb anyway — refuse it here instead.
        logger.warning("_decode_image_bgr: refused a decompression bomb: %s", exc)
        raise UnsupportedDocumentError(f"Image is too large to decode: {exc}") from exc
    except Exception as exc:
        if fmt in _NO_CV2_FALLBACK:
            logger.warning("_decode_image_bgr: PIL could not decode %s: %s", fmt, exc)
            raise UnsupportedDocumentError(f"Could not decode {fmt} image: {exc}") from exc
        # PIL failed; fall back to cv2 (no EXIF correction)
        logger.warning(
            "_decode_image_bgr: PIL EXIF correction failed (%s), falling back to cv2", exc
        )
        nparr = np.frombuffer(raw, np.uint8)
        bgr = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

    if bgr is None:
        logger.error("_decode_image_bgr: failed to decode image from %d bytes", len(raw))
        raise HTTPException(status_code=400, detail="Failed to decode image.")

    logger.debug("_decode_image_bgr: returning image shape=%s", bgr.shape)
    return bgr


def _image_size(raw: bytes) -> tuple[int, int]:
    """An image's (width, height) AFTER EXIF rotation, from its header only —
    the same frame :func:`_decode_image_bgr` decodes it into.

    The one swap serves every format: a HEIC/HEIF opens with the
    container's rotation already in its size and the EXIF tag reset to 1
    (pillow-heif), while an AVIF opens at its stored size with that rotation
    reported AS the EXIF tag (Pillow). ``unit-tests/classifier/
    test_image_formats.py`` pins both against the decoder."""
    from PIL import Image

    # imported here: at module level it would close an import cycle (documents.decoding ->
    # api.references)
    from api import references as api_references

    try:
        ensure_image_support(raw)
    except UnsupportedDocumentError as exc:
        raise api_references._bad(f"Could not read the image: {exc}")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
            orientation = img.getexif().get(0x0112)
    except Exception as exc:  # PIL raises a zoo of exception types
        raise api_references._bad(f"Could not read the image: {exc}")
    if orientation in (5, 6, 7, 8):  # the transposing orientations
        width, height = height, width
    return int(width), int(height)
