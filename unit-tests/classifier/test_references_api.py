"""POST /references and the rest of the routes, end to end, with a scripted model.

Same harness as test_classifier_endpoint.py: the app runs in-process through
FastAPI's TestClient with its real worker pool, Postgres queue, artifact store
and reference store (all on the session temp directory conftest.py sets up),
and the vision model is replaced at the transport (``inference.transport._send``) so
the process-wide call limit stays in play. The fake model answers by the kind
of call — scoring (a rating, a typed hits / label / value answer, a fast
readout), box ask, verify, describe — read off the prompt.

What is pinned here (ZT-603 phase 7a — record schema 2):

  * the lifecycle — 202 pending, the creation job, ready, the record and the
    files (page, working copy, one composite per criterion the model
    answers); the record's entry keys in order, ``expected`` written from the
    observed answer (the answer key per type), ``observed`` = the creation
    run's WHOLE result for the page (its unit entry, ``method``, ``job_id``);
  * every answer type and mode stored whole and run AS SENT — a rating, a hits
    count, a yesno, a choice, a value and a fast rating (its readout's service
    sentence kept in ``observed`` only, ``expected.reason`` null) — with the box
    loop forced on what can locate (a presence rating, a yesno, a value) and
    on nothing else (hits, choice); ``criteria_summary`` showing each type's
    expected answer;
  * supplied regions — ``[]`` is the whole page, grid → px, a caller's region
    drawn ``manual`` — never skip the criterion (its answer is observed), only
    the box loop; a PDF page;
  * the refusals at submit — .txt, a page that is not there, a region off
    the page, ``breakdown`` (gone: an unknown key), a regions key naming no
    criterion, the count cap;
  * the description — generated only when none was sent;
  * ``from_job`` — 404 / 409 / 410 (a result that records no request
    included), the job's whole result for the item and its accepted regions
    (no model call when both are there), PATCH after it;
  * the fast box loop (``options.boxes.mode: "fast"``, ZT-603 phase 4 B9) —
    ``POST /references`` locates with it on a fast-capable model (and refuses it
    on one without a fast block), and ``from_job`` copies its accepted regions as
    a reasoned loop's, with no warning;
  * criterion keys — unique (case-folded) within a reference, a ``from_job``
    inheriting the job's keys (and refusing a repeated one unless
    ``criteria`` is sent), ``key`` in the summary;
  * PATCH — metadata; ``criteria_keys`` (set, clear, refusals, nothing else in
    the record touched); ``answers`` per type (a rating's decimal score, a hits
    count, a label by its key in the criterion's spelling, a value parsed as its
    format, null = not on the page; the verdict derived under the criterion's
    own pass block, none for a choice without pass.labels; ``source: caller``;
    null clears it — unusable), every refusal (a verdict, no / two answer
    fields, another type's field, a label it lacks, a value that does not
    parse, out of range, an unknown name, an unknown key), nothing written by a
    refused patch; ``regions`` px / grid / ``[]`` drawing the composite again
    and rewriting ``regions.json``; ready references only; DELETE (409 while a
    live job uses it, ``?force=true``), the list filters, the files route's name
    grammar;
  * the rating guide's fit rule (phase 7a) — a stored hits / label / value
    example never reaches a rating's plan, ``auto`` pool or catalogue;
  * failure — nothing answered → ``failed``; a pending reference whose job is
    gone is reconciled to ``failed``;
  * retention — after the sweeper runs with a TTL of 0 the creation job is
    gone, and the reference is not.

Run with::

    UV_LINK_MODE=copy uv run pytest unit-tests/classifier/test_references_api.py -q
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import pathlib
import re
import time

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

import config

HERE = pathlib.Path(__file__).resolve().parent
DOCS = HERE / "documents"

HOUSE = "has a house"
SHARP = "sharpness"
GOOD_BOX = [100, 200, 300, 400]
# A confident fast rating readout: digit 9 (score 10) and enough listed tokens that the
# unseen-mass bound stays under any entry's cap.
CONFIDENT = {"9": 0.90, "8": 0.04, "7": 0.02, "5": 0.01, "1": 0.01,
             **{f"x{i}": 1e-6 for i in range(30)}}
_LISTED = re.compile(r'^  - "(.*?)"', re.MULTILINE)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client(need_postgres):
    import main

    with TestClient(main.app) as c:
        yield c


def _readout(top: dict[str, float]) -> dict:
    """A one-token completion with its alternatives (``{token: p}``)."""
    token = max(top, key=top.get)
    entry = {"token": token, "logprob": math.log(top[token]),
             "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
    return {"choices": [{"message": {"content": token}, "finish_reason": "length",
                         "logprobs": {"content": [entry]}}]}


class FakeModel:
    """A scripted vision model, answering by call kind; records every call."""

    def __init__(self, scores=None, *, describe="A grey test card with nothing on it.",
                 bbox=GOOD_BOX, verify=9, fail_scoring=False):
        self.scores = dict(scores or {})
        self.describe = describe
        self.bbox = bbox
        self.verify = verify
        self.fail_scoring = fail_scoring
        # A typed (hits / label / value) reasoned answer's JSON body, by criterion name;
        # unset: 3 hits, the first listed label, the value "0042-1777-3".
        self.typed: dict[str, dict] = {}
        # A fast rating readout's tokens.
        self.top = dict(CONFIDENT)
        # A fast verify's one-digit readout of the crop (options.boxes.mode fast):
        # its top tokens, digit 8 = score 9.
        self.readout = {"8": 0.95, "7": 0.05}
        self.calls: list[tuple[str, dict]] = []

    @staticmethod
    def kind_of(prompt: dict) -> str:
        system = prompt["messages"][0]["content"]
        if "catalogue descriptions" in system:
            return "describe"
        if "You locate features" in system:
            return "bbox"
        if "image crop" in system:
            return "verify"
        return "score"

    @staticmethod
    def is_readout(prompt: dict) -> bool:
        return prompt.get("logprobs") is True and "response_format" not in prompt

    def kinds(self) -> list[str]:
        return [k for k, _ in self.calls]

    def readouts(self) -> list[dict]:
        return [p for k, p in self.calls if k == "score" and self.is_readout(p)]

    @staticmethod
    def user_text(prompt: dict) -> str:
        content = prompt["messages"][1]["content"]
        if isinstance(content, str):
            return content
        return next(p["text"] for p in content if p["type"] == "text")

    def scored(self) -> list[str]:
        """The criterion names the scoring calls were about, in order."""
        out = []
        for kind, prompt in self.calls:
            if kind == "score":
                out.append(self.user_text(prompt).split("CRITERION: ", 1)[1].split("\n", 1)[0])
        return out

    async def __call__(self, prompt):
        kind = self.kind_of(prompt)
        self.calls.append((kind, prompt))
        if kind == "describe":
            if self.describe is None:
                raise httpx.ConnectError("describe is down")
            body = {"description": self.describe}
        elif kind == "bbox":
            body = {"bbox": self.bbox, "confidence": 90, "reason": "a house"}
        elif kind == "verify" and prompt.get("logprobs"):
            # The fast verify: one token, read from its probabilities.
            return _readout(self.readout)
        elif kind == "verify":
            body = {"score": self.verify, "reason": "a house"}
        elif self.is_readout(prompt):
            return _readout(self.top)                       # a fast rating readout
        else:
            if self.fail_scoring:
                raise httpx.ConnectError("model down")
            name = self.scored()[-1]
            text = self.user_text(prompt)
            if '"count": 0' in text:
                body = self.typed.get(name) or {"count": 3, "confidence": 80, "reason": "counted 3"}
            elif '"answer": "..."' in text:
                body = self.typed.get(name) or {"answer": _LISTED.search(text).group(1),
                                                "confidence": 80, "reason": "read it"}
            elif '"value": "..."' in text:
                body = self.typed.get(name) or {"value": "0042-1777-3", "confidence": 80,
                                                "reason": "printed top right"}
            else:
                score = self.scores.get(name, 9)
                body = {"score": score, "verdict": "PASS", "confidence": 80,
                        "reason": f"model says {score}"}
        return {"choices": [{"message": {"content": json.dumps(body)}}]}


def _patch_model(monkeypatch) -> FakeModel:
    from inference import transport
    from llm import boxes as llm_boxes

    fake = FakeModel()
    monkeypatch.setattr(transport, "_send", fake)
    # One ask + one verify per attempt: the refine pass and the grid are
    # covered by test_llm_boxes.py and only add calls here.
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    return fake


@pytest.fixture
def model(monkeypatch):
    return _patch_model(monkeypatch)


def _png(width=400, height=300, value=180) -> bytes:
    import cv2

    return cv2.imencode(".png", np.full((height, width, 3), value, dtype=np.uint8))[1].tobytes()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _doc(raw: bytes | None = None, filename="house.png") -> dict:
    return {"type": "base64", "data": _b64(raw or _png()), "filename": filename}


def _house(**options) -> dict:
    return {"name": HOUSE, "type": "llm", "options": {"hint": "presence", **options}}


def _wait_job(client, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job.get("phase") in ("completed", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish: {job}")


def _wait_ref(client, reference_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ref = client.get(f"/references/{reference_id}").json()
        if ref.get("status") in ("ready", "failed"):
            return ref
        time.sleep(0.05)
    raise AssertionError(f"reference {reference_id} did not finish: {ref}")


def _create(client, body: dict, *, expect="ready") -> dict:
    r = client.post("/references", json=body)
    assert r.status_code == 202, r.text
    accepted = r.json()
    assert accepted["status"] == "pending" and accepted["reference_id"].startswith("r")
    ref = _wait_ref(client, accepted["reference_id"])
    assert ref["status"] == expect, ref
    assert ref["job_id"] == accepted["job_id"]
    return ref


def _assess(client, criteria, document=None) -> dict:
    r = client.post("/assess", json={"document": document or _doc(), "criteria": criteria})
    assert r.status_code == 202, r.text
    job = _wait_job(client, r.json()["job_id"])
    assert job["phase"] == "completed", job
    return job


def _run(coro):
    return asyncio.run(coro)


def _page_result(job: dict, name: str, item: int = 0) -> dict:
    """What a reference keeps as ``observed`` from ``job`` (an /assess job, or a creation job —
    its run is the result's ``pipeline``): its unit entry for ``item`` as the result has it,
    after the job's id and the answering method."""
    result = job["result"].get("pipeline") or job["result"]
    entry = result["assessment"]["per_criterion_scores"][name]
    unit = next(u for u in entry["items"] if u["item"] == item)
    return {"job_id": job["job_id"], "method": entry["method"], **unit}


def _invalid(name: str, instance) -> list[str]:
    """Every way ``instance`` fails ``$defs.<name>`` of classifier.schemas.json — the record and
    its summaries are hand-written and closed, and only these Postgres-backed tests see real
    ones (test_api_schemas.py validates the routes that need no database)."""
    from common.apidocs import schemas

    defs = schemas.load_schemas(HERE.parents[1] / "ai" / "classifier" / "classifier.schemas.json").defs
    return schemas.validate(schemas.standalone({"$ref": f"#/$defs/{name}"}, defs), instance)


# The record's entry keys, in order (references.finalize.merge; record schema 2).
ENTRY_KEYS = ["input", "slug", "guides", "composite", "regions", "region_source", "expected",
              "observed", "usable"]
EXPECTED_KEYS = ["answer", "verdict", "score", "reason", "reason_source", "source"]


# ---------------------------------------------------------------------------
# The lifecycle
# ---------------------------------------------------------------------------


def test_lifecycle_pending_then_ready_with_record_and_files(client, model):
    ref = _create(client, {
        "document": _doc(),
        "criteria": [_house(), {"name": SHARP, "type": "cv"}],
        "title": "A house",
        "tags": ["Houses", " exterior ", "houses"],
    })
    assert ref["title"] == "A house"
    assert ref["tags"] == ["houses", "exterior"]  # lowercased, stripped, de-duplicated
    assert ref["source"] == {"kind": "document", "job_id": None, "item": None}

    record = ref["record"]
    assert record["schema"] == 2
    house = record["criteria"][HOUSE]
    assert list(house) == ENTRY_KEYS
    assert house["expected"] == {
        "answer": {"type": "rating", "score": 9}, "verdict": "PASS", "score": 9,
        "reason": "model says 9", "reason_source": "model", "source": "pipeline",
    }
    assert list(house["expected"]) == EXPECTED_KEYS
    assert house["guides"] is True and house["region_source"] == "pipeline"
    assert house["usable"] is True
    (region,) = house["regions"]
    # 0-1000 grid on a 400×300 page: [100, 200, 300, 400] → x 40-120, y 60-120.
    assert region["points"] == [[40.0, 60.0], [120.0, 120.0]]
    assert region["source"] == "llm" and region["page"] == 0
    # The cv criterion is stored (it is inherited) but is no example: the model does not answer it.
    sharp = record["criteria"][SHARP]
    assert sharp["guides"] is False and sharp["composite"] is None and sharp["usable"] is False
    assert sharp["observed"]["method"] == "cv"
    # A cv reason is the service's: kept in observed, never the answer key's.
    assert sharp["expected"]["reason"] is None and sharp["expected"]["reason_source"] is None
    assert sharp["observed"]["reason"]

    # observed is the creation run's WHOLE result for the page — its unit entry for item 0, the
    # answering method and the job — never edited (detail.unit kept for a corrected formula).
    job = _wait_job(client, ref["job_id"])
    assert house["observed"] == _page_result(job, HOUSE)
    assert sharp["observed"] == _page_result(job, SHARP)
    assert house["observed"]["detail"]["unit"]["type"] == "rating"
    assert house["observed"]["detail"]["unit"]["point"] == 9
    assert "distribution" in sharp["observed"]["detail"]["unit"]
    assert record["page"]["kind"] == "image" and record["page"]["geometry"]["width"] == 400

    names = {f["name"] for f in ref["files"]}
    assert names == {"page.jpg", "working.jpg", "regions.json", "record.json", house["composite"]}
    composite = client.get(f"/references/{ref['reference_id']}/files/{house['composite']}")
    assert composite.status_code == 200 and composite.headers["content-type"] == "image/jpeg"
    assert composite.content[:3] == b"\xff\xd8\xff"
    stored = client.get(f"/references/{ref['reference_id']}/files/record.json").json()
    assert stored == record

    # The creation job is an ordinary job with its own artifacts, typed "reference".
    assert job["phase"] == "completed"
    assert job["metadata"]["type"] == "reference"
    assert job["metadata"]["reference_id"] == ref["reference_id"]
    assert job["result"]["reference_id"] == ref["reference_id"]
    assert job["result"]["pipeline"]["schema_version"] == 3
    assert job["result"]["criteria"][HOUSE]["expected"] == house["expected"]
    # The loop was forced on for the presence criterion (no regions supplied): every
    # default, the object an unset options.boxes becomes.
    run = {c["name"]: c for c in job["result"]["pipeline"]["request"]["criteria"]}
    assert run[HOUSE]["options"]["boxes"] == {
        "mode": None, "max_attempts": None, "refine": None, "verify_partial": None,
        "verify_min_span": None}
    assert model.kinds().count("bbox") == 1 and model.kinds().count("verify") == 1
    assert _invalid("reference_full", ref) == []
    assert _invalid("reference_result", job["result"]) == []


def test_the_assess_result_records_its_criteria(client, model):
    job = _assess(client, [_house(), {"name": "after", "type": "llm", "depends_on": HOUSE,
                                      "weight": 2.5}])
    criteria = job["result"]["request"]["criteria"]
    assert [c["name"] for c in criteria] == [HOUSE, "after"]
    assert criteria[1]["depends_on"] == HOUSE and criteria[1]["weight"] == 2.5
    # The assess job's metadata is what it always was, plus the progress
    # snapshot the queue's gauge keeps there.
    assert set(job["metadata"]) == {"type", "request_id", "progress"}


METER = "the account number"
COUNT = "solar panels"
YESNO = "has a meter"
KIND = "document kind"
FAST = "has a roof"
CHOICE = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit"],
          "pass": {"labels": ["utility bill"]}}


def _every_type() -> list[dict]:
    """One criterion per answer type, plus a fast rating — all of which POST accepts."""
    return [
        _house(),
        {"name": COUNT, "options": {"answer": {"type": "hits"}}},
        {"name": YESNO, "options": {"answer": {"type": "label", "kind": "yesno"}}},
        {"name": KIND, "options": {"answer": CHOICE}},
        {"name": METER, "options": {"answer": {"type": "value", "format": "text"}}},
        {"name": FAST, "options": {"hint": "presence", "model": "qwen3.8-solo", "mode": "fast"}},
    ]


def test_every_answer_type_and_mode_is_stored_whole_and_run_as_sent(client, model):
    """§ 4: POST takes every criterion /assess takes; the creation job runs each AS SENT (the
    fast one fast) and forces the box loop on what can locate — the presence rating, the yesno,
    the value — and on nothing else. § 3: each expected answer in its type's own fields, the
    readout's service sentence left in observed."""
    model.typed[KIND] = {"answer": "utility bill", "confidence": 80, "reason": "a bill"}
    ref = _create(client, {"document": _doc(), "criteria": _every_type(), "description": "x"})
    entries = ref["record"]["criteria"]
    job = _wait_job(client, ref["job_id"])

    run = {c["name"]: c["options"] for c in job["result"]["pipeline"]["request"]["criteria"]}
    assert run[FAST]["mode"] == "fast" and run[FAST]["model"] == "qwen3.8-solo"
    assert {n for n, o in run.items() if o.get("boxes") is not None} == {HOUSE, YESNO, METER, FAST}
    assert len(model.readouts()) == 1                       # the fast criterion's readout

    expected = {name: e["expected"] for name, e in entries.items()}
    assert expected[COUNT] == {"answer": {"type": "hits", "count": 3, "censored": False},
                               "verdict": "PASS", "score": 10, "reason": "counted 3",
                               "reason_source": "model", "source": "pipeline"}
    assert expected[YESNO]["answer"] == {"type": "label", "kind": "yesno", "label": "yes"}
    assert (expected[YESNO]["verdict"], expected[YESNO]["score"]) == ("PASS", 10)
    assert expected[KIND]["answer"] == {"type": "label", "kind": "choice", "label": "utility bill"}
    assert expected[KIND]["reason"] == "a bill"
    assert expected[METER] == {
        "answer": {"type": "value", "format": "text", "value": "0042-1777-3", "found": True},
        "verdict": "PASS", "score": 10, "reason": "printed top right", "reason_source": "model",
        "source": "pipeline"}
    # The fast rating: its answer is an example like any other, its service sentence is not.
    assert expected[FAST] == {"answer": {"type": "rating", "score": 10}, "verdict": "PASS",
                              "score": 10, "reason": None, "reason_source": None,
                              "source": "pipeline"}
    assert entries[FAST]["observed"]["reason"].startswith("Fast readout")
    assert entries[FAST]["observed"]["detail"]["mode"] == "fast"
    assert entries[FAST]["input"]["options"]["mode"] == "fast"   # stored as sent

    for name, entry in entries.items():
        assert list(entry) == ENTRY_KEYS
        assert entry["observed"] == _page_result(job, name)
        assert entry["guides"] is True and entry["usable"] is True and entry["composite"]
        assert entry["composite"] in {f["name"] for f in ref["files"]}
    # The located ones: the rating, the yesno answered yes, the value found, the fast rating.
    assert {n for n, e in entries.items() if e["region_source"] == "pipeline"} == {
        HOUSE, YESNO, METER, FAST}

    # The summary shows each type's expected answer.
    summary = {row["name"]: row for row in ref["criteria"]}
    assert list(summary[COUNT]) == ["name", "key", "type", "guides", "usable", "answer", "verdict",
                                    "score", "region_source"]
    assert summary[COUNT]["answer"] == {"type": "hits", "count": 3, "censored": False}
    assert summary[METER]["answer"]["value"] == "0042-1777-3"
    assert summary[HOUSE]["answer"] == {"type": "rating", "score": 9}
    assert _invalid("reference_full", ref) == []
    assert _invalid("reference_result", job["result"]) == []
    listed = client.get("/references", params={"limit": 200}).json()["references"]
    (row,) = [r for r in listed if r["reference_id"] == ref["reference_id"]]
    assert _invalid("reference_summary", row) == []


def test_supplied_regions_never_skip_the_answer_only_the_box_loop(client, model):
    """With no answer key on POST, a criterion with supplied regions still runs (its answer is
    observed) — without the box loop, its regions being given."""
    ref = _create(client, {
        "document": _doc(),
        "criteria": [_house(), {"name": "a roof", "type": "llm",
                                "options": {"hint": "presence"}}],
        "regions": {HOUSE: [{"box": [10, 20, 110, 120]}], "a roof": []},
        "description": "given",
    })
    assert model.kinds() == ["score", "score"]
    house = ref["record"]["criteria"][HOUSE]
    assert house["region_source"] == "caller" and house["expected"]["score"] == 9
    (region,) = house["regions"]
    assert region["source"] == "manual" and region["points"] == [[10.0, 20.0], [110.0, 120.0]]
    roof = ref["record"]["criteria"]["a roof"]
    assert roof["region_source"] == "whole_page" and roof["usable"] is True
    job = _wait_job(client, ref["job_id"])
    run = {c["name"]: c["options"] for c in job["result"]["pipeline"]["request"]["criteria"]}
    assert run[HOUSE]["boxes"] is None and run["a roof"]["boxes"] is None


def test_grid_regions_are_converted_to_page_pixels(client, model):
    ref = _create(client, {
        "document": _doc(_png(400, 300)),
        "criteria": [_house()],
        "regions": {HOUSE: [{"box": [100, 100, 500, 500]},
                            {"polygon": [[0, 0], [1000, 0], [1000, 1000]]}]},
        "region_units": "grid",
        "description": "given",
    })
    box, poly = ref["record"]["criteria"][HOUSE]["regions"]
    assert box["points"] == [[40.0, 30.0], [200.0, 150.0]]
    assert poly["kind"] == "polygon" and poly["points"] == [[0.0, 0.0], [400.0, 0.0], [400.0, 300.0]]


def test_a_pdf_page_is_one_reference(client, model):
    raw = (DOCS / "invoice_two_page.pdf").read_bytes()
    ref = _create(client, {
        "document": {"type": "base64", "data": _b64(raw), "filename": "two.pdf"},
        "page": 1,
        "criteria": [{"name": "Net 30", "type": "text"}],
        "description": "given",
    })
    page = ref["record"]["page"]
    assert page["kind"] == "pdf" and page["page"] == 1
    assert page["geometry"]["pdf_points"] is not None
    # A text criterion is stored, located by its own path, but guides nothing.
    entry = ref["record"]["criteria"]["Net 30"]
    assert entry["guides"] is False and entry["observed"]["method"] == "text"
    assert entry["expected"]["answer"]["type"] == "hits"
    # The page that was not asked for is a 400.
    r = client.post("/references", json={
        "document": {"type": "base64", "data": _b64(raw)}, "page": 2,
        "criteria": [{"name": "Net 30", "type": "text"}],
    })
    assert r.status_code == 400 and "page 2 is not in" in r.json()["detail"]


def test_multipart_is_the_same_request(client, model):
    model.scores[HOUSE] = 8
    r = client.post(
        "/references",
        files={"file": ("house.png", _png(), "image/png")},
        data={
            "criteria": json.dumps([_house()]),
            "regions": json.dumps({HOUSE: []}),
            "tags": ["one", "two"],
            "description": "given",
        },
    )
    assert r.status_code == 202, r.text
    ref = _wait_ref(client, r.json()["reference_id"])
    assert ref["status"] == "ready" and ref["tags"] == ["one", "two"]
    assert ref["record"]["criteria"][HOUSE]["expected"]["score"] == 8
    assert model.kinds() == ["score"]
    r = client.post("/references", files={"file": ("house.png", _png(), "image/png")},
                    data={"criteria": json.dumps([_house()]),
                          "breakdown": json.dumps({HOUSE: {"score": 8}})})
    assert r.status_code == 400 and "Unknown form field(s) ['breakdown']" in r.json()["detail"]


# ---------------------------------------------------------------------------
# Refusals at submit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("body, needle", [
    ({"document": {"type": "text", "data": "just words"}, "criteria": [_house()]},
     "has no page image"),
    ({"document": _doc(), "criteria": [_house()],
      "regions": {HOUSE: [{"box": [10, 10, 500, 100]}]}},
     "falls outside the 400×300 page"),
    ({"document": _doc(), "criteria": [_house()],
      "regions": {HOUSE: [{"box": [10, 10, 1200, 100]}]}, "region_units": "grid"},
     "grid coordinates run 0-1000"),
    # The answer key is gone from POST (PATCH answers sets one).
    ({"document": _doc(), "criteria": [_house()],
      "breakdown": {HOUSE: {"score": 3, "verdict": "PASS"}}},
     "breakdown: Extra inputs are not permitted"),
    ({"document": _doc(), "criteria": [_house()], "regions": {"nope": []}},
     "regions names ['nope']"),
    ({"document": _doc(), "criteria": [_house(reference={})]},
     "a reference's own criteria are not guided"),
    ({"document": _doc(), "criteria": [_house()], "page": 1}, "an image has one page"),
    ({"document": _doc()}, "'criteria' is required"),
    ({"document": _doc(), "from_job": "abcdefabcdef", "criteria": [_house()]},
     "exactly one of 'document' or 'from_job'"),
    ({"document": _doc(), "criteria": [_house()],
      "regions": {HOUSE: [{"box": [30, 10, 20, 50]}]}}, "x1 < x2"),
    ({"document": _doc(), "criteria": [
        {**_house(), "key": "shape"},
        {"name": "a roof", "type": "llm", "key": "SHAPE", "options": {"hint": "presence"}}]},
     "key 'SHAPE' is on both 'has a house' and 'a roof'"),
    ({"document": _doc(), "criteria": [{**_house(), "key": "  "}]}, "a key cannot be blank"),
])
def test_malformed_input_is_a_400_at_submit(client, model, body, needle):
    r = client.post("/references", json=body)
    assert r.status_code == 400, r.text
    assert needle in r.json()["detail"]
    assert model.calls == []


def test_the_count_cap_is_a_409(client, model, monkeypatch):
    from api import references as references_api
    from references.store import reference_registry

    existing = _run(reference_registry.count())
    monkeypatch.setattr(references_api, "REFERENCE_MAX_COUNT", existing)
    r = client.post("/references", json={"document": _doc(), "criteria": [_house()]})
    assert r.status_code == 409 and "CLASSIFIER_REFERENCE_MAX_COUNT" in r.json()["detail"]


# ---------------------------------------------------------------------------
# The description
# ---------------------------------------------------------------------------


def test_a_description_is_generated_only_when_none_was_sent(client, model):
    generated = _create(client, {"document": _doc(), "criteria": [_house()],
                                 "regions": {HOUSE: []}})
    assert model.kinds() == ["score", "describe"]
    assert generated["description"] == "A grey test card with nothing on it."
    assert generated["description_source"] == "model"

    model.calls.clear()
    given = _create(client, {"document": _doc(), "criteria": [_house()],
                             "regions": {HOUSE: []}, "description": "mine"})
    assert model.kinds() == ["score"]
    assert (given["description"], given["description_source"]) == ("mine", "caller")


def test_a_failed_description_still_readies_the_reference(client, model):
    model.describe = None
    ref = _create(client, {"document": _doc(), "criteria": [_house()],
                           "regions": {HOUSE: []}})
    assert ref["description"] is None and ref["description_source"] is None
    assert any("could not be described" in w for w in ref["record"]["warnings"])


# ---------------------------------------------------------------------------
# from_job
# ---------------------------------------------------------------------------


def test_from_job_saves_a_reviewed_job_item(client, model):
    job = _assess(client, [_house(boxes=True)])
    model.calls.clear()
    ref = _create(client, {"from_job": job["job_id"], "description": "from a job"})
    assert ref["source"] == {"kind": "from_job", "job_id": job["job_id"], "item": 0}
    house = ref["record"]["criteria"][HOUSE]
    assert house["expected"] == {
        "answer": {"type": "rating", "score": 9}, "verdict": "PASS", "score": 9,
        "reason": "model says 9", "reason_source": "model", "source": "pipeline"}
    # The job's whole result for the item, kept unedited (its detail.unit with it).
    assert house["observed"] == _page_result(job, HOUSE)
    assert house["observed"]["job_id"] == job["job_id"]
    assert house["region_source"] == "pipeline"
    assert house["regions"][0]["points"] == [[40.0, 60.0], [120.0, 120.0]]
    # The job's answer and its accepted box were enough: no model call at all.
    assert model.calls == []
    # The page is the job's base image, at its original size.
    assert ref["record"]["page"]["geometry"]["width"] == 400
    assert _invalid("reference_full", ref) == []


def test_from_job_then_patch_answers_sets_the_answer_key(client, model):
    job = _assess(client, [_house(boxes=True)])
    ref = _create(client, {"from_job": job["job_id"], "description": "x"})
    r = client.patch(f"/references/{ref['reference_id']}",
                     json={"answers": {HOUSE: {"score": 4, "reason": "only a shed"}}})
    assert r.status_code == 200, r.text
    house = r.json()["record"]["criteria"][HOUSE]
    assert house["expected"] == {
        "answer": {"type": "rating", "score": 4}, "verdict": "MARGINAL", "score": 4,
        "reason": "only a shed", "reason_source": "caller", "source": "caller"}
    # observed is never edited.
    assert house["observed"] == ref["record"]["criteria"][HOUSE]["observed"]
    assert house["observed"]["score"] == 9


def test_from_job_refusals(client, model):
    from jobs.queue import jobs_registry

    from api.schemas import ClassifierMetadata

    r = client.post("/references", json={"from_job": "000000000000"})
    assert r.status_code == 404

    staging = _run(jobs_registry.register(
        ClassifierMetadata(type="assess", request_id="t"), initial_phase="staging"))
    r = client.post("/references", json={"from_job": staging})
    assert r.status_code == 409 and "COMPLETED" in r.json()["detail"]

    job = _assess(client, [_house(boxes=True)])
    r = client.post("/references", json={"from_job": job["job_id"], "from_job_item": 3})
    assert r.status_code == 400

    assert client.delete(f"/jobs/{job['job_id']}/artifacts").status_code == 204
    r = client.post("/references", json={"from_job": job["job_id"]})
    assert r.status_code == 410 and "artifacts are gone" in r.json()["detail"]


def test_from_job_on_a_result_that_records_no_request_is_a_409(client, model):
    from config import FROM_JOB_NO_REQUEST
    from jobs.queue import jobs_registry

    job = _assess(client, [_house(boxes=True)])
    result = dict(job["result"])
    result.pop("request")
    _run(jobs_registry.set_result(job["job_id"], result))
    r = client.post("/references", json={"from_job": job["job_id"], "description": "x"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == FROM_JOB_NO_REQUEST.format(job_id=job["job_id"])


def test_from_job_copies_a_fast_loops_accepted_regions(client, model):
    """B9: a job whose criterion located with options.boxes.mode fast — its accepted region
    is copied exactly as a reasoned loop's, with no warning; the reference's criterion keeps
    its loop (boxes.mode is part of its identity)."""
    job = _assess(client, [_house(boxes={"mode": "fast"}, model="qwen3.8-solo")])
    entry = job["result"]["assessment"]["per_criterion_scores"][HOUSE]
    attempt = entry["localization"]["attempts"][0]
    assert attempt["mode"] == "fast" and attempt["accepted"] is True
    assert entry["options_used"]["boxes"]["mode"] == "fast"
    model.calls.clear()
    ref = _create(client, {"from_job": job["job_id"], "description": "from a fast loop"})
    house = ref["record"]["criteria"][HOUSE]
    assert house["region_source"] == "pipeline"
    assert house["regions"][0]["points"] == [[40.0, 60.0], [120.0, 120.0]]
    assert house["expected"]["source"] == "pipeline" and house["expected"]["score"] == 9
    assert house["input"]["options"]["boxes"]["mode"] == "fast"
    assert not any("fast" in w for w in ref["record"].get("warnings") or [])
    assert model.calls == []


def test_post_references_locates_with_a_fast_loop(client, model):
    """B9: the creation job keeps a sent options.boxes object, so a fast loop locates the
    regions it was not given — on a fast-capable model; the registry default has no fast
    block (BOX_MODE_NO_FAST_BLOCK at submit)."""
    body = {"document": _doc(), "criteria": [_house(boxes={"mode": "fast"})],
            "description": "fast"}
    r = client.post("/references", json=body)
    assert r.status_code == 400 and "has options.boxes.mode 'fast'" in r.json()["detail"]
    ref = _create(client, {**body, "model": "qwen3.8-solo"})
    house = ref["record"]["criteria"][HOUSE]
    assert house["region_source"] == "pipeline"
    assert house["regions"][0]["points"] == [[40.0, 60.0], [120.0, 120.0]]
    job = _wait_job(client, ref["job_id"])
    run = {c["name"]: c for c in job["result"]["pipeline"]["request"]["criteria"]}
    assert run[HOUSE]["options"]["boxes"]["mode"] == "fast"
    assert [k for k, _ in model.calls if k in ("bbox", "verify")] == ["bbox", "verify"]
    (verify,) = [p for k, p in model.calls if k == "verify"]
    assert verify["logprobs"] is True and verify["max_tokens"] == 1


def _roof(**extra) -> dict:
    return {"name": "a roof", "type": "llm", "options": {"hint": "presence"}, **extra}


def test_from_job_inherits_the_jobs_keys(client, model):
    job = _assess(client, [{**_house(boxes=True), "key": "home"}])
    model.calls.clear()
    ref = _create(client, {"from_job": job["job_id"], "description": "keyed"})
    assert ref["record"]["criteria"][HOUSE]["input"]["key"] == "home"
    assert ref["criteria"][0]["key"] == "home"          # the summary shows it
    # The key is not part of the question: the job's answer was enough.
    assert ref["record"]["criteria"][HOUSE]["expected"]["source"] == "pipeline"
    assert model.calls == []


def test_from_job_with_a_repeated_key_needs_explicit_criteria(client, model):
    job = _assess(client, [{**_house(boxes=True), "key": "Shape"}, _roof(key="shape")])
    r = client.post("/references", json={"from_job": job["job_id"]})
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert "key 'shape' is on both 'has a house' and 'a roof'" in detail
    assert "send `criteria` explicitly" in detail

    ref = _create(client, {
        "from_job": job["job_id"],
        "criteria": [{**_house(boxes=True), "key": "house"}, _roof(key="roof")],
        "description": "explicit",
    })
    keys = {name: e["input"]["key"] for name, e in ref["record"]["criteria"].items()}
    assert keys == {HOUSE: "house", "a roof": "roof"}
    # Different keys from the job's, the same question: its answers still apply.
    assert ref["record"]["criteria"][HOUSE]["observed"]["job_id"] == job["job_id"]


# ---------------------------------------------------------------------------
# PATCH, DELETE, list, files
# ---------------------------------------------------------------------------


def _quick(client, **extra) -> dict:
    return _create(client, {"document": _doc(), "criteria": [_house()],
                            "regions": {HOUSE: []}, "description": "q", **extra})


def test_patch_edits_metadata_only(client, model):
    ref = _quick(client, title="before")
    rid = ref["reference_id"]
    r = client.patch(f"/references/{rid}", json={"title": "after", "tags": ["New"]})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "after" and r.json()["tags"] == ["new"]
    assert r.json()["record"] == ref["record"]  # the content is untouched

    r = client.patch(f"/references/{rid}", json={"description": None})
    assert r.status_code == 200 and r.json()["description"] is None
    assert r.json()["description_source"] is None

    r = client.patch(f"/references/{rid}", json={"criteria": []})
    assert r.status_code == 400
    assert "the editable fields are title, description, tags, criteria_keys, answers, regions" in (
        r.json()["detail"])
    assert "a new question is a new reference" in r.json()["detail"]
    assert client.patch(f"/references/{rid}", json={}).status_code == 400
    assert client.patch("/references/r000000000000", json={"title": "x"}).status_code == 404


def _without(record: dict, *keys: str) -> str:
    """``record`` serialised (order kept) with the named keys of every
    criterion's ``input`` dropped — what must stay byte-identical."""
    out = json.loads(json.dumps(record))
    for entry in out["criteria"].values():
        for key in keys:
            entry["input"].pop(key, None)
    return json.dumps(out)


def test_patch_criteria_keys_sets_and_clears_keys_and_nothing_else(client, model):
    model.scores["a roof"] = 2
    ref = _create(client, {
        "document": _doc(),
        "criteria": [_house(), _roof()],
        "regions": {HOUSE: [{"box": [10, 20, 110, 120]}], "a roof": []},
        "description": "q", "title": "keyed later",
    })
    rid, before = ref["reference_id"], ref["record"]
    assert [c["key"] for c in ref["criteria"]] == [None, None]
    composite = client.get(f"/references/{rid}/files/{before['criteria'][HOUSE]['composite']}")

    r = client.patch(f"/references/{rid}", json={"criteria_keys": {HOUSE: " Shape ", "a roof": "roof"}})
    assert r.status_code == 200, r.text
    after = r.json()
    assert {c["name"]: c["key"] for c in after["criteria"]} == {HOUSE: "Shape", "a roof": "roof"}
    assert after["record"]["criteria"][HOUSE]["input"]["key"] == "Shape"
    # Only input.key moved: answers, regions, slugs, composites, the page.
    assert _without(after["record"], "key") == _without(before, "key")
    assert after["title"] == "keyed later" and after["updated_at"] > ref["updated_at"]
    # The file copy follows the row; the composite is the same image.
    stored = client.get(f"/references/{rid}/files/record.json").json()
    assert stored == after["record"]
    again = client.get(f"/references/{rid}/files/{before['criteria'][HOUSE]['composite']}")
    assert again.content == composite.content

    r = client.patch(f"/references/{rid}", json={"criteria_keys": {"a roof": None}})
    assert r.status_code == 200, r.text
    cleared = r.json()["record"]
    assert {c["name"]: c["key"] for c in r.json()["criteria"]} == {HOUSE: "Shape", "a roof": None}

    for body, status, needle in [
        ({"criteria_keys": {"a chimney": "x"}}, 400, "names ['a chimney'], which are not criteria"),
        ({"criteria_keys": {"a roof": "SHAPE"}}, 400,
         "key 'SHAPE' is on both 'has a house' and 'a roof'"),
        ({"criteria_keys": {"a roof": "   "}}, 400, "the key for 'a roof' cannot be blank"),
        ({"criteria_keys": {}}, 400, "criteria_keys is empty"),
        ({"criteria_keys": None}, 400, "criteria_keys is an object"),
        ({"criteria_keys": {"a roof": "k" * 201}}, 400, "at most 200 characters"),
    ]:
        r = client.patch(f"/references/{rid}", json=body)
        assert r.status_code == status and needle in r.json()["detail"], (body, r.text)
    # Refused patches wrote nothing.
    assert client.get(f"/references/{rid}").json()["record"] == cleared

    # Swapping two keys in one patch is fine: uniqueness is of the result.
    r = client.patch(f"/references/{rid}", json={"criteria_keys": {HOUSE: "roof", "a roof": "Shape"}})
    assert r.status_code == 200, r.text
    assert {c["name"]: c["key"] for c in r.json()["criteria"]} == {HOUSE: "roof", "a roof": "Shape"}


UNJUDGED = "document kind, unjudged"
NUMBER = "the meter reading"


def _typed_reference(client, model) -> dict:
    """A ready reference holding every answer type: a rating, a hits count, a yesno, a choice
    with pass.labels and one without, a number value."""
    model.typed[KIND] = {"answer": "utility bill", "confidence": 80, "reason": "a bill"}
    model.typed[UNJUDGED] = {"answer": "permit", "confidence": 80, "reason": "a permit"}
    model.typed[NUMBER] = {"value": "1,200", "confidence": 80, "reason": "the dial"}
    return _create(client, {"document": _doc(), "description": "typed", "criteria": [
        _house(),
        {"name": COUNT, "options": {"answer": {"type": "hits", "pass": {"min": 2}}}},
        {"name": YESNO, "options": {"answer": {"type": "label", "kind": "yesno"}}},
        {"name": KIND, "options": {"answer": CHOICE}},
        {"name": UNJUDGED, "score": False, "options": {
            "answer": {"type": "label", "kind": "choice", "labels": ["utility bill", "permit"]}}},
        {"name": NUMBER, "options": {"answer": {"type": "value", "format": "number"}}},
    ], "regions": {HOUSE: [], YESNO: [], NUMBER: []}})


def test_patch_answers_sets_each_types_answer_key(client, model):
    ref = _typed_reference(client, model)
    rid, before = ref["reference_id"], ref["record"]
    assert before["criteria"][NUMBER]["expected"]["answer"]["value"] == 1200
    assert before["criteria"][UNJUDGED]["expected"]["verdict"] is None

    r = client.patch(f"/references/{rid}", json={"answers": {
        HOUSE: {"score": 6.5, "reason": "a shed"},
        COUNT: {"count": 1},
        YESNO: {"label": " NO "},
        KIND: {"label": "Permit", "reason": "a building permit"},
        UNJUDGED: {"label": "utility bill"},
        NUMBER: {"value": "2,345.5"},
    }})
    assert r.status_code == 200, r.text
    after = r.json()["record"]["criteria"]
    expected = {name: entry["expected"] for name, entry in after.items()}
    # The verdict is derived under each criterion's OWN pass block; source caller.
    assert expected[HOUSE] == {"answer": {"type": "rating", "score": 6.5}, "verdict": "MARGINAL",
                               "score": 6.5, "reason": "a shed", "reason_source": "caller",
                               "source": "caller"}
    assert expected[COUNT] == {"answer": {"type": "hits", "count": 1, "censored": False},
                               "verdict": "FAIL", "score": 1, "reason": None,
                               "reason_source": None, "source": "caller"}
    # A label by its key, stored in the criterion's own spelling.
    assert expected[YESNO]["answer"] == {"type": "label", "kind": "yesno", "label": "no"}
    assert (expected[YESNO]["verdict"], expected[YESNO]["score"]) == ("FAIL", 1)
    assert expected[KIND]["answer"]["label"] == "permit" and expected[KIND]["verdict"] == "FAIL"
    assert expected[KIND]["reason"] == "a building permit"
    # A choice without pass.labels has no verdict.
    assert expected[UNJUDGED]["answer"]["label"] == "utility bill"
    assert (expected[UNJUDGED]["verdict"], expected[UNJUDGED]["score"]) == (None, None)
    # A value parsed as its format.
    assert expected[NUMBER]["answer"] == {"type": "value", "format": "number", "value": 2345.5,
                                          "found": True}
    for name, entry in after.items():
        assert entry["observed"] == before["criteria"][name]["observed"]   # never edited
        assert entry["usable"] is True and list(entry["expected"]) == EXPECTED_KEYS
        assert entry["regions"] == before["criteria"][name]["regions"]
    assert client.get(f"/references/{rid}/files/record.json").json() == r.json()["record"]
    summary = {row["name"]: row for row in r.json()["criteria"]}
    assert summary[NUMBER]["answer"]["value"] == 2345.5 and summary[KIND]["verdict"] == "FAIL"
    assert _invalid("reference_full", r.json()) == []

    # null for a value: not on the page (FAIL); a whole rating score; a count at pass.min.
    r = client.patch(f"/references/{rid}", json={"answers": {
        NUMBER: {"value": None}, HOUSE: {"score": 10}, COUNT: {"count": 2}}})
    assert r.status_code == 200, r.text
    after = r.json()["record"]["criteria"]
    assert after[NUMBER]["expected"]["answer"] == {"type": "value", "format": "number",
                                                   "value": None, "found": False}
    assert (after[NUMBER]["expected"]["verdict"], after[NUMBER]["expected"]["score"]) == ("FAIL", 1)
    assert after[HOUSE]["expected"]["answer"] == {"type": "rating", "score": 10}
    assert after[COUNT]["expected"]["verdict"] == "PASS"
    assert after[YESNO]["expected"]["answer"]["label"] == "no"          # untouched

    # null instead of the object clears the expected answer: no example any more.
    r = client.patch(f"/references/{rid}", json={"answers": {HOUSE: None}})
    assert r.status_code == 200, r.text
    house = r.json()["record"]["criteria"][HOUSE]
    assert house["expected"] is None and house["usable"] is False
    (row,) = [c for c in r.json()["criteria"] if c["name"] == HOUSE]
    assert row["answer"] is None and row["usable"] is False
    assert _invalid("reference_full", r.json()) == []


def test_patch_answers_refusals_write_nothing(client, model):
    ref = _typed_reference(client, model)
    rid, before = ref["reference_id"], ref["record"]
    for body, needle in [
        ({"answers": {HOUSE: {"score": 8, "verdict": "PASS"}}}, "'verdict' is never sent"),
        ({"answers": {HOUSE: {"reason": "why"}}}, "send exactly one answer field"),
        ({"answers": {HOUSE: {"score": 8, "count": 2}}}, "send exactly one answer field"),
        ({"answers": {HOUSE: {"count": 2}}},
         "answers['has a house']: criterion 'has a house' answers a rating, which takes "
         '{"score": 1-10 (a decimal allowed), "reason"?}'),
        ({"answers": {COUNT: {"score": 8}}}, "answers a hits count"),
        ({"answers": {KIND: {"value": "permit"}}}, "answers a label (choice)"),
        ({"answers": {NUMBER: {"label": "x"}}}, "answers a value (format number)"),
        ({"answers": {YESNO: {"label": "maybe"}}}, "'maybe' is not one of its labels (['yes', 'no'])"),
        ({"answers": {NUMBER: {"value": "12 kWh"}}}, "not a number value — a number is digits"),
        ({"answers": {HOUSE: {"score": 0}}}, "greater than or equal to 1"),
        ({"answers": {HOUSE: {"score": 11}}}, "less than or equal to 10"),
        ({"answers": {HOUSE: {"score": True}}}, "score"),
        ({"answers": {COUNT: {"count": 1001}}}, "less than or equal to 1000"),
        ({"answers": {COUNT: {"count": 2.0}}}, "valid integer"),
        ({"answers": {HOUSE: {"score": 8, "confidence": 3}}}, "Extra inputs are not permitted"),
        ({"answers": {HOUSE: {"score": 8, "reason": ""}}}, "at least 1 character"),
        ({"answers": {"a chimney": {"score": 8}}}, "answers names ['a chimney'], which are not criteria"),
        ({"answers": {}}, "answers is empty"),
        ({"answers": None}, "answers is an object"),
        # One bad entry refuses the whole patch: the good one is not written either.
        ({"answers": {HOUSE: {"score": 2}, YESNO: {"label": "maybe"}}}, "is not one of its labels"),
    ]:
        r = client.patch(f"/references/{rid}", json=body)
        assert r.status_code == 400 and needle in r.json()["detail"], (body, r.text)
    # An unknown key INSIDE an answer is that answer's own, not the editable-fields hint.
    r = client.patch(f"/references/{rid}", json={"answers": {HOUSE: {"score": 8, "x": 1}}})
    assert "the editable fields are" not in r.json()["detail"]
    assert client.get(f"/references/{rid}").json()["record"] == before
    assert client.get(f"/references/{rid}/files/record.json").json() == before


def test_patch_regions_px_grid_and_the_whole_page_draw_the_composite_again(client, model):
    ref = _quick(client)
    rid, before = ref["reference_id"], ref["record"]
    name = before["criteria"][HOUSE]["composite"]
    whole = client.get(f"/references/{rid}/files/{name}").content
    assert before["criteria"][HOUSE]["region_source"] == "whole_page"

    r = client.patch(f"/references/{rid}", json={"regions": {HOUSE: [{"box": [10, 20, 110, 120]}]}})
    assert r.status_code == 200, r.text
    house = r.json()["record"]["criteria"][HOUSE]
    assert house["region_source"] == "caller" and _invalid("reference_full", r.json()) == []
    (region,) = house["regions"]
    assert region["source"] == "manual" and region["label"] == HOUSE and region["page"] == 0
    assert region["points"] == [[10.0, 20.0], [110.0, 120.0]]
    assert house["expected"] == before["criteria"][HOUSE]["expected"]       # the answer stays
    boxed = client.get(f"/references/{rid}/files/{name}").content
    assert boxed[:3] == b"\xff\xd8\xff" and boxed != whole
    regions_file = client.get(f"/references/{rid}/files/regions.json").json()
    assert regions_file["criteria"][HOUSE] == {
        "slug": house["slug"], "region_source": "caller", "regions": house["regions"]}
    assert client.get(f"/references/{rid}/files/record.json").json() == r.json()["record"]

    # grid → page pixels (400×300).
    r = client.patch(f"/references/{rid}", json={
        "regions": {HOUSE: [{"box": [100, 100, 500, 500]}]}, "region_units": "grid"})
    assert r.status_code == 200, r.text
    assert r.json()["record"]["criteria"][HOUSE]["regions"][0]["points"] == [
        [40.0, 30.0], [200.0, 150.0]]
    gridded = client.get(f"/references/{rid}/files/{name}").content
    assert gridded != boxed

    # [] — the whole page again.
    r = client.patch(f"/references/{rid}", json={"regions": {HOUSE: []}})
    assert r.status_code == 200, r.text
    house = r.json()["record"]["criteria"][HOUSE]
    assert house["region_source"] == "whole_page" and house["regions"] == []
    assert client.get(f"/references/{rid}/files/{name}").content != gridded

    current = client.get(f"/references/{rid}").json()["record"]
    for body, needle in [
        ({"regions": {HOUSE: [{"box": [10, 10, 500, 100]}]}}, "falls outside the 400×300 page"),
        ({"regions": {HOUSE: [{"box": [10, 10, 1200, 100]}]}, "region_units": "grid"},
         "grid coordinates run 0-1000"),
        ({"regions": {HOUSE: [{"box": [30, 10, 20, 50]}]}}, "x1 < x2"),
        ({"regions": {"a chimney": []}}, "regions names ['a chimney'], which are not criteria"),
        ({"region_units": "grid"}, "send it with regions"),
        ({"title": "t", "region_units": "grid"}, "send it with regions"),
        ({"regions": {}}, "regions is empty"),
        ({"regions": None}, "regions is an object"),
    ]:
        r = client.patch(f"/references/{rid}", json=body)
        assert r.status_code == 400 and needle in r.json()["detail"], (body, r.text)
    assert client.get(f"/references/{rid}").json()["record"] == current


def test_patch_answers_and_regions_need_a_ready_reference(client):
    from references.model import new_reference_id
    from references.store import reference_registry

    rid = new_reference_id()
    _run(reference_registry.create(rid, source_kind="document", job_id=None))
    try:
        for body, fields in [({"criteria_keys": {HOUSE: "x"}}, "criteria_keys"),
                             ({"answers": {HOUSE: {"score": 8}}}, "answers"),
                             ({"regions": {HOUSE: []}}, "regions"),
                             ({"answers": {HOUSE: None}, "regions": {HOUSE: []}},
                              "answers / regions")]:
            r = client.patch(f"/references/{rid}", json=body)
            assert r.status_code == 409, r.text
            assert f"is pending; {fields} needs a ready reference" in r.json()["detail"]
        assert client.get(f"/references/{rid}").json()["record"] is None
    finally:
        _run(reference_registry.delete(rid))


def test_delete_refuses_while_a_live_job_uses_it_unless_forced(client, model):
    from jobs.queue import jobs_registry

    from api.schemas import ClassifierMetadata

    ref = _quick(client)
    rid = ref["reference_id"]
    user = _run(jobs_registry.register(
        ClassifierMetadata(type="assess", request_id="t", references=[rid]),
        initial_phase="staging",
    ))
    r = client.delete(f"/references/{rid}")
    assert r.status_code == 409 and user in r.json()["detail"]

    r = client.delete(f"/references/{rid}", params={"force": "true"})
    assert r.status_code == 204
    assert client.get(f"/references/{rid}").status_code == 404
    assert client.get(f"/references/{rid}/files/page.jpg").status_code == 404
    assert client.delete(f"/references/{rid}").status_code == 404
    _run(jobs_registry.delete(user))


def test_list_filters_by_status_and_tag(client, model):
    tagged = _quick(client, tags=["filter-me"])
    listing = client.get("/references", params={"tag": "FILTER-ME"}).json()
    assert [r["reference_id"] for r in listing["references"]] == [tagged["reference_id"]]
    assert listing["total"] == 1
    row = listing["references"][0]["criteria"][0]
    assert row["name"] == HOUSE and row["key"] is None
    assert row["answer"] == {"type": "rating", "score": 9} and row["guides"] is True
    assert "record" not in listing["references"][0]

    ready = client.get("/references", params={"status": "ready", "limit": 200}).json()
    assert all(r["status"] == "ready" for r in ready["references"])
    assert tagged["reference_id"] in {r["reference_id"] for r in ready["references"]}
    assert client.get("/references", params={"status": "nope"}).status_code == 400
    page = client.get("/references", params={"limit": 1, "offset": 0}).json()
    assert len(page["references"]) == 1 and page["total"] >= 1


@pytest.fixture(scope="module")
def stored(client):
    """One ready reference for the read-only tests, built with a scripted model."""
    with pytest.MonkeyPatch.context() as mp:
        _patch_model(mp)
        return _quick(client)


@pytest.mark.parametrize("name", [
    "manifest.json", "c.Foo.jpg", "page.png", ".record.json", "c..jpg", "record.json.tmp",
    "p0.base.jpg",
])
def test_the_files_route_refuses_any_other_name(client, stored, name):
    r = client.get(f"/references/{stored['reference_id']}/files/{name}")
    assert r.status_code == 400, r.text
    assert "is not a reference file name" in r.json()["detail"]


def test_a_traversal_never_reaches_the_disk(client, stored):
    for name in ("..%2Frecord.json", "..%2F..%2Fclassifier.db", "%2E%2E"):
        r = client.get(f"/references/{stored['reference_id']}/files/{name}")
        assert r.status_code in (400, 404), (name, r.status_code)
        assert r.headers["content-type"].startswith("application/json")


def test_unknown_or_malformed_ids_are_404(client):
    assert client.get("/references/r000000000000").status_code == 404
    assert client.get("/references/not-an-id").status_code == 404
    assert client.get("/references/not-an-id/files/page.jpg").status_code == 404


# ---------------------------------------------------------------------------
# The fit rule (ZT-603 phase 7b, § 1): an example guides only a criterion it fits
# ---------------------------------------------------------------------------


class _Store:
    """A reference store stub: get() by id, list() for the auto pool."""

    def __init__(self, refs):
        self.refs = {r.id: r for r in refs}

    async def get(self, ref_id):
        return self.refs.get(ref_id)

    async def list(self, **_):
        return list(self.refs.values()), len(self.refs)


def _entry(answer: dict, verdict="PASS", score=10, options=None) -> dict:
    """A usable record entry whose stored criterion answers ``options`` (its input's options:
    the answer the example was recorded under — a rating when unset)."""
    return {"usable": True, "guides": True,
            "expected": {"answer": answer, "verdict": verdict, "score": score, "reason": None,
                         "reason_source": None, "source": "pipeline"},
            "input": {"name": "x", "type": "llm", "options": dict(options or {})},
            "region_source": "whole_page", "regions": [], "composite": "c.x.jpg"}


def _stored_reference(rid: str, **entries):
    from references.model import Reference

    return Reference(id=rid, status="ready", source_kind="document", created_at="",
                     updated_at="", title="t", record={"page": {}, "criteria": entries})


def test_an_example_guides_only_a_criterion_it_fits():
    """§ 1 / § 5: a usable example is an example only for a criterion of its own answer type
    (and kind) — a typed example stored under a rating criterion's name (or key) is never its
    example, nor the reverse: skipped in the explicit plan with why (``skipped``), a 400 when an
    explicit ``criterion`` names it, never what admits an ``auto`` pool member; the ``auto``
    plan's examples and catalogue hold every usable criterion, each line in its type's words
    (§ 7)."""
    from api.schemas import AssessRequest
    from references.render import catalogue_entry, catalogue_text
    from references.resolve import ReferenceResolutionError, auto_pool, resolve_references

    yesno = {"type": "label", "kind": "yesno"}
    rating = _entry({"type": "rating", "score": 9}, score=9)
    typed = _entry({"type": "label", "kind": "yesno", "label": "yes"}, options={"answer": yesno})
    counted = _entry({"type": "hits", "count": 3, "censored": False},
                     options={"answer": {"type": "hits"}})
    mixed = _stored_reference("r0000000000a1", **{HOUSE: rating, YESNO: typed, COUNT: counted})
    only_typed = _stored_reference("r0000000000b2", **{YESNO: typed})
    store = _Store([mixed, only_typed])
    doc = {"type": "text", "data": "x"}
    unfit = config.REFERENCE_UNFIT_TYPE.format(theirs="a label yesno", ours="a rating")

    def request(*, as_yesno=False, **extra):
        return AssessRequest.model_validate({"documents": [doc], "criteria": [
            {"name": HOUSE, "options": {"reference": {}}},
            {"name": YESNO, "options": {"reference": {},
                                        **({"answer": yesno} if as_yesno else {})}},
        ], **extra})

    plan = _run(resolve_references(request(references=["r0000000000a1", "r0000000000b2"]),
                                   store)).plan
    assert [e["criterion"] for e in plan["criteria"][HOUSE]["examples"]] == [HOUSE]
    assert plan["criteria"][HOUSE]["examples"][0]["expected"] == rating["expected"]
    assert plan["criteria"][HOUSE]["skipped"] == []
    # YESNO is a RATING here: both stored yes / no examples are skipped, each with why.
    assert plan["criteria"][YESNO]["examples"] == []
    assert plan["criteria"][YESNO]["skipped"] == [
        {"reference_id": "r0000000000a1", "criterion": YESNO, "why": unfit},
        {"reference_id": "r0000000000b2", "criterion": YESNO, "why": unfit}]
    # Asked as a yes / no, they fit — the rating one beside them does not reach it.
    plan = _run(resolve_references(request(as_yesno=True,
                                           references=["r0000000000a1", "r0000000000b2"]),
                                   store)).plan
    assert [e["reference_id"] for e in plan["criteria"][YESNO]["examples"]] == [
        "r0000000000a1", "r0000000000b2"]
    assert plan["criteria"][YESNO]["skipped"] == []

    with pytest.raises(ReferenceResolutionError) as info:
        _run(resolve_references(AssessRequest.model_validate({
            "documents": [doc], "references": ["r0000000000b2"],
            "criteria": [{"name": "q", "options": {"reference": {"criterion": YESNO}}}]}), store))
    assert info.value.status == 400 and info.value.detail == config.REFERENCE_CRITERION_UNFIT.format(
        name="q", value=YESNO, reference_id="r0000000000b2", criterion=YESNO, why=unfit)

    auto = request(references="auto")
    pool, _ = _run(auto_pool(auto, store))
    assert [r.id for r in pool] == ["r0000000000a1"]          # b2 holds an unfit yes / no only
    plan = _run(resolve_references(auto, store)).plan
    assert list(plan["examples"]["r0000000000a1"]) == [
        HOUSE.casefold(), YESNO.casefold(), COUNT.casefold()]
    assert plan["criteria"][YESNO]["skipped"] == [
        {"reference_id": "r0000000000a1", "criterion": YESNO, "why": unfit}]
    (catalogue,) = plan["catalogue"]
    assert catalogue["criteria"] == [
        {"name": HOUSE, "answer": rating["expected"]["answer"], "verdict": "PASS", "score": 9},
        {"name": YESNO, "answer": typed["expected"]["answer"], "verdict": "PASS", "score": 10},
        {"name": COUNT, "answer": counted["expected"]["answer"], "verdict": "PASS", "score": 10},
    ]
    assert catalogue_text([catalogue]).splitlines()[-1] == (
        f"  criteria: '{HOUSE}' was PASS (9); '{YESNO}' was 'yes' (PASS); "
        f"'{COUNT}' counted 3 (PASS)")
    assert [c["name"] for c in catalogue_entry(only_typed)["criteria"]] == [YESNO]


def test_the_creation_job_runs_each_criterion_as_sent():
    """§ 4 (``jobs.runners._criteria_to_run``): every criterion runs as sent — its mode kept,
    ``depends_on`` stripped — with the box loop forced (every default) where it can locate and
    no regions were supplied (a presence / auto rating, a yesno, a value; never hits, a choice
    or a quality rating), and is skipped only when ``from_job`` supplied an answer and either
    regions or no way to locate (the run's answer would be discarded, and it locates nothing)."""
    from api.schemas import CriterionInput
    from jobs.runners import _criteria_to_run

    criteria = [CriterionInput.model_validate(c) for c in [
        {"name": "auto rating"},
        {"name": "quality rating", "options": {"hint": "quality"}},
        {"name": "fast rating", "depends_on": "auto rating",
         "options": {"hint": "presence", "model": "qwen3.8-solo", "mode": "fast"}},
        {"name": COUNT, "options": {"answer": {"type": "hits"}}},
        {"name": YESNO, "options": {"answer": {"type": "label", "kind": "yesno"}}},
        {"name": KIND, "options": {"answer": CHOICE}},
        {"name": METER, "options": {"answer": {"type": "value"}}},
        {"name": "regions given", "options": {"hint": "presence"}},
        {"name": "answered and located", "options": {"hint": "presence"}},
        {"name": "answered only", "options": {"hint": "presence"}},
        {"name": "errored and located", "options": {"hint": "presence"}},
        {"name": "answered, cannot locate", "options": {"hint": "quality"}},
    ]]
    answered = {"status": "ok", "method": "llm", "score": 9, "verdict": "PASS", "reason": "r",
                "detail": {}}
    supplied = {
        "regions given": {"regions": [], "regions_source": "caller"},
        "answered and located": {"observed": answered, "regions": [], "regions_source": "pipeline"},
        "answered only": {"observed": answered},
        "errored and located": {"observed": {"status": "error", "detail": None},
                                "regions": [], "regions_source": "pipeline"},
        "answered, cannot locate": {"observed": answered},
    }
    run = {c.name: c for c in _criteria_to_run(criteria, supplied)}
    skipped = {"answered and located", "answered, cannot locate"}
    assert set(run) == {c.name for c in criteria} - skipped
    looped = {n for n, c in run.items() if c.resolved_options().get("boxes") is not None}
    assert looped == {"auto rating", "fast rating", YESNO, METER, "answered only"}
    assert run["fast rating"].is_fast() and run["fast rating"].depends_on is None
    assert run["fast rating"].resolved_options()["boxes"]["mode"] == "reasoned"


def test_criteria_summary_shows_each_types_expected_answer():
    from references.model import Reference

    value = _entry({"type": "value", "format": "date", "value": "2026-11-02", "found": True})
    cleared = {**_entry({"type": "rating", "score": 3}), "expected": None, "usable": False}
    ref = Reference(id="r0000000000c3", status="ready", source_kind="document", created_at="",
                    updated_at="", record={"criteria": {
                        "bill date": {**value, "input": {"name": "bill date", "type": "llm",
                                                         "key": "date"}},
                        "a shed": cleared}})
    assert ref.criteria_summary() == [
        {"name": "bill date", "key": "date", "type": "llm", "guides": True, "usable": True,
         "answer": {"type": "value", "format": "date", "value": "2026-11-02", "found": True},
         "verdict": "PASS", "score": 10, "region_source": "whole_page"},
        {"name": "a shed", "key": None, "type": "llm", "guides": True, "usable": False,
         "answer": None, "verdict": None, "score": None, "region_source": "whole_page"},
    ]


# ---------------------------------------------------------------------------
# Failure and reconcile
# ---------------------------------------------------------------------------


def test_nothing_answered_fails_the_reference(client, model):
    model.fail_scoring = True
    ref = _create(client, {"document": _doc(), "criteria": [_house()], "description": "x"},
                  expect="failed")
    assert "no criterion of this reference has an expected answer" in ref["error"]
    assert ref["files"] == []
    job = _wait_job(client, ref["job_id"])
    assert job["phase"] == "failed"


def test_a_pending_reference_whose_job_is_gone_is_reconciled_to_failed(client):
    from jobs.queue import jobs_registry
    from references.model import new_reference_id
    from references.store import reconcile, reference_registry

    rid = new_reference_id()
    _run(reference_registry.create(rid, source_kind="document", job_id="ffffffffffff"))
    assert _run(reconcile(jobs_registry)) >= 1
    ref = client.get(f"/references/{rid}").json()
    assert ref["status"] == "failed" and "no longer exists" in ref["error"]


# ---------------------------------------------------------------------------
# Retention — the reason references have their own root
# ---------------------------------------------------------------------------


def test_the_sweeper_takes_the_creation_job_and_leaves_the_reference(client, model, monkeypatch):
    from artifacts import settings as artifacts_settings
    from artifacts.store import store as artifact_store
    from jobs.queue import sweeper

    ref = _create(client, {"document": _doc(), "criteria": [_house()], "description": "x"})
    rid, job_id = ref["reference_id"], ref["job_id"]
    # The reference is readied just BEFORE its job row completes; a job still
    # "processing" is never swept, so wait for the row.
    assert _wait_job(client, job_id)["phase"] == "completed"
    assert artifact_store.exists(job_id)  # the run wrote an ordinary job directory

    monkeypatch.setattr(artifacts_settings, "JOB_TTL_HOURS", 0)
    time.sleep(0.01)  # created_at strictly before the cutoff
    out = _run(sweeper.sweep_once())
    assert out["jobs_removed"] >= 1

    assert client.get(f"/jobs/{job_id}").status_code == 404
    assert not artifact_store.exists(job_id)
    after = client.get(f"/references/{rid}")
    assert after.status_code == 200
    assert after.json()["status"] == "ready"
    assert after.json()["record"] == ref["record"]
    names = {f["name"] for f in after.json()["files"]}
    assert {"page.jpg", "working.jpg", "record.json", "regions.json"} <= names
    assert client.get(f"/references/{rid}/files/page.jpg").status_code == 200


def test_a_creation_job_that_never_reaches_its_runner_still_fails_the_reference(client):
    """A payload that never landed fails the job in handle_job, before the
    runner — the reference must not be left pending until the next restart."""
    from api.schemas import ClassifierMetadata
    from jobs.queue import jobs_registry, queue
    from references.model import new_reference_id
    from references.store import reference_registry

    rid = new_reference_id()
    job_id = _run(jobs_registry.register(
        ClassifierMetadata(type="reference", request_id="t", reference_id=rid),
        initial_phase="staging",
    ))
    _run(reference_registry.create(rid, source_kind="document", job_id=job_id))
    with pytest.raises(RuntimeError, match="payload missing"):
        _run(queue.handle_job(_run(jobs_registry.get(job_id))))
    ref = client.get(f"/references/{rid}").json()
    assert ref["status"] == "failed" and "payload missing" in ref["error"]
    _run(jobs_registry.delete(job_id))
