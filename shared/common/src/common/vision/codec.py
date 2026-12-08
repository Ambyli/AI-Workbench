"""common.vision.codec — an image as bytes for a model message or an upload.

The other half of drawing regions: the page image a vision model, a detector or a stored
example is sent, encoded once.

    encode_image_to_base64(image)   a BGR array as base64 JPEG text (OpenCV's default
                                    quality) — the payload of a chat message's data-URL
                                    image part
    encode_png(working_image, ...)  a BGR array as PNG bytes (lossless: JPEG ringing around
                                    a thin object moves a detector's borderline score)
    encode_jpeg(image_bgr, quality, ...)
                                    a BGR array as JPEG bytes at ``quality``

A failed encode (OpenCV refuses only an empty array) raises: ``encode_png`` the ``error``
class it is given with ``message``, ``encode_jpeg`` a ``ValueError`` with ``message`` — each
caller words its own failure. OpenCV (``cv2``) is imported at call time: the ``vision`` extra
(``opencv-python-headless``; the classifier lists the same package itself); this module logs
through its own logger. Used by ``classifier`` (the scoring and box-loop images, the detector upload, a
reference's stored images).
"""

from __future__ import annotations

import base64
import logging
from typing import Any

__all__ = ["encode_image_to_base64", "encode_jpeg", "encode_png"]

logger = logging.getLogger(__name__)


def encode_image_to_base64(image) -> str:
    """JPEG-encode a BGR numpy array and return a base64 string.

    The image is re-encoded as JPEG (lossy but compact) before being embedded
    in the LLM prompt.  This keeps the prompt size manageable for large images.

    Args:
        image: BGR numpy array, already resized to ≤1000px on the long side.

    Returns:
        Base64-encoded JPEG string suitable for a data URI.
    """
    import cv2

    logger.debug("encode_image_to_base64: image shape=%s", image.shape)
    _, buf = cv2.imencode(".jpg", image)
    result = base64.b64encode(buf).decode("utf-8")
    logger.debug("encode_image_to_base64: returning base64[%d chars]", len(result))
    return result


def encode_png(
    working_image,
    *,
    error: type[Exception] = ValueError,
    message: str = "could not encode the image as PNG",
) -> bytes:
    """Working BGR page image → PNG bytes.

    PNG, not JPEG: the image is already ≤1000 px so the size difference is
    small, and JPEG ringing around a thin object is exactly the artefact that
    moves a borderline detection score.
    """
    import cv2

    ok, buffer = cv2.imencode(".png", working_image)
    if not ok:
        raise error(message)
    return buffer.tobytes()


def encode_jpeg(
    image_bgr: Any, quality: int, *, message: str = "could not encode the image as JPEG"
) -> bytes:
    """A BGR array as JPEG bytes."""
    import cv2

    ok, buf = cv2.imencode(".jpg", image_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:  # pragma: no cover - cv2 only fails on an empty array
        raise ValueError(message)
    return buf.tobytes()
