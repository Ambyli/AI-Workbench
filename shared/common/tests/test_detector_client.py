"""Tests for common.detector.client: detect_page against a scripted ``ai/detector`` (an httpx
MockTransport) — the label chunks, the score floor, the rescale, the stats, every failure as a
DetectorUnavailable sentence — and url_host / DetectorStats.as_dict."""

from __future__ import annotations

import asyncio
import json

import httpx
import numpy as np
import pytest

from common import detector
from common.detector import client
from common.vision import PageGeometry

URL = "http://detector:8000"


def _geometry(scale: float = 0.5) -> PageGeometry:
    return PageGeometry(page=3, width=2000, height=1000, working_scale=scale)


def _image():
    return np.zeros((500, 1000, 3), dtype=np.uint8)


def _run(handler, labels, *, max_labels=2, min_score=0.25, stats=None, geometry=None):
    return asyncio.run(client.detect_page(
        URL, _image(), labels, geometry or _geometry(), min_score=min_score, timeout_s=5,
        max_labels_per_call=max_labels, stats=stats, transport=httpx.MockTransport(handler),
    ))


def test_labels_are_chunked_floored_and_rescaled():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((str(request.url), body["labels"], body["threshold"], body["image"]["type"]))
        by_label = {label: [{"box": [10, 20, 30, 40], "score": 0.9},
                            {"box": [1, 2, 3, 4], "score": 0.1},
                            {"box": [1, 2, 3], "score": 0.99}] for label in body["labels"]}
        return httpx.Response(200, json={"by_label": by_label, "model": "owl", "device": "cuda",
                                         "elapsed_ms": 12.34})

    stats = client.DetectorStats()
    found = _run(handler, ["a", "b", "c"], stats=stats)
    assert [s[1] for s in seen] == [["a", "b"], ["c"]]
    assert {s[0] for s in seen} == {URL + "/detect"} and {s[2] for s in seen} == {0.25}
    assert list(found) == ["a", "b", "c"]
    region = found["a"][0]
    assert len(found["a"]) == 1
    assert (region.page, region.kind, region.source, region.label) == (3, "box", "detector", "a")
    assert [tuple(p) for p in region.points] == [(20.0, 40.0), (60.0, 80.0)]  # working px / 0.5
    assert region.attrs == {"detector_score": 0.9}
    assert (stats.calls, stats.labels, stats.detections, stats.model, stats.device) == (2, 3, 3, "owl", "cuda")
    assert stats.as_dict(URL)["elapsed_ms"] == 24.7


def test_no_labels_is_no_call():
    def handler(request):  # pragma: no cover - must not be called
        raise AssertionError("called")

    assert _run(handler, []) == {}


def test_an_error_status_names_the_host_and_the_detail():
    def handler(request):
        return httpx.Response(503, json={"detail": "model loading"})

    with pytest.raises(client.DetectorUnavailable) as exc:
        _run(handler, ["a"])
    assert str(exc.value) == ('The detector at detector:8000 answered 503 (model loading) — '
                              'no source="detector" regions were produced for this job.')


def test_an_unreachable_detector_and_a_garbled_body_are_unavailable():
    def refused(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(client.DetectorUnavailable, match="could not be reached"):
        _run(refused, ["a"])

    def garbled(request):
        return httpx.Response(200, content=b"not json")

    with pytest.raises(client.DetectorUnavailable, match="returned an unusable response"):
        _run(garbled, ["a"])


def test_url_host_and_the_stats_block():
    assert client.url_host("http://detector:8000/x") == "detector:8000"
    assert client.url_host("detector") == "detector"
    assert client.url_host("") is None and client.url_host(None) is None
    block = client.DetectorStats(calls=1, errors=["x"]).as_dict("http://d:1")
    assert block == {"url_host": "d:1", "model": None, "device": None, "calls": 1, "labels": 0,
                     "detections": 0, "elapsed_ms": 0.0, "errors": ["x"]}


def test_url_host_drops_credentials():
    # url_host reaches every DetectorUnavailable sentence and DetectorStats.as_dict, so a
    # user:password@ in the URL is never reported — with or without a scheme, an IPv6 host
    # or an unencoded @ in the password.
    assert client.url_host("http://user:secret@detector:8000/x") == "detector:8000"
    assert client.url_host("http://user@detector:8000") == "detector:8000"
    assert client.url_host("user:secret@detector:8000") == "detector:8000"
    assert client.url_host("http://u:p@[::1]:8000/x") == "[::1]:8000"
    assert client.url_host("http://u:p@ss@detector:8000") == "detector:8000"
    block = client.DetectorStats().as_dict("http://user:secret@detector:8000")
    assert block["url_host"] == "detector:8000"


def test_credentials_go_as_basic_auth_never_in_the_logged_url(caplog):
    # httpx logs every request's URL at INFO: a user:password@ in the detector URL is sent as
    # the Authorization header httpx would build from it, and the URL it logs carries none.
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"by_label": {"a": []}})

    caplog.set_level("INFO", logger="httpx")
    asyncio.run(client.detect_page(
        "http://user:secret@detector:8000", _image(), ["a"], _geometry(), min_score=0.25,
        timeout_s=5, max_labels_per_call=2, transport=httpx.MockTransport(handler),
    ))
    # base64 of "user:secret", the header httpx sends for the URL's own userinfo.
    assert seen == [("http://detector:8000/detect", "Basic dXNlcjpzZWNyZXQ=")]
    assert "secret" not in caplog.text and "detector:8000/detect" in caplog.text


def test_url_host_changes_nothing_but_credentials():
    # An @ in a path or query is not userinfo: a URL without credentials reports as it always
    # did, and one with credentials loses only them.
    assert client.url_host("detector/a@b") == "detector/a@b"
    assert client.url_host("http://detector:8000/x@y?u=a@b#c@d") == "detector:8000"
    assert client.url_host("u:p@h?x=a@b") == "h?x=a@b"


def test_the_package_exports_the_same_objects():
    assert detector.detect_page is client.detect_page
    assert detector.DetectorStats is client.DetectorStats
    assert detector.DetectorUnavailable is client.DetectorUnavailable
    assert detector.url_host is client.url_host
