"""Tests for common.vision.codec — an image as base64 JPEG, PNG or JPEG bytes.

Each encoder's output decodes back to an image of the same size (PNG exactly), a JPEG's quality
is the one asked for, and a failed encode raises what the caller asked for. OpenCV is the
``vision`` extra (and in the dev group), so these skip only where it is not installed.
"""

from __future__ import annotations

import base64

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from common.vision import codec  # noqa: E402


@pytest.fixture
def image():
    rng = np.random.default_rng(7)
    return rng.integers(0, 256, size=(40, 60, 3), dtype=np.uint8)


def _decode(data: bytes):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def test_encode_image_to_base64_is_a_jpeg_of_the_same_size(image):
    text = codec.encode_image_to_base64(image)
    assert isinstance(text, str)
    raw = base64.b64decode(text)
    assert raw[:3] == b"\xff\xd8\xff"
    assert _decode(raw).shape == image.shape


def test_encode_image_to_base64_is_opencvs_default_jpeg(image):
    _, buf = cv2.imencode(".jpg", image)
    assert codec.encode_image_to_base64(image) == base64.b64encode(buf).decode("utf-8")


def test_encode_png_is_lossless(image):
    data = codec.encode_png(image)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert np.array_equal(_decode(data), image)


def test_encode_jpeg_takes_its_quality(image):
    low, high = codec.encode_jpeg(image, 10), codec.encode_jpeg(image, 95)
    assert low[:3] == high[:3] == b"\xff\xd8\xff"
    assert len(low) < len(high)
    _, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    assert codec.encode_jpeg(image, 90) == buf.tobytes()


class _Refused(Exception):
    pass


def test_a_failed_encode_raises_what_the_caller_asked_for(monkeypatch):
    monkeypatch.setattr(cv2, "imencode", lambda *a, **k: (False, None))
    with pytest.raises(_Refused, match="^no page image$"):
        codec.encode_png(object(), error=_Refused, message="no page image")
    with pytest.raises(ValueError, match="^could not encode the image as PNG$"):
        codec.encode_png(object())
    with pytest.raises(ValueError, match="^no reference image$"):
        codec.encode_jpeg(object(), 90, message="no reference image")
    with pytest.raises(ValueError, match="^could not encode the image as JPEG$"):
        codec.encode_jpeg(object(), 90)
