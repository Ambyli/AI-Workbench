"""``options.boxes`` and ``boxes.mode`` — the box loop's fast mode (ZT-603 phase 4).

What is pinned (so far — phase 4 grows this file step by step):

  * **Nothing reasoned moves.** ``REASONED_BOX_PINS`` were captured on the base
    (``6aa0851``) BEFORE any phase-4 edit: every reasoned box prompt and body the
    ``llm/prompts.py`` builders make — the ask (plain, gridded, the zoomed refine, a
    retry with feedback), the verify, the marks refine and the verify with
    ``partial`` — unguided on EVERY vision registry entry (the gate's arm B runs
    qwen3.8-solo's reasoned bodies; ``test_reference_prompts.py`` pins the default
    model's only), and guided on the default model (the ask with one composite,
    the zoomed refine / marks / verify / verify-with-partial with one crop, and an
    example with ``text``). Two hashes each: ``json.dumps(sort_keys=True)`` (the
    ``test_reference_prompts._hash`` serialisation) AND ``json.dumps`` in the body's
    own key order, so a change that reorders a body's keys fails too
    (``ModelSpec.body``'s docstring promises the order).
  * **The loop's reject sentences** (the retry's prompt) — the sentences the loop
    writes when an ask, a refine or a verify has no usable answer or no crop, and
    when a verify rejects ("…; look elsewhere") — and the marks pass's "no usable
    answer": driven through the real loop / ``parse_marks`` and pinned by sha256 of
    the base's literal, formatted with fixed values (``SENTENCE_PINS``); the same
    hashes pin the ``config.py`` constants they moved into (``BOX_*``,
    ``MARKS_NO_ANSWER``, the unreachable ``BOX_REFINE_UNUSABLE`` included).
  * **config.py** — ``BOX_MODES`` / ``DEFAULT_BOX_MODE``; the fast marks ceiling
    ``CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS`` (default 24, floor 2, read at import
    — checked in a child process).
  * **The fast box prompts** (``style="fast"``, ``boxes.mode: "fast"``) — pinned by
    hash on qwen3.8-solo (``FAST_BOX_GOLDEN``: the ask plain, gridded with feedback
    and the zoomed refine; marks with 12 marks and with 5 and feedback; the verify's
    visibility and partial readouts; their wording matched the phase-4 probe's): the
    ask's messages are the reasoned ones and only its body turns reasoning off
    (``ModelSpec.body(reasoning=False)`` — the reasoning key gone, the fast kwargs
    last, ``response_format`` and ``max_tokens.box`` kept); marks and verify are
    ``fast_body`` (the ceiling / one token); markers stripped from the name and every
    feedback line (fast only); the two verify readouts share the system prompt and the
    image; the partial readout's letters are ``readout_scheme(_PARTIAL_ANSWER, fast)``'s
    (another ``fast.alphabet`` writes its own); the fast scale is
    ``VERIFY_SCALE_ANCHORS`` on digits; the refusals (fast without a fast block, fast +
    ``partial=True``, reasoned ``question="partial"``, an unknown style or question); a
    fast prompt takes examples (ZT-603 phase 7b, D — ``test_reference_guidance.py``'s
    ``FAST_BOX_GUIDED_GOLDEN`` pins them).
  * **models/** — ``ModelSpec.body(reasoning=False)``'s refusals and its
    kwargs merge order (models.runtime); ``Registry.box_fast_ids()`` (available, fast AND
    vision; models.registry).
  * **inference/** — the loop's labels (``llm.boxes._LABELS``) → their call kinds
    (``bbox_fast/`` fast_ask, ``refine_fast/`` and ``refine_marks_fast/`` fast_refine,
    ``verify_fast/`` and ``verify_partial_fast/`` fast_verify; a reasoned criterion NAMED
    ``fast/x`` keeps its reasoned kind), ``CALL_KINDS`` without a duplicate, and
    ``call_written``: posted once, the text / finish / tokens returned, the payload dropped.
  * **The fast loop** (``locate_criterion(box_mode="fast")``, scripted at ``_send`` so the
    real client runs): every call's label and kind and body; ``mode: "fast"`` and the
    readouts' own data on the attempt, no ``verify_reason``; the fast marks answers —
    ``read_fast_marks``' parsed answers and fallbacks (each running the FAST grid refine,
    its sentence describing the answer's shape only, ``marks_tokens`` kept); the verify's
    band rule at its boundaries, under a patched ``LLM_BBOX_VERIFY_PASS`` (the one binding)
    and on a sweep of random readouts (accepted ⇔ ``verify_score`` ≥ the line); refused
    and failed readouts (rejected "unreadable", ``verify_error`` in the service's words —
    the refusal's ``service_summary``, never the token the model wrote —, never the unit's
    error; ``readout_incomplete{kind="fast_verify"}``), and a readout with no probability on
    its labels under ``fast.min_coverage`` 0 (``BOX_READOUT_NO_MASS``, unreadable, never a
    raise or a "no"); a run-on marks number (past a float's range) falls back, never
    raises; the partial readout (after a read verify only, the yesno rule at its boundary,
    refused → unset); at most 5 calls per attempt;
    each step shown its examples as a reasoned loop is (ZT-603 phase 7b, D — every guided
    call logged); the refusals (no fast block, an unknown mode);
    ``llm_bbox_attempts{outcome, mode}`` per mode; a reasoned loop's records and labels
    unchanged.
  * **The request** (``options.boxes.mode``; the object itself is ``test_box_loop_options.py``'s)
    — the ``BoxMode`` pin; ``options_used.boxes.mode`` (``"reasoned"`` when unset); fast takes
    every ``reference.boxes`` step and ``text`` as a reasoned loop does — sent true or false, an
    env-default step resolving to the default (ZT-603 phase 7b, D: ``ReferenceBoxes.resolve``
    forces nothing); ``BOX_MODE_NO_FAST_BLOCK`` from each model source with the
    fast-capable vision ids (none: ``READOUT_NONE_CAPABLE``) and its order against the text-only
    refusal; fast beside every scoring mode, refine, verify_partial, a label yesno, ``score:
    false``; the box mode is identity (``_same`` conflicts, ``_same_question`` keeps a fast job's
    answer off a reasoned criterion); ``POST /references`` takes a fast loop on a fast-capable
    model; the creation job keeps a sent loop (``_criteria_to_run``); a reference criterion keeps
    its loop and drops its reference.
  * **Wiring** (``analysis/llm_eval.py``) — the pipeline hands the loop ``box_mode`` and
    ``max_attempts`` from ``box_loop_settings`` after a reasoned, fast or adaptive score; the gate
    is unchanged; a fast loop whose model lost its fast block at run time is skipped with a
    WARNING; ``localization.references``' note (the guide's own, then every step off) — the same
    in both box modes.

If a reasoned prompt changes ON PURPOSE, regenerate the hashes from the code and
say so in the change.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import pathlib
import random
import subprocess
import sys
import typing
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import yaml
from prometheus_client import REGISTRY as PROMETHEUS
from pydantic import ValidationError

from common.logprobs import OptionReadout
from common import validation
from common.vision import PageGeometry

import config
from api import criterion_options
from api.criterion_options import box_loop_settings, identity
from api.schemas import AssessRequest, CriterionInput
from inference import calling, exceptions, transport
from inference import measurement as inference_measurement
from inference import metrics as inference_metrics
from inference import naming as inference_naming
from inference import reading as inference_reading
from llm import answers as llm_answers
from llm import boxes as llm_boxes
from llm import confidence as llm_confidence
from llm import prompts as llm_prompts
from llm.prompts import BoxExample, build_bbox_prompt, build_marks_prompt, build_verify_prompt
from models.registry import DEFAULT_PATH, get_registry, load_registry, parse_registry, use_registry
from prompt import wording as prompt_wording
from scoring import settings as scoring_settings
from test_llm_box_marks import LINES
from units import answering
from units import judging as units_judging
from usage import ledger
from vocabulary import modality, taxonomy


def _sorted_hash(obj) -> str:
    """``test_reference_prompts._hash``: sha256 of ``json.dumps(sort_keys=True)``."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _ordered_hash(obj) -> str:
    """sha256 of ``json.dumps`` WITHOUT ``sort_keys``: the body's key order is pinned too."""
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode("utf-8")).hexdigest()


@pytest.fixture(scope="module")
def checked_in():
    """The checked-in models.yaml (its entries' bodies are what is pinned)."""
    return load_registry()


# ---------------------------------------------------------------------------
# REASONED_BOX_PINS — captured on 6aa0851, before any phase-4 edit
# ---------------------------------------------------------------------------

_FEEDBACK = [
    "you answered bbox: null — you said the feature is not visible in this image",
    "your previous box [0, 0, 1000, 1000] covered 100% of the image — a full-frame "
    "box is not a location; try again, smaller",
]
_BUILDERS = {"bbox": build_bbox_prompt, "verify": build_verify_prompt, "marks": build_marks_prompt}
_COMPOSITE = {"criterion": "the amount due", "verdict": "PASS", "image_b64": "UEFTUw=="}
_CROP = {"criterion": "the amount due", "verdict": "PASS", "image_b64": "Q1JPUA==", "crop": True}
_TEXT = "AMOUNT DUE $193.33"

# (model id, builder, args, kwargs — "FEEDBACK" stands for _FEEDBACK —, examples
# (BoxExample kwargs; [] = unguided), sort_keys hash, key-order hash). The calls are
# BBOX_GOLDEN, VERIFY_GOLDEN, MARKS_GOLDEN and VERIFY_PARTIAL_GOLDEN
# (test_reference_prompts.py) on every vision entry, then the guided calls on the
# default model (muse-glimmer).
REASONED_BOX_PINS = [
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', "the utility's logo"), {}, [],
     '1fe9d673df1ef986c272c50dd18e0827e1a423a7606c8332024c14b25f9debe5',
     '9a459a1968aa2cb016f0f79e5491fe094522eb5c7e81545d2651df705557edd3'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', "the utility's logo"), {'gridlines': True, 'grid_step': 100}, [],
     '17bb85f3533253e8930136410e0cc24e42ad13bc182851293f7aaf5be31cf88a',
     'c147b559d2e52a6c82718ff6ea4b607b92c9257e0ffc00b09370c3b1ab1c615c'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100, 'zoomed': True}, [],
     'be1f6f141362c265c5f7d0afde85d802e9d911835a418dcfa68ccf79335382b6',
     '1b35d3d4e2a88210696f10f9decb56ebde9e88f87a8fc04326fde526b2e23725'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', 'the account number'), {'feedback': 'FEEDBACK', 'gridlines': True, 'grid_step': 50}, [],
     '1fbf1f3206e5531990317592c30a280fcca24e851184163bde238c1908da4fd8',
     '4d68950d0fd2315f6d2aabffb1502b4d393b6b448301ca7e868ac11a04bd836e'),
    ('muse-glimmer', 'verify', ('ZmFrZQ==', "the utility's logo"), {}, [],
     '0210b15fa5b5cf05a6f4076e89e8561d05a85910773164d4e1ca1dd893f39e08',
     'acc1744bd9bf37ddbf028ac57239b26a0de9fc4f43944263ba79156f4c0955fa'),
    ('muse-glimmer', 'marks', ('ZmFrZQ==', 'the amount due'), {'marks': 12}, [],
     '8545b8b32e3ea0598f1e4d408a3a43788c0e5508255f7157d161a546412c64ba',
     '44b88c29d786f93cda5dc114634c0fe1e9dc933d0eab7f4aad1871e180acc4fc'),
    ('muse-glimmer', 'marks', ('ZmFrZQ==', 'the account number'), {'marks': 5, 'feedback': 'FEEDBACK'}, [],
     'abf29dd2f2a959fc27b1606759052eb8e4ad4c0c5ed698f2f4f5f69589c81ce9',
     '4b7170d6bcaff911feffe71b0d580979f17c24f92b4f09d1c0316f0c3f2f7483'),
    ('muse-glimmer', 'verify', ('ZmFrZQ==', 'the amount due'), {'partial': True}, [],
     '5f42ee819b04498b2f50adcf9be873aad365014f06b1bcc21e4775e3294fd602',
     'bf3589145e0d177dd903ea5feea4d1662c6577c81ad0efbaa16201325adc06a9'),
    ('qwen2.5-vl', 'bbox', ('ZmFrZQ==', "the utility's logo"), {}, [],
     '2f9fadb3d329a95f5b48b31ba9f7a345515b578134140e9d95263350e806f8f4',
     '6e703f700dda2e3ef76d6c82812a678e3fbbd18266e4cf4572d32d8ec8614fe8'),
    ('qwen2.5-vl', 'bbox', ('ZmFrZQ==', "the utility's logo"), {'gridlines': True, 'grid_step': 100}, [],
     'cb8e67f24a67391d07fa991104b1d8a8576cd963b56da6461b6cd082c96293d7',
     'b9c88f28e11eabd0d2a8ed7aa661f5d31d7a06390f88013da6490a10308b4169'),
    ('qwen2.5-vl', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100, 'zoomed': True}, [],
     'aaa9e5b2ac8da410ecafc0681af0bdb1bab81b8a68c63e8b307de0edfd4278cc',
     '11e3284cc94e35aaeaade997257ec3462c3ea93838f90ff3ae57aea367009803'),
    ('qwen2.5-vl', 'bbox', ('ZmFrZQ==', 'the account number'), {'feedback': 'FEEDBACK', 'gridlines': True, 'grid_step': 50}, [],
     'b0fe8b3f19ed3c5f320af5629b0827121a0b68ba69b0a53241cebfbd5039df3e',
     'e1d14c32da6eca110e70ad04c7275c6eb0651c7b335a2d2b22d7bdece21cb4fa'),
    ('qwen2.5-vl', 'verify', ('ZmFrZQ==', "the utility's logo"), {}, [],
     'b0b137a54b854e60e884d29f87e83873a2745d55945137a4491ed283061420c1',
     'd550d20958977550b3b3284ebc25ef123800313a1e06d5586ede3c7c0fc1de95'),
    ('qwen2.5-vl', 'marks', ('ZmFrZQ==', 'the amount due'), {'marks': 12}, [],
     'b35ce2cc49c570e01dd7b6690a6b189e10941c0588502c608611a658e5ba1d61',
     '9dd404a1b112800c5a503abeed796c9f17dbfb1a9656f54fbfae8941fcdf04b4'),
    ('qwen2.5-vl', 'marks', ('ZmFrZQ==', 'the account number'), {'marks': 5, 'feedback': 'FEEDBACK'}, [],
     '404f5ee7710a39ed5e800888e3503bcc83db14d50853a3d5496a5e17de1700ee',
     '2783e019f0534ef78dd7003f04fa71a6225041bd55b2770afc6013d7f1b880a1'),
    ('qwen2.5-vl', 'verify', ('ZmFrZQ==', 'the amount due'), {'partial': True}, [],
     '5d13e4a7dec3b0aa6cf28e6d7d1d6c299a909d90744baf386d353ad23283edae',
     '35b40643abedccb3dc0e6be0f54296c704594261f3e32aea65bbab8e33b3c963'),
    ('qwen3.8-solo', 'bbox', ('ZmFrZQ==', "the utility's logo"), {}, [],
     'f93e4fa811e68d7b645955f47524153ee3f80616b62650a5a98f11d5d0154c32',
     '414356ab5e5ec3d810b3310500f2ff5ce112538da1b4cb53869bd91a8a8a5360'),
    ('qwen3.8-solo', 'bbox', ('ZmFrZQ==', "the utility's logo"), {'gridlines': True, 'grid_step': 100}, [],
     '6aa110a06e2f5d67427342ed3111e13a0264ed3743b28e2578811c38649cd698',
     'a2aa4bda9139107cd047e4a360efe88bc08263b5c76f8377bb2d14d8f2151eaf'),
    ('qwen3.8-solo', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100, 'zoomed': True}, [],
     'cf749a9b0e5ae851bd0c8883c279b5722e47404be9012b0613ad19e6f5e73cb1',
     '7687cd7b7c8f3e52c7a5bab7adbc74441a90e941365b3c4ec8062064ccaf0f8e'),
    ('qwen3.8-solo', 'bbox', ('ZmFrZQ==', 'the account number'), {'feedback': 'FEEDBACK', 'gridlines': True, 'grid_step': 50}, [],
     'c6d6e70adbaf64d9771b6cd3bcc81c54aefeb8efd75c4c1aa727eff5939169cc',
     'c70b312942a0da2d1acef5b113e2bef5a321a688a7207d92e35fe34fc9a3b3b0'),
    ('qwen3.8-solo', 'verify', ('ZmFrZQ==', "the utility's logo"), {}, [],
     '052b1b921d8cdfcf4073eecf346d772d08deb34125c6b1ff3b36bae51aba4168',
     'bbe5247aaad8cdfaa879cdb1fc18fcd97779686f536ac0a925cc5ccc1cb8ac8d'),
    ('qwen3.8-solo', 'marks', ('ZmFrZQ==', 'the amount due'), {'marks': 12}, [],
     'bbab291fbacc190508d63da0a6425cc677a3fbf4629338fd8ab389a0bd1147de',
     '242f8abcfc8856cb12d40e388b01ec6f9200610a1a1488fcd166df56774bf704'),
    ('qwen3.8-solo', 'marks', ('ZmFrZQ==', 'the account number'), {'marks': 5, 'feedback': 'FEEDBACK'}, [],
     'fab7138be82d84ddf00e9afcefa3606424734c115558dc06ffced6afcf471fd7',
     '416bd46526bb818b77f5cb3b9b643de82f23920f9e595a90e9a93e16292b7a95'),
    ('qwen3.8-solo', 'verify', ('ZmFrZQ==', 'the amount due'), {'partial': True}, [],
     '700ab19714f53198303ef00e7402bc81f0583d341dc070d17e8be671d0b6c4dc',
     '352f57d43502cc6a39d3c42e6d9df191f860d040417f98bad0d776b4fd8352d0'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100}, [_COMPOSITE],
     '36cc7353cfc8130e83e037d4e920b50fbb290b02b9ebf388ecf6b95a55b374cd',
     '7b00556258437d511c3793dea7a0d0d33566a9fb28d22c72f28f59a63ebeb469'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100, 'zoomed': True}, [_CROP],
     '57eb4024c875fa02294a676dd2d06f1c3f2a9fddeda8efeae8f4209d2b375131',
     '1fd9d30175c139d97ef54b6f3984fb836c18df14e0d63f07a5b1ea9cab539e73'),
    ('muse-glimmer', 'marks', ('ZmFrZQ==', 'the amount due'), {'marks': 12}, [_CROP],
     '2e12130484042d436f6a6ec7239b6dd71ff3983d9399d80ba5f4b72be141df23',
     '88d22416ba104e55013ed905b8ab86dffb8041459ee5ae0ba3e7fb9d8030bba7'),
    ('muse-glimmer', 'verify', ('ZmFrZQ==', 'the amount due'), {}, [_CROP],
     'cc68edcaa6b1940601c2135f7e298a39b9d77c158950fdde91602ae84cafa5ea',
     'e644c5ea9a29b17c7afc3a4765457793aadfcd1759f57dc1068484d81f4d5d67'),
    ('muse-glimmer', 'verify', ('ZmFrZQ==', 'the amount due'), {'partial': True}, [_CROP],
     '225b63f6f3ecde9b11f81b0956ec961d2bb0288e98acdc8450d479db39b816e0',
     '3d0fabd1e97b35c829a49388a3ef1ff7e9b452ea3db4d83d51cf7720479555d6'),
    ('muse-glimmer', 'bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100}, [{**_COMPOSITE, 'text': _TEXT}],
     '3e5f0a9efc286c1d82addd98eb1029a63db8ce102e8529cc80efa1873f23ff35',
     'e5cdc13647be0494fc7c39d8d114bb42613f1d8d21e399acedd7ffe769cdb54c'),
    ('muse-glimmer', 'verify', ('ZmFrZQ==', 'the amount due'), {}, [{**_CROP, 'text': _TEXT}],
     'b0923f12024ddefc9f4f8c6414216423cda6693b4bdb499de22d720ab309fb66',
     '2c1a9eca3f7f89804f8f31aaee6be6a28bbe2cf1396b403af3c1c84cb8801f2d'),
]


def _kwargs(kwargs: dict) -> dict:
    return {k: (_FEEDBACK if v == "FEEDBACK" else v) for k, v in kwargs.items()}


def test_the_pins_cover_every_vision_entry(checked_in):
    vision = {mid for mid, spec in checked_in.models.items() if spec.vision}
    assert {pin[0] for pin in REASONED_BOX_PINS} == vision
    assert checked_in.default_id in vision
    guided = [pin for pin in REASONED_BOX_PINS if pin[4]]
    assert guided and {pin[0] for pin in guided} == {checked_in.default_id}


@pytest.mark.parametrize(
    "model_id, builder, args, kwargs, examples, by_key, in_order", REASONED_BOX_PINS)
def test_every_reasoned_box_prompt_and_body_is_byte_identical(
        checked_in, model_id, builder, args, kwargs, examples, by_key, in_order):
    spec = checked_in.get(model_id)
    call = dict(_kwargs(kwargs), model=spec)
    if examples:
        call["references"] = [BoxExample(**e) for e in examples]
    prompt = _BUILDERS[builder](*args, **call)
    assert _sorted_hash(prompt) == by_key
    assert _ordered_hash(prompt) == in_order
    if not examples:
        # No examples, None or [] is the same request (test_reference_prompts.py).
        assert _ordered_hash(_BUILDERS[builder](*args, **call, references=[])) == in_order


# ---------------------------------------------------------------------------
# The loop's reject sentences — the retry's prompt (pinned on 6aa0851's literals)
# ---------------------------------------------------------------------------

# name → (the fixed values it is formatted with, sha256 of the formatted sentence).
SENTENCE_PINS = {
    'BOX_ASK_NO_ANSWER': ({},
        'cdd496201d97e3951b73ac73480e361cee0889ac4e2d0d1eb1528e72bf955ec7'),
    'BOX_REFINE_NO_ANSWER': ({},
        'c997a9419a11eb8912cd1f4e3c9c312cc4931f9aea8ce58a98a7d139258bc560'),
    'BOX_REFINE_UNUSABLE': ({},
        '3bbd86cdbef72232435c4e2669c8ee17791e2692a406546e719a6ea89bb74411'),
    'BOX_REFINE_NO_CROP': ({},
        'e556e75c7288cbfa1778369f3340e34b145974c72e8c3310e57a270898a439fd'),
    'BOX_VERIFY_NO_CROP': ({},
        'cfe6a1ee501aad31e99f3e217d31f6f4b3ffec605ad1d8de1a88ec090f4a37ca'),
    'MARKS_NO_ANSWER': ({},
        '5ba74d62b13c474f78bd71d98914afdfba96f9088bb5b2359469fad3a9a3464f'),
    'BOX_VERIFY_REJECT': ({'box': '[100, 200, 300, 400]', 'name': 'has solar panels', 'score': 3},
        '986238be14a229d3f0b04b9999e34477b69a3e34548338801c5ab0a2ec160873'),
}

GEOMETRY = PageGeometry(page=0, width=800, height=1200, working_scale=0.5)
GOOD_BOX = [100, 200, 300, 400]


class _Scripted:
    """A ``call_model_json`` stand-in answering from a list, in order."""

    def __init__(self, answers):
        self.answers = list(answers)

    async def __call__(self, prompt, *, label="", model=None):
        return self.answers.pop(0) if self.answers else None


def _loop(monkeypatch, answers, *, page, working=None, refine=False):
    monkeypatch.setattr(calling, "call_model_json", _Scripted(answers))
    _, loc = asyncio.run(llm_boxes.locate_criterion(
        "has solar panels", image_b64="ZmFrZQ==", original_image=page, geometry=GEOMETRY,
        working_image=working, gridlines=False, refine=refine, max_attempts=1,
    ))
    return loc.attempts[0]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _page():
    return np.full((GEOMETRY.height, GEOMETRY.width, 3), 200, dtype=np.uint8)


def _working():
    return np.full((GEOMETRY.height // 2, GEOMETRY.width // 2, 3), 200, dtype=np.uint8)


def test_the_loops_reject_sentences_are_byte_identical(monkeypatch):
    """Each sentence as the loop writes it (``reject`` / ``refine_reject`` / the
    marks pass's ``why``) — what the next attempt's prompt quotes."""
    written = {
        "BOX_ASK_NO_ANSWER": _loop(monkeypatch, [None], page=_page()).reject,
        "BOX_VERIFY_REJECT": _loop(
            monkeypatch, [{"bbox": GOOD_BOX}, {"score": 3, "reason": "roof tiles"}],
            page=_page()).reject,
        "BOX_REFINE_NO_ANSWER": _loop(
            monkeypatch, [{"bbox": GOOD_BOX}, None, {"score": 8, "reason": "panels"}],
            page=_page(), working=_working(), refine=True).refine_reject,
        "BOX_REFINE_NO_CROP": _loop(
            monkeypatch, [{"bbox": GOOD_BOX}], page=None, working=_working(),
            refine=True).refine_reject,
        "BOX_VERIFY_NO_CROP": _loop(monkeypatch, [{"bbox": GOOD_BOX}], page=None).reject,
        "MARKS_NO_ANSWER": llm_boxes.parse_marks(None, 3)[1],
    }
    assert SENTENCE_PINS["BOX_VERIFY_REJECT"][0] == {
        "box": "[100, 200, 300, 400]", "name": "has solar panels", "score": 3}
    for name, text in written.items():
        assert _sha(text) == SENTENCE_PINS[name][1], name


@pytest.mark.parametrize("name", sorted(SENTENCE_PINS))
def test_the_moved_reject_sentences_are_the_bases_literals(name):
    """Each sentence now lives in config.py (§ The loop's reject sentences), the same bytes
    as the base's inline literal — ``BOX_REFINE_UNUSABLE`` too, which no path reaches today
    (``validate_bbox`` always names a reason)."""
    fixed, digest = SENTENCE_PINS[name]
    assert _sha(getattr(config, name).format(**fixed)) == digest


# ---------------------------------------------------------------------------
# config.py — the box mode's values and the fast marks ceiling
# ---------------------------------------------------------------------------


def test_the_box_modes():
    assert config.BOX_MODES == ("reasoned", "fast")
    assert config.DEFAULT_BOX_MODE == "reasoned"


def _ceiling_in_a_child(value):
    """``config.LLM_BBOX_FAST_MARKS_MAX_TOKENS`` as a fresh process reads it (the env var is
    read once, at import), with the variable set to ``value`` (None: unset)."""
    env = dict(os.environ)
    env.pop(config.LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV, None)
    if value is not None:
        env[config.LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV] = value
    out = subprocess.run(
        [sys.executable, "-c", "import config; print(config.LLM_BBOX_FAST_MARKS_MAX_TOKENS)"],
        cwd=pathlib.Path(config.__file__).parent, env=env, capture_output=True, text=True,
        check=True,
    )
    return int(out.stdout.strip())


def test_the_fast_marks_ceiling_defaults_to_24_with_a_floor_of_2():
    assert config.LLM_BBOX_FAST_MARKS_MAX_TOKENS_ENV == "CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS"
    assert _ceiling_in_a_child(None) == 24
    assert _ceiling_in_a_child("40") == 40
    assert _ceiling_in_a_child("1") == 2
    assert _ceiling_in_a_child("0") == 2


# ---------------------------------------------------------------------------
# FAST_BOX_GOLDEN — the fast box prompts on qwen3.8-solo
# ---------------------------------------------------------------------------

# (builder, args, kwargs — "FEEDBACK" stands for _FEEDBACK —, sort_keys hash, key-order
# hash), each built with model=qwen3.8-solo, style="fast". Captured when built (ZT-603 phase
# 4, step 4); the wording is what the box probe sent (2026-11-18). Change on purpose.
FAST_BOX_GOLDEN = [
    ('bbox', ('ZmFrZQ==', "the utility's logo"), {},
     'aa546e2285a50201e36acba02bf09b051293206742045a7b673ca56599a6864d',
     '0af08827bd8601755a12f7bdd79a5a74e4a1daf04090156cc738b3a19a2ea8b6'),
    ('bbox', ('ZmFrZQ==', 'the account number'), {'feedback': 'FEEDBACK', 'gridlines': True, 'grid_step': 50},
     '59805e395af332911e75010a815298e558a2303196a3b5f9a1c526c01dc7f403',
     'a9ba3398a7d971a26b9c5566e5fe162774f719352bbc0a6a7b47d0d9a4b3d341'),
    ('bbox', ('ZmFrZQ==', 'the amount due'), {'gridlines': True, 'grid_step': 100, 'zoomed': True},
     '1ec8459481526700ee9d5a00453d5cd93e29fd717f9c4f3e69f66c62e97d1038',
     '04cea3ea4a57d92d702bfea31934e77a2af2b88f9359d42164195e26216da417'),
    ('marks', ('ZmFrZQ==', 'the amount due'), {'marks': 12},
     '13735381e250b86a9f6a87a8c35df3ecbe24ca57b6ca48ed2ce01981f676c3b3',
     '9c7737379c7c5d44873a0f78dfb39b19470ab59aaf19b83b7b59174fcbef94e5'),
    ('marks', ('ZmFrZQ==', 'the account number'), {'marks': 5, 'feedback': 'FEEDBACK'},
     '41adb7e5719a6dce2505e377bc287518c20c0401b627c092517a1730ce8add87',
     'ecd51c85c243879ccc144f7da1acdb6ddfb806f7d417811f6070a5ef8b732877'),
    ('verify', ('ZmFrZQ==', 'the amount due'), {},
     'd66364da46cf277b809b06440fe1e3cae58a9baec5f68fdbc1ee639c3b31eb2b',
     'b7c0903aed638c5138157408b0da41eb614185559f6110044e3230ed07168a58'),
    ('verify', ('ZmFrZQ==', 'the amount due'), {'question': 'partial'},
     'f851fa9f06ac14d6499c6eb86bb7ab0159d62cc741f38004e963ad63ea11359b',
     '732c8011a7bcd8e184aae3f2cb1267d99c0999d5f5a54a31c3528663d8e986d9'),
]


@pytest.fixture(scope="module")
def solo(checked_in):
    return checked_in.get("qwen3.8-solo")


def _without_verify(model_id: str):
    """``model_id``'s checked-in entry with its ``fast.calibration.verify`` taken away — the box
    loop's fast verify read raw, as before ZT-603 phase 5 fitted the leaf; every other key as
    checked in (``test_hits_answers._without_prefill``'s way)."""
    data = yaml.safe_load(DEFAULT_PATH.read_text(encoding="utf-8"))
    data["models"][model_id]["fast"]["calibration"].pop("verify")
    return parse_registry(data, path=DEFAULT_PATH).get(model_id)


@pytest.fixture(scope="module")
def unset_solo():
    """qwen3.8-solo as checked in without its verify leaf: the raw band rule."""
    return _without_verify("qwen3.8-solo")


@pytest.mark.parametrize("builder, args, kwargs, by_key, in_order", FAST_BOX_GOLDEN)
def test_the_fast_box_prompts_are_pinned(solo, builder, args, kwargs, by_key, in_order):
    prompt = _BUILDERS[builder](*args, **_kwargs(kwargs), model=solo, style="fast")
    assert _sorted_hash(prompt) == by_key
    assert _ordered_hash(prompt) == in_order


@pytest.mark.parametrize("kwargs", [
    {}, {"feedback": "FEEDBACK", "gridlines": True, "grid_step": 50},
    {"gridlines": True, "grid_step": 100, "zoomed": True},
])
def test_the_fast_ask_is_the_reasoned_ask_with_reasoning_off(solo, kwargs):
    """The same messages byte for byte (qwen3.8-solo has no system_line), the same body keys
    in the same order; only chat_template_kwargs differs: the reasoning key gone,
    fast.chat_template_kwargs last. response_format and max_tokens.box kept; no logprobs."""
    reasoned = build_bbox_prompt("ZmFrZQ==", "the amount due", **_kwargs(kwargs), model=solo)
    fast = build_bbox_prompt("ZmFrZQ==", "the amount due", **_kwargs(kwargs), model=solo,
                             style="fast")
    assert fast["messages"] == reasoned["messages"]
    assert list(fast) == list(reasoned)
    assert list(fast)[-1] == "chat_template_kwargs"
    assert solo.reasoning["key"] in reasoned["chat_template_kwargs"]
    assert fast["chat_template_kwargs"] == dict(solo.fast.chat_template_kwargs)
    assert fast["response_format"] == reasoned["response_format"] == {"type": "json_object"}
    assert fast["max_tokens"] == reasoned["max_tokens"] == solo.max_tokens["box"]
    assert "logprobs" not in fast and "n" not in fast
    assert {k: v for k, v in fast.items() if k != "chat_template_kwargs"} == {
        k: v for k, v in reasoned.items() if k != "chat_template_kwargs"}


def test_the_fast_marks_and_verify_bodies(solo):
    marks = build_marks_prompt("ZmFrZQ==", "the amount due", marks=12, model=solo, style="fast")
    visible = build_verify_prompt("ZmFrZQ==", "the amount due", model=solo, style="fast")
    partial = build_verify_prompt("ZmFrZQ==", "the amount due", model=solo, style="fast",
                                  question="partial")
    messages = [{"role": "user", "content": "x"}]
    for body, tokens in ((marks, config.LLM_BBOX_FAST_MARKS_MAX_TOKENS), (visible, 1), (partial, 1)):
        expected = solo.fast_body(messages, max_tokens=tokens)
        assert list(body) == list(expected)
        assert {k: v for k, v in body.items() if k != "messages"} == {
            k: v for k, v in expected.items() if k != "messages"}
        assert "response_format" not in body and body["logprobs"] is True
    assert marks["max_tokens"] == 24
    # The marks ask: MARKS_SYSTEM_ROLE alone, the head shared with the reasoned prompt.
    assert marks["messages"][0]["content"] == config.MARKS_SYSTEM_ROLE
    text = marks["messages"][1]["content"][-1]["text"]
    assert text == config.FAST_MARKS_PROMPT.format(
        attached="the attached image", crop_is="This image is", this_image="this image",
        name="the amount due", count=12, feedback="")
    assert config.MARKS_PROMPT.startswith(config.MARKS_PROMPT_HEAD)
    assert config.FAST_MARKS_PROMPT.startswith(config.MARKS_PROMPT_HEAD)
    assert text.endswith("answer 0.\n\nAnswer with the mark number(s) only, separated by "
                         "commas — e.g. 12, or 12, 13 — and nothing else.")


def test_the_two_verify_readouts_share_the_system_prompt_and_the_image(solo):
    visible = build_verify_prompt("Q1JPUA==", "the amount due", model=solo, style="fast")
    partial = build_verify_prompt("Q1JPUA==", "the amount due", model=solo, style="fast",
                                  question="partial")
    assert visible["messages"][0] == partial["messages"][0]
    assert visible["messages"][0]["content"] == (
        f"{config.VERIFY_SYSTEM_ROLE} {prompt_wording.FAST_SYSTEM_LINE}")
    assert [p["type"] for p in visible["messages"][1]["content"]] == ["image_url", "text"]
    assert visible["messages"][1]["content"][0] == partial["messages"][1]["content"][0]
    assert visible["messages"][1]["content"][1] != partial["messages"][1]["content"][1]


def test_the_fast_scale_is_the_anchors_on_digits(solo):
    text = build_verify_prompt("Q1JPUA==", "the amount due", model=solo,
                               style="fast")["messages"][1]["content"][-1]["text"]
    assert text.startswith(config.VERIFY_QUESTION.format(name="the amount due")
                           + config.VERIFY_CROP_NOTE + "Score 0-9:\n")
    lines = [f"  {score - scoring_settings.FAST_SCORE_OFFSET} = {phrase}"
             for score, phrase in config.VERIFY_SCALE_ANCHORS]
    assert lines == ["  9 = clearly and unmistakably visible", "  6 = visible",
                     "  3 = something that might be it, but you are not sure",
                     "  0 = not visible at all"]
    assert "\n".join(lines) + "\n\n" + config.FAST_VERIFY_ANSWER in text
    assert text.endswith(config.FAST_VERIFY_ANSWER)
    # The reasoned scale is the same anchors, right-aligned on 1-10.
    reasoned = build_verify_prompt("Q1JPUA==", "the amount due",
                                   model=solo)["messages"][1]["content"][-1]["text"]
    assert ("Score 1-10:\n  10 = clearly and unmistakably visible\n   7 = visible\n"
            "   4 = something that might be it, but you are not sure\n"
            "   1 = not visible at all\n\n") in reasoned


def test_the_partial_answer_is_the_default_yesno_label():
    assert llm_prompts._PARTIAL_ANSWER == llm_answers.resolve(
        {"type": "label", "kind": "yesno"}, criterion_type="llm")
    assert answering.kind_of(llm_prompts._PARTIAL_ANSWER) == "yesno"
    assert [item["label"] for item in llm_answers.labels_of(llm_prompts._PARTIAL_ANSWER)] == list(
        taxonomy.YESNO_LABELS)


def _partial_text(spec) -> str:
    return build_verify_prompt("Q1JPUA==", "the amount due", model=spec, style="fast",
                               question="partial")["messages"][1]["content"][-1]["text"]


def test_the_partial_readouts_letters_are_the_schemes(solo):
    scheme = llm_answers.readout_scheme(llm_prompts._PARTIAL_ANSWER, solo.fast)
    assert scheme.kind == "letters" and scheme.symbols == ("A", "B")
    text = _partial_text(solo)
    assert text == (
        config.VERIFY_CROP_NOTE + config.FAST_VERIFY_PARTIAL_QUESTION.format(name="the amount due")
        + "\n\n" + config.LABEL_HEADINGS["yesno"] + "\n"
        + config.FAST_LABEL_LINE.format(symbol="A", label="yes") + "\n"
        + config.FAST_LABEL_LINE.format(symbol="B", label="no") + "\n\n"
        + config.FAST_LABEL_INSTRUCTION["letters"])


def test_another_alphabet_writes_its_own_letters(registry):
    spec = registry.get("xyz")
    scheme = llm_answers.readout_scheme(llm_prompts._PARTIAL_ANSWER, spec.fast)
    assert scheme.symbols == ("X", "Y")
    text = _partial_text(spec)
    assert "  X = yes\n  Y = no\n" in text and "  A = yes" not in text


MARKER = "<|think_on|>"


def test_the_fast_prompts_strip_the_markers_from_the_name_and_the_feedback(solo):
    assert MARKER in solo.fast.strip_markers
    feedback = [f"{MARKER} the crop of your previous box [1, 2, 3, 4] did not show it"]
    marked = f"the amount due {MARKER}"
    for builder, kwargs in (
        (build_bbox_prompt, {"feedback": feedback, "gridlines": True, "grid_step": 100}),
        (build_marks_prompt, {"marks": 5, "feedback": feedback}),
        (build_verify_prompt, {}),
        (build_verify_prompt, {"question": "partial"}),
    ):
        fast = builder("ZmFrZQ==", marked, **kwargs, model=solo, style="fast")
        assert MARKER not in json.dumps(fast, ensure_ascii=False)
        clean = {k: ([line.replace(MARKER, "") for line in v] if k == "feedback" else v)
                 for k, v in kwargs.items()}
        assert fast == builder("ZmFrZQ==", marked.replace(MARKER, ""), **clean, model=solo,
                               style="fast")
    # The reasoned prompts strip nothing (their bytes are pinned).
    reasoned = build_bbox_prompt("ZmFrZQ==", marked, feedback=feedback, model=solo)
    assert json.dumps(reasoned, ensure_ascii=False).count(MARKER) == 2


def test_the_fast_box_prompts_refuse(checked_in, solo):
    muse = checked_in.get("muse-glimmer")
    example = [BoxExample(criterion="the amount due", verdict="PASS", image_b64="UEFTUw==",
                          crop=True)]
    calls = [
        (build_bbox_prompt, {}),
        (build_marks_prompt, {"marks": 5}),
        (build_verify_prompt, {}),
    ]
    for builder, kwargs in calls:
        # ZT-603 phase 7b, D: a fast step takes examples (FAST_BOX_GUIDED_GOLDEN pins them).
        guided = builder("ZmFrZQ==", "x", **kwargs, model=solo, style="fast", references=example)
        assert guided["messages"][1]["content"][0]["text"] == example[0].caption()
        with pytest.raises(ValueError, match="no fast block"):
            builder("ZmFrZQ==", "x", **kwargs, model=muse, style="fast")
        with pytest.raises(ValueError, match="no fast block"):
            builder("ZmFrZQ==", "x", **kwargs, style="fast")      # the registry default
        with pytest.raises(ValueError, match="style must be"):
            builder("ZmFrZQ==", "x", **kwargs, model=solo, style="adaptive")
        # An empty list is no references.
        builder("ZmFrZQ==", "x", **kwargs, model=solo, style="fast", references=[])
    with pytest.raises(ValueError, match="never partial=True"):
        build_verify_prompt("ZmFrZQ==", "x", model=solo, style="fast", partial=True)
    with pytest.raises(ValueError, match="fast verify's second readout"):
        build_verify_prompt("ZmFrZQ==", "x", model=solo, question="partial")
    with pytest.raises(ValueError, match="question must be"):
        build_verify_prompt("ZmFrZQ==", "x", model=solo, style="fast", question="cut")
    # style="reasoned" spelled out is the default request.
    assert build_verify_prompt("ZmFrZQ==", "x", model=muse, style="reasoned") == (
        build_verify_prompt("ZmFrZQ==", "x", model=muse))


# ---------------------------------------------------------------------------
# models/ — ModelSpec.body(reasoning=False) (models.runtime), Registry.box_fast_ids()
# (models.registry)
# ---------------------------------------------------------------------------


def _entry(url: str, served: str, **over) -> dict:
    entry = {
        "description": f"test model {served}",
        "url": url,
        "served_name": served,
        "vision": True,
        "max_images_per_prompt": 3,
        "reasoning": {"style": "none"},
        "max_tokens": {"score": 100, "box": 50, "select": 60, "describe": 70},
        "timeout_s": 5,
        "max_concurrent": 2,
        "text_char_budget": 1000,
    }
    entry.update(over)
    return entry


_FAST = {"chat_template_kwargs": {"enable_thinking": False}, "top_logprobs": 20}
REGISTRY = {
    "default": "vfast",
    "models": {
        "vfast": _entry("http://vfast:8000/v1/chat/completions", "vfast-model",
                        reasoning={"style": "chat_template_kwargs", "key": "reasoning_effort",
                                   "value": "low"},
                        extra_body={"chat_template_kwargs": {"foo": 1}, "top_p": 0.9},
                        fast=_FAST),
        "tfast": _entry("http://tfast:8000/v1/chat/completions", "tfast-model", vision=False,
                        max_images_per_prompt=0, fast=_FAST),
        "vslow": _entry("http://vslow:8000/v1/chat/completions", "vslow-model"),
        "locked": _entry("http://locked:8000/v1/chat/completions", "locked-model",
                         api_key_env="LOCKED_TEST_KEY", fast=_FAST),
        "xyz": _entry("http://xyz:8000/v1/chat/completions", "xyz-model",
                      fast={**_FAST, "alphabet": "XYZ"}),
    },
}


@pytest.fixture
def registry():
    return parse_registry(REGISTRY, env={})


def test_box_fast_ids_are_the_available_vision_entries_with_a_fast_block(registry, checked_in):
    assert registry.box_fast_ids() == ["vfast", "xyz"]
    # fast_ids (the scoring readout) also takes the text-only entry; neither takes the
    # unavailable one (its key unset) or the one without a fast block.
    assert registry.fast_ids() == ["vfast", "tfast", "xyz"]
    assert not registry.get("locked").available
    assert checked_in.box_fast_ids() == ["qwen3.8-solo"]


def test_a_body_with_reasoning_off(registry):
    spec = registry.get("vfast")
    messages = [{"role": "user", "content": "x"}]
    on = spec.body(messages, "box")
    off = spec.body(messages, "box", reasoning=False)
    assert on == spec.body(messages, "box", reasoning=True)
    assert on["chat_template_kwargs"] == {"foo": 1, "reasoning_effort": "low"}
    # The entry's own kwargs without the reasoning key, the fast kwargs merged LAST.
    assert off["chat_template_kwargs"] == {"foo": 1, "enable_thinking": False}
    assert list(off["chat_template_kwargs"]) == ["foo", "enable_thinking"]
    assert list(off) == list(on) == ["model", "messages", "max_tokens", "response_format",
                                     "top_p", "chat_template_kwargs"]
    assert {k: v for k, v in off.items() if k != "chat_template_kwargs"} == {
        k: v for k, v in on.items() if k != "chat_template_kwargs"}
    with pytest.raises(ValueError, match="no fast block"):
        registry.get("vslow").body(messages, "box", reasoning=False)
    for kind in ("score", "answer", "select", "describe"):
        with pytest.raises(ValueError, match="reasoning off is the box loop's fast ask"):
            spec.body(messages, kind, reasoning=False)


# ---------------------------------------------------------------------------
# inference/ — the loop's labels and call kinds (inference.naming), call_written
# (inference.reading)
# ---------------------------------------------------------------------------

# Each loop step's call kind (llm.boxes._LABELS' steps), reasoned and fast.
_STEP_KINDS = {
    "reasoned": {"ask": "ask", "refine": "refine", "marks": "refine", "verify": "verify"},
    "fast": {"ask": "fast_ask", "refine": "fast_refine", "marks": "fast_refine",
             "verify": "fast_verify", "partial": "fast_verify"},
}


def test_the_loop_labels_and_their_call_kinds():
    assert set(llm_boxes._LABELS) == set(config.BOX_MODES)
    assert set(config.BOX_MODES) <= set(modality.PROMPT_STYLES)   # the box mode is the prompt style
    for mode, steps in llm_boxes._LABELS.items():
        assert set(steps) == set(_STEP_KINDS[mode])
        for step in steps:
            label = llm_boxes._label(mode, step, "has solar panels", 2)
            assert label == f"{steps[step]}/has solar panels#2"
            assert inference_naming.call_kind(label) == _STEP_KINDS[mode][step]
    # A reasoned criterion NAMED like a fast prefix keeps its reasoned kind (B1).
    for step in ("ask", "refine", "marks", "verify"):
        for name in ("fast/x", "bbox_fast/x", "verify_partial_fast/x"):
            assert inference_naming.call_kind(llm_boxes._label("reasoned", step, name, 1)) == (
                _STEP_KINDS["reasoned"][step])
    # None of the fast kinds is a scoring kind (nothing is measured).
    assert not {"fast_ask", "fast_refine", "fast_verify"} & inference_measurement._SCORING_KINDS


def test_call_kinds_list_each_kind_once():
    kinds = inference_naming.CALL_KINDS
    assert len(kinds) == len(set(kinds))
    assert kinds[-1] == "other"
    assert set(kinds) == {kind for _, kind in inference_naming._KIND_PREFIXES} | {"other"}
    assert kinds.index("verify") < kinds.index("fast_ask") < kinds.index("fast_refine") < (
        kinds.index("fast_verify"))


class _Rows:
    """A ``usage.ledger.usage_store`` stand-in: every ``llm_calls`` row ``_post`` writes."""

    def __init__(self):
        self.rows: list[dict] = []

    async def record(self, row):
        self.rows.append(row)
        return True


def _written_response(content, finish="stop", tokens=None) -> dict:
    """A greedy written completion; ``tokens`` ``[(token, p)]`` become its logprob entries
    (None: the response carries no logprobs)."""
    choice: dict = {"message": {"content": content}, "finish_reason": finish}
    if tokens is not None:
        choice["logprobs"] = {"content": [
            {"token": t, "logprob": math.log(p), "bytes": list(t.encode("utf-8")),
             "top_logprobs": [{"token": t, "logprob": math.log(p)}]}
            for t, p in tokens]}
    return {"model": "x", "choices": [choice], "usage": {"prompt_tokens": 700, "completion_tokens": 3}}


TWELVE_THIRTEEN = [("1", 0.99), ("2", 0.97), (",", 0.9), (" ", 0.95), ("1", 0.99), ("3", 0.8),
                   ("<|im_end|>", 0.999)]


def test_call_written_returns_what_was_written_posted_once(solo, monkeypatch):
    sent: list[dict] = []
    response = _written_response("12, 13", tokens=TWELVE_THIRTEEN)

    async def send(prompt):
        sent.append(prompt)
        return response

    store = _Rows()
    monkeypatch.setattr(transport, "_send", send)
    monkeypatch.setattr(ledger, "usage_store", store)
    ok = PROMETHEUS.get_sample_value("classifier_llm_calls_total",
                                     {"status": "success", "model": solo.id}) or 0.0
    prompt = build_marks_prompt("ZmFrZQ==", "the amount due", marks=12, model=solo, style="fast")
    written = asyncio.run(
        inference_reading.call_written(prompt, label="refine_marks_fast/x#1", model=solo))
    assert written.text == "12, 13" and written.finish_reason == "stop"
    assert [t for t, _ in written.tokens] == [t for t, _ in TWELVE_THIRTEEN]
    assert [p for _, p in written.tokens] == pytest.approx([p for _, p in TWELVE_THIRTEEN])
    assert isinstance(written.tokens, tuple) and isinstance(written.tokens[0], tuple)
    assert sent == [prompt]
    assert "logprobs" not in response["choices"][0]           # the payload dropped once read
    assert [(r["kind"], r["label"], r["max_tokens"]) for r in store.rows] == [
        ("fast_refine", "refine_marks_fast/x#1", config.LLM_BBOX_FAST_MARKS_MAX_TOKENS)]
    assert PROMETHEUS.get_sample_value("classifier_llm_calls_total",
                                       {"status": "success", "model": solo.id}) == ok + 1


def test_call_written_without_logprobs_or_content(solo, monkeypatch):
    async def send(prompt):
        return {"choices": [{"message": {"reasoning_content": "12"}, "finish_reason": "length"}]}

    monkeypatch.setattr(transport, "_send", send)
    written = asyncio.run(
        inference_reading.call_written({}, label="refine_marks_fast/x#1", model=solo))
    assert written == inference_reading.Written(text=None, finish_reason="length", tokens=None)


@pytest.mark.parametrize("failure, message", [
    (httpx.ConnectError("down"), "model 'qwen3.8-solo' call failed: down"),
    ("refused", "the server refused top_logprobs 64 — its --max-logprobs is lower"),
    ("html", "unexpected response from model 'qwen3.8-solo': not JSON"),
    ("no choices", "unexpected response from model 'qwen3.8-solo': no choices"),
])
def test_call_written_failures_are_call_errors_never_retried(solo, monkeypatch, failure, message):
    calls = []

    async def send(prompt):
        calls.append(prompt)
        request = httpx.Request("POST", solo.url)
        if failure == "refused":
            raise httpx.HTTPStatusError("400", request=request, response=httpx.Response(
                400, request=request, json={"message": "top_logprobs (64) exceeds max_logprobs"}))
        if failure == "html":
            raise json.JSONDecodeError("Expecting value", "<html>", 0)
        if failure == "no choices":
            return {"choices": []}
        raise failure

    monkeypatch.setattr(transport, "_send", send)
    with pytest.raises(exceptions.LLMCallError) as info:
        asyncio.run(inference_reading.call_written({}, label="refine_marks_fast/x#1", model=solo))
    assert str(info.value).startswith(message)
    assert len(calls) == 1


def test_call_written_needs_a_fast_block(checked_in, monkeypatch):
    async def send(prompt):  # pragma: no cover — never reached
        raise AssertionError("posted")

    monkeypatch.setattr(transport, "_send", send)
    with pytest.raises(exceptions.LLMCallError, match="no fast block"):
        asyncio.run(inference_reading.call_written({}, label="refine_marks_fast/x#1",
                                                   model=checked_in.get("muse-glimmer")))


# ---------------------------------------------------------------------------
# The fast loop — scripted at inference.transport._send, so the real client runs
# ---------------------------------------------------------------------------

NAME = "has solar panels"
# Readout tops ({token: p}). One whose labels hold all the mass has coverage 1, so its
# unseen bound (at most 1 - coverage) is 0 whatever is unlisted.
LOW_COVERAGE = {"I": 0.6, "The": 0.2, "9": 0.1, "8": 0.1}
SPREAD = {"0": 0.12, "2": 0.12, "4": 0.12, "6": 0.12, "8": 0.12, "a": 0.05, "b": 0.05,
          "c": 0.05, "d": 0.05, "e": 0.05, "f": 0.05}
CONFIDENT = {"9": 0.95, "8": 0.05}
UNSURE = {"0": 0.9, "1": 0.1}


def _readout_response(top: dict[str, float]) -> dict:
    """A one-token completion: the likeliest token written, ``top`` its alternatives."""
    token = max(top, key=top.get)
    entry = {"token": token, "logprob": math.log(top[token]),
             "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top.items()]}
    return {"model": "x", "choices": [{"message": {"content": token}, "finish_reason": "length",
                                       "logprobs": {"content": [entry]}}],
            "usage": {"prompt_tokens": 600, "completion_tokens": 1}}


def _user_text(prompt: dict) -> str:
    content = prompt["messages"][-1]["content"]
    return content if isinstance(content, str) else [p["text"] for p in content if p["type"] == "text"][-1]


def _refused(prompt):
    request = httpx.Request("POST", "http://qwen3.8-solo:8000/v1/chat/completions")
    return httpx.HTTPStatusError("400", request=request, response=httpx.Response(
        400, request=request, json={"message": "top_logprobs (64) exceeds max_logprobs (20)"}))


class BoxModel:
    """A scripted ``_send`` for the box loop. Each call is told apart by its body and
    answered from its own list, in order:

      ``asks``         the JSON ask / grid refine (reasoned or fast): a dict → its JSON, a
                       str → that content (unparseable), an exception → raised;
      ``marks``        the fast marks call: ``(content, finish, tokens)`` or an exception;
      ``marks_json``   the reasoned marks call (JSON);
      ``visible``      the fast verify readout: a ``{token: p}`` top, ``"bare"`` (no
                       logprobs) or an exception;
      ``partial``      the fast partial readout: a top or an exception;
      ``verify_json``  the reasoned verify (JSON).

    ``prompts`` keeps ``(what, prompt)`` per request.
    """

    def __init__(self, *, asks=(), marks=(), marks_json=(), visible=(), partial=(),
                 verify_json=()):
        self.lists = {"asks": list(asks), "marks": list(marks), "marks_json": list(marks_json),
                      "visible": list(visible), "partial": list(partial),
                      "verify_json": list(verify_json)}
        self.prompts: list[tuple[str, dict]] = []

    def kinds(self) -> list[str]:
        return [what for what, _ in self.prompts]

    @staticmethod
    def what(prompt: dict) -> str:
        system = prompt["messages"][0]["content"]
        if prompt.get("logprobs") is True and prompt.get("max_tokens") == 1:
            return "visible" if "Score 0-9" in _user_text(prompt) else "partial"
        if prompt.get("logprobs") is True:
            return "marks"
        if "You locate features" in system:
            return "asks"
        if "numbered marks" in system:
            return "marks_json"
        return "verify_json"

    async def __call__(self, prompt):
        what = self.what(prompt)
        self.prompts.append((what, prompt))
        answer = self.lists[what].pop(0) if self.lists[what] else None
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            raise answer(prompt)
        if what == "marks":
            content, finish, tokens = answer if answer is not None else (None, "stop", None)
            return _written_response(content, finish, tokens)
        if what in ("visible", "partial"):
            if answer == "bare":
                return {"choices": [{"message": {"content": "9"}, "finish_reason": "length"}]}
            return _readout_response(answer or UNSURE)
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}


def _run(monkeypatch, model: BoxModel, spec, *, box_mode="fast", name=NAME, **kwargs):
    """``locate_criterion`` on the scripted model: no grid on the ask, the refine off unless
    asked, one attempt unless asked. Returns ``(loc, rows)`` — rows the ``llm_calls`` rows."""
    store = _Rows()
    monkeypatch.setattr(transport, "_send", model)
    monkeypatch.setattr(ledger, "usage_store", store)
    kwargs.setdefault("gridlines", False)
    kwargs.setdefault("refine", False)
    kwargs.setdefault("max_attempts", 1)
    _, loc = asyncio.run(llm_boxes.locate_criterion(
        name, image_b64="ZmFrZQ==", original_image=_page(), geometry=GEOMETRY, model=spec,
        box_mode=box_mode, **kwargs,
    ))
    return loc, store.rows


def _labels(rows) -> list[tuple[str, str]]:
    return [(r["kind"], r["label"]) for r in rows]


FAST_KEYS = {"mode", "verify_readout", "verify_calibration", "verify_partial_readout",
             "verify_error", "verify_partial_error", "marks_tokens"}


def test_a_fast_loop_calls_labels_and_records(solo, monkeypatch):
    model = BoxModel(
        asks=[{"bbox": GOOD_BOX, "confidence": 90, "reason": "x"}],
        marks=[("1, 2", "stop", [("1", 0.9), (",", 0.95), (" ", 0.97), ("2", 0.8),
                                 ("<|im_end|>", 0.99)])],
        visible=[CONFIDENT], partial=[{"A": 0.1, "B": 0.9}],
    )
    loc, rows = _run(monkeypatch, model, solo, refine=True, refine_mode="marks",
                     text_lines=LINES, verify_partial=True)
    assert _labels(rows) == [
        ("fast_ask", f"bbox_fast/{NAME}#1"),
        ("fast_refine", f"refine_marks_fast/{NAME}#1"),
        ("fast_verify", f"verify_fast/{NAME}#1"),
        ("fast_verify", f"verify_partial_fast/{NAME}#1"),
    ]
    assert model.kinds() == ["asks", "marks", "visible", "partial"]
    ask, marks, visible, partial = (p for _, p in model.prompts)
    # The ask: today's body with reasoning off; marks and the verify: fast_body.
    assert ask["chat_template_kwargs"] == dict(solo.fast.chat_template_kwargs)
    assert ask["response_format"] == {"type": "json_object"} and "logprobs" not in ask
    assert marks["max_tokens"] == config.LLM_BBOX_FAST_MARKS_MAX_TOKENS and marks["logprobs"]
    assert visible["max_tokens"] == partial["max_tokens"] == 1
    # The two readouts share the system prompt and the crop bytes (encoded once).
    assert visible["messages"][0] == partial["messages"][0]
    assert visible["messages"][1]["content"][0] == partial["messages"][1]["content"][0]
    assert loc.calls == 4 and loc.accepted_attempt == 1
    record = loc.as_dict()["attempts"][0]
    assert record["mode"] == "fast" and record["accepted"] and record["refined"]
    assert record["marks"] == [1, 2] and record["refine_mode"] == "marks"
    assert record["marks_tokens"] == [
        {"token": "1", "p": 0.9}, {"token": ",", "p": 0.95}, {"token": " ", "p": 0.97},
        {"token": "2", "p": 0.8}, {"token": "<|im_end|>", "p": 0.99}]
    assert record["verify_score"] == 10
    # The RAW distribution; `calibrated` because the checked-in qwen3.8-solo has a
    # fast.calibration.verify leaf (ZT-603 phase 5) that rated this readout
    # (the unset record: test_verify_calibration.py::test_unset_is_byte_identical).
    assert record["verify_readout"] == {
        "distribution": {str(s): (0.95 if s == 10 else 0.05 if s == 9 else 0.0)
                         for s in range(1, 11)},
        "coverage": 1.0, "unseen_bound": 0.0, "calibrated": True}
    assert list(record["verify_readout"]["distribution"]) == [str(s) for s in range(1, 11)]
    assert record["verify_partial"] is False
    assert record["verify_partial_readout"] == {
        "distribution": {"yes": 0.1, "no": 0.9}, "coverage": 1.0, "unseen_bound": 0.0}
    assert "verify_reason" not in record and "verify_error" not in record
    assert "reject" not in record


def test_the_labels_keep_the_real_name_and_the_prompts_strip_the_markers(solo, monkeypatch):
    marker = MARKER
    name = f"has solar panels {marker}"
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE], partial=[{"A": 0.9, "B": 0.1}])
    _, rows = _run(monkeypatch, model, solo, name=name, verify_partial=True)
    assert [r["label"] for r in rows] == [
        f"bbox_fast/{name}#1", f"verify_fast/{name}#1", f"verify_partial_fast/{name}#1"]
    for _, prompt in model.prompts:
        assert marker not in json.dumps(prompt, ensure_ascii=False)


def test_a_parse_retry_of_the_fast_ask_is_one_call_two_posts(solo, monkeypatch):
    model = BoxModel(asks=["not json", {"bbox": GOOD_BOX}], visible=[CONFIDENT])
    loc, rows = _run(monkeypatch, model, solo)
    assert _labels(rows) == [("fast_ask", f"bbox_fast/{NAME}#1")] * 2 + [
        ("fast_verify", f"verify_fast/{NAME}#1")]
    assert loc.calls == 2 and loc.accepted_attempt == 1


# ── fast marks: what read_fast_marks reads, and every fallback ─────────────


def _w(text, finish="stop", tokens=None):
    return inference_reading.Written(text=text, finish_reason=finish, tokens=tokens)


@pytest.mark.parametrize("text, marks", [
    ("37", [37]),
    ("12, 13", [12, 13]),
    ("12,13", [12, 13]),
    ("[12, 13]", [12, 13]),
    ("13, 12, 12", [12, 13]),
    (" 12\n13. ", [12, 13]),
])
def test_read_fast_marks_parses_numbers(text, marks):
    assert llm_boxes.read_fast_marks(_w(text), 40) == (marks, None)


def _ceiling(n=config.LLM_BBOX_FAST_MARKS_MAX_TOKENS):
    return config.FAST_MARKS_CEILING.format(n=n)


@pytest.mark.parametrize("written, why", [
    (None, config.MARKS_NO_ANSWER),
    (_w("0"), config.FAST_MARKS_NONE),
    (_w(" [0] "), config.FAST_MARKS_NONE),
    (_w(""), config.FAST_MARKS_EMPTY),
    (_w("   \n"), config.FAST_MARKS_EMPTY),
    (_w(None), config.FAST_MARKS_EMPTY),
    (_w(", ,"), config.FAST_MARKS_EMPTY),
    (_w("12, 1", finish="length"), _ceiling()),       # valid-looking, truncated: never parsed
    (_w("", finish="length"), _ceiling()),
    (_w("45"), "mark 45 is not one of the 40 marks shown"),
    (_w("0, 12"), "mark 0 is not one of the 40 marks shown"),
    (_w("Amount 12"), config.FAST_MARKS_NOT_NUMBERS.format(chars=9, pieces=1)),
    (_w("12-14"), config.FAST_MARKS_NOT_NUMBERS.format(chars=5, pieces=1)),
    (_w("1.5, two"), config.FAST_MARKS_NOT_NUMBERS.format(chars=8, pieces=2)),
    (_w("١٢"), config.FAST_MARKS_NOT_NUMBERS.format(chars=2, pieces=1)),   # not ASCII digits
])
def test_read_fast_marks_fallbacks(written, why):
    assert llm_boxes.read_fast_marks(written, 40) == (None, why)


def test_the_not_numbers_fallback_describes_the_shape_never_the_words():
    _, why = llm_boxes.read_fast_marks(_w("Amount 12"), 40)
    assert "Amount" not in why and "12" not in why


@pytest.mark.parametrize("digits", [400, 5000])
def test_a_run_on_number_falls_back_and_never_raises(digits):
    # Past a float's range (309+ digits) and past Python's int-from-string limit (4300):
    # reachable once CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS is raised that far.
    marks, why = llm_boxes.read_fast_marks(_w("9" * digits), 40)
    assert marks is None and why.startswith("'marks' was not a list of mark numbers")
    # The reasoned reader takes the same answer as a JSON integer without raising.
    if digits < 4300:
        assert llm_boxes.parse_marks({"marks": [int("9" * digits)]}, 40)[0] is None


def test_the_ceiling_sentence_reads_the_boxes_binding(monkeypatch):
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_FAST_MARKS_MAX_TOKENS", 40)
    assert llm_boxes.read_fast_marks(_w("1", finish="length"), 3) == (None, _ceiling(40))


def _tokens(text):
    return [(ch, 0.9) for ch in text] + [("<|im_end|>", 0.99)]


@pytest.mark.parametrize("answer, why", [
    (("0", "stop", _tokens("0")), config.FAST_MARKS_NONE),
    (("", "stop", []), config.FAST_MARKS_EMPTY),
    ((None, "stop", None), config.FAST_MARKS_EMPTY),
    (("1, 2", "length", _tokens("1, 2")), _ceiling()),
    (("45", "stop", _tokens("45")), "mark 45 is not one of the 3 marks shown"),
    (("0, 2", "stop", _tokens("0, 2")), "mark 0 is not one of the 3 marks shown"),
    (("Amount 2", "stop", [("Amount", 0.6), (" ", 0.9), ("2", 0.7)]),
     config.FAST_MARKS_NOT_NUMBERS.format(chars=8, pieces=1)),
    (("1-3", "stop", _tokens("1-3")), config.FAST_MARKS_NOT_NUMBERS.format(chars=3, pieces=1)),
    (httpx.ConnectError("down"), config.MARKS_NO_ANSWER),
])
def test_every_fast_marks_fallback_runs_the_fast_grid_refine(solo, monkeypatch, answer, why):
    model = BoxModel(asks=[{"bbox": GOOD_BOX}, {"bbox": [100, 100, 900, 900]}], marks=[answer],
                     visible=[CONFIDENT])
    loc, rows = _run(monkeypatch, model, solo, refine=True, refine_mode="marks", text_lines=LINES)
    record = loc.as_dict()["attempts"][0]
    assert record["refine_mode"] == "grid" and record["marks_fallback"] == why
    assert record["marks_shown"] == 3 and record["refined"] is True and "marks" not in record
    assert _labels(rows)[1:3] == [("fast_refine", f"refine_marks_fast/{NAME}#1"),
                                  ("fast_refine", f"refine_fast/{NAME}#1")]
    refine = model.prompts[2][1]
    assert model.prompts[2][0] == "asks" and "zoomed-in crop" in _user_text(refine)
    assert refine["chat_template_kwargs"] == dict(solo.fast.chat_template_kwargs)
    assert loc.calls == 4
    if isinstance(answer, BaseException) or answer[2] is None:
        assert "marks_tokens" not in record
    else:
        assert record["marks_tokens"] == [{"token": t, "p": p} for t, p in answer[2]]


# ── the fast verify: the band rule ──────────────────────────────────────────


@pytest.mark.parametrize("top, accepted, score", [
    ({"6": 0.51, "0": 0.49}, True, 7),
    ({"6": 0.50, "0": 0.50}, False, 1),                 # a tie goes to the lower side
    ({"6": 0.49, "0": 0.51}, False, 1),
    ({"9": 0.35, "0": 0.2, "1": 0.15, "2": 0.15, "3": 0.15}, False, 1),   # argmax 9, mass under 7
    ({"6": 0.3, "7": 0.3, "0": 0.4}, True, 7),          # argmax 0, mass at 7 or more
])
def test_the_fast_verify_rule_at_its_boundaries(unset_solo, monkeypatch, top, accepted, score):
    # The RAW rule: qwen3.8-solo without its fast.calibration.verify (test_verify_calibration.py
    # moves these boundaries with a temperature).
    assert config.LLM_BBOX_VERIFY_PASS == llm_boxes.LLM_BBOX_VERIFY_PASS == 7
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]), unset_solo)
    attempt = loc.attempts[0]
    assert attempt.accepted is accepted and attempt.verify_score == score
    if not accepted:
        assert attempt.reject == config.BOX_VERIFY_REJECT.format(
            box="[100, 200, 300, 400]", name=NAME, score=score)


@pytest.mark.parametrize("line, top, accepted, score", [
    (10, {"9": 0.6, "8": 0.4}, True, 10),
    (10, {"9": 0.4, "8": 0.6}, False, 9),
    (1, {"0": 1.0}, True, 1),
    (1, {"0": 0.2, "4": 0.8}, True, 5),
])
def test_the_rule_and_the_acceptance_read_one_binding(unset_solo, monkeypatch, line, top, accepted, score):
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_VERIFY_PASS", line)
    assert llm_boxes._verify_fast_pass() == {"min": line, "marginal_min": line}
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[top]), unset_solo)
    assert loc.attempts[0].accepted is accepted and loc.attempts[0].verify_score == score


def _option_readout(probs: dict[str, float]) -> OptionReadout:
    seen = {d: p for d, p in probs.items() if p > 0}
    return OptionReadout(
        labels=scoring_settings.FAST_DIGITS,
        probs={d: probs.get(d, 0.0) for d in scoring_settings.FAST_DIGITS},
        logprobs={d: math.log(p) for d, p in seen.items()}, coverage=1.0,
        first_token=max(seen, key=seen.get), n_unseen=0, p_min_listed=min(seen.values()),
        unseen_bound=0.0, listed=len(seen))


def test_accepted_iff_the_score_reaches_the_line_on_random_readouts(monkeypatch):
    rng = random.Random(603)
    checked = 0
    for line in range(scoring_settings.SCORE_LO, scoring_settings.SCORE_HI + 1):
        monkeypatch.setattr(llm_boxes, "LLM_BBOX_VERIFY_PASS", line)
        for _ in range(300):
            weights = {d: (rng.random() ** 3 if rng.random() < 0.7 else 0.0)
                       for d in scoring_settings.FAST_DIGITS}
            if not any(weights.values()):
                continue
            total = sum(weights.values())
            probs = {d: w / total for d, w in weights.items()}
            high = sum(
                p for d, p in probs.items() if int(d) + scoring_settings.FAST_SCORE_OFFSET >= line)
            low = sum(
                p for d, p in probs.items() if int(d) + scoring_settings.FAST_SCORE_OFFSET < line)
            if abs(high - low) < 1e-9:
                continue
            rated = llm_confidence.rate_readout(_option_readout(probs), llm_boxes._verify_fast_pass())
            assert (rated["score"] >= line) == (high > low)
            assert (rated["verdict"] == "PASS") == (rated["score"] >= line)
            checked += 1
    assert checked > 2000


# ── refused and failed readouts: the attempt rejects, the unit never fails ─


def _incomplete(spec, reason):
    return inference_metrics.readout_incomplete.labels(
        model=spec.id, kind="fast_verify", reason=reason)._value.get()


@pytest.mark.parametrize("visible, kept, error, reason", [
    # The service's words only: the refusal's summary without the token the model wrote.
    (LOW_COVERAGE, True,
     "readout incomplete: coverage 0.20 < 0.5 (models.yaml fast.min_coverage)", "coverage"),
    (SPREAD, True, "probability cap reached: 5 of 10 labels were not among the top 64", "cap"),
    ("bare", False, "readout incomplete: the response carried no token probabilities", "coverage"),
    (httpx.ConnectError("down"), False, "model 'qwen3.8-solo' call failed: down", None),
    (_refused, False, "the server refused top_logprobs 64 — its --max-logprobs is lower", None),
])
def test_an_unreadable_verify_rejects_its_attempt(solo, monkeypatch, visible, kept, error, reason):
    before = {r: _incomplete(solo, r) for r in ("coverage", "cap")}
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[visible], partial=[{"A": 0.9, "B": 0.1}])
    loc, rows = _run(monkeypatch, model, solo, verify_partial=True)
    attempt = loc.attempts[0]
    record = attempt.as_dict()
    assert not attempt.accepted and attempt.verify_score is None
    assert record["verify_error"].startswith(error)
    assert "the model wrote" not in record["verify_error"]
    if reason == "coverage" and kept:
        assert record["verify_error"] == error                  # 'I', the token, is left out
    assert ("verify_readout" in record) is kept
    assert attempt.reject == config.BOX_VERIFY_REJECT.format(
        box="[100, 200, 300, 400]", name=NAME, score="unreadable")
    # No partial readout after an unreadable verify.
    assert model.kinds() == ["asks", "visible"] and loc.calls == 2
    assert "verify_partial" not in record and "verify_partial_readout" not in record
    for r in ("coverage", "cap"):
        assert _incomplete(solo, r) == before[r] + (1 if r == reason else 0)
    assert rows[-1]["kind"] == "fast_verify"


def test_a_coverage_refusal_quotes_the_token_in_its_summary_only(solo, monkeypatch):
    # The unit-facing summary (a fast-scored unit's error) is unchanged; the box loop records
    # service_summary, the same sentence with no model-written text.
    monkeypatch.setattr(transport, "_send", BoxModel(visible=[LOW_COVERAGE]))
    monkeypatch.setattr(ledger, "usage_store", _Rows())
    prompt = build_verify_prompt("ZmFrZQ==", NAME, model=solo, style="fast")
    with pytest.raises(exceptions.ReadoutIncomplete) as exc:
        asyncio.run(inference_reading.call_readout(prompt, labels=scoring_settings.FAST_DIGITS,
                                                   label=f"verify_fast/{NAME}#1", model=solo))
    assert exc.value.summary == (
        "readout incomplete: coverage 0.20 < 0.5 (models.yaml fast.min_coverage; the model "
        "wrote 'I')")
    assert exc.value.service_summary == (
        "readout incomplete: coverage 0.20 < 0.5 (models.yaml fast.min_coverage)")
    # A refusal that quotes no model text has one summary.
    monkeypatch.setattr(transport, "_send", BoxModel(visible=[SPREAD]))
    with pytest.raises(exceptions.ReadoutCapped) as capped:
        asyncio.run(inference_reading.call_readout(prompt, labels=scoring_settings.FAST_DIGITS,
                                                   label=f"verify_fast/{NAME}#1", model=solo))
    assert capped.value.service_summary == capped.value.summary


def _no_digit_top() -> dict[str, float]:
    """A readout top listing 64 tokens and no digit: coverage 0, its unseen bound tiny."""
    return {"The": 0.999, **{f"w{i}": 1e-12 for i in range(63)}}


@pytest.mark.parametrize("step", ["visible", "partial"])
def test_a_readout_with_no_mass_on_its_labels_is_unreadable(solo, monkeypatch, step):
    # fast.min_coverage 0 refuses nothing, so a readout with no probability on its labels
    # reaches the loop: nothing to rate (rate_readout would raise) and no yes to read — it is
    # unreadable like a refusal, counted as one, and never fails the unit.
    import dataclasses

    zero = dataclasses.replace(solo, fast=solo.fast.model_copy(update={"min_coverage": 0.0}))
    before = _incomplete(zero, "coverage")
    visible = [_no_digit_top()] if step == "visible" else [UNSURE]
    partial = [_no_digit_top()] if step == "partial" else []
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], visible=visible, partial=partial)
    loc, _ = _run(monkeypatch, model, zero, verify_partial=True)
    attempt = loc.attempts[0]
    record = attempt.as_dict()
    sentence = config.BOX_READOUT_NO_MASS.format(min_coverage=0.0)
    assert not attempt.accepted and _incomplete(zero, "coverage") == before + 1
    if step == "visible":
        assert attempt.verify_score is None and record["verify_error"] == sentence
        assert record["verify_readout"]["coverage"] == 0.0
        assert set(record["verify_readout"]["distribution"].values()) == {0.0}
        assert attempt.reject == config.BOX_VERIFY_REJECT.format(
            box="[100, 200, 300, 400]", name=NAME, score="unreadable")
        assert model.kinds() == ["asks", "visible"]
    else:
        # Never a "no" read off nothing: verify_partial stays unset, the look-elsewhere reject.
        assert attempt.verify_score == 1 and attempt.verify_partial is None
        assert record["verify_partial_error"] == sentence and "verify_partial" not in record
        assert record["verify_partial_readout"]["distribution"] == {"yes": 0.0, "no": 0.0}
        assert attempt.reject == config.BOX_VERIFY_REJECT.format(
            box="[100, 200, 300, 400]", name=NAME, score=1)


def test_a_refused_verify_keeps_its_readout_as_recorded(solo, monkeypatch):
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[LOW_COVERAGE]), solo)
    readout = loc.as_dict()["attempts"][0]["verify_readout"]
    # 8 digits unlisted, each under the smallest listed 0.1: min(1 - 0.2, 8 × 0.1).
    assert readout["coverage"] == 0.2 and readout["unseen_bound"] == 0.8
    assert readout["distribution"]["10"] == 0.5 and readout["distribution"]["9"] == 0.5


def test_an_unreadable_verify_retries_like_a_reasoned_one(solo, monkeypatch):
    model = BoxModel(asks=[{"bbox": GOOD_BOX}, {"bbox": [500, 500, 700, 700]}],
                     visible=[LOW_COVERAGE, CONFIDENT])
    loc, rows = _run(monkeypatch, model, solo, max_attempts=2)
    assert loc.accepted_attempt == 2
    feedback = _user_text(model.prompts[2][1])
    assert config.BOX_VERIFY_REJECT.format(
        box="[100, 200, 300, 400]", name=NAME, score="unreadable") in feedback
    assert [r["label"] for r in rows] == [f"bbox_fast/{NAME}#1", f"verify_fast/{NAME}#1",
                                          f"bbox_fast/{NAME}#2", f"verify_fast/{NAME}#2"]


# ── verify_partial: a second readout of the same crop ───────────────────────


def test_the_partial_readout_after_an_accepted_and_a_rejected_verify(solo, monkeypatch):
    yes = {"A": 0.97, "B": 0.03}
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[CONFIDENT],
                                        partial=[yes]), solo, verify_partial=True)
    accepted = loc.attempts[0]
    assert accepted.accepted and accepted.verify_partial is True and accepted.reject is None
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE],
                                        partial=[yes]), solo, verify_partial=True)
    rejected = loc.attempts[0]
    assert rejected.verify_partial is True and rejected.verify_score == 1
    assert rejected.reject == config.VERIFY_PARTIAL_REJECT.format(
        box="[100, 200, 300, 400]", name=NAME, score=1)
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE],
                                        partial=[{"A": 0.05, "B": 0.95}]), solo, verify_partial=True)
    assert loc.attempts[0].verify_partial is False
    assert loc.attempts[0].reject == config.BOX_VERIFY_REJECT.format(
        box="[100, 200, 300, 400]", name=NAME, score=1)


def test_no_partial_readout_without_verify_partial(solo, monkeypatch):
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE], partial=[{"A": 0.9, "B": 0.1}])
    loc, _ = _run(monkeypatch, model, solo)
    assert model.kinds() == ["asks", "visible"] and loc.calls == 2
    assert "verify_partial" not in loc.as_dict()["attempts"][0]


@pytest.mark.parametrize("partial, error", [
    ({"I": 0.6, "The": 0.2, "A": 0.1, "B": 0.1}, "readout incomplete: coverage 0.20 < 0.5"),
    (httpx.ConnectError("down"), "model 'qwen3.8-solo' call failed: down"),
])
def test_a_refused_partial_readout_leaves_verify_partial_unset(solo, monkeypatch, partial, error):
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE],
                                        partial=[partial]), solo, verify_partial=True)
    attempt = loc.attempts[0]
    record = attempt.as_dict()
    assert attempt.verify_partial is None and "verify_partial" not in record
    assert record["verify_partial_error"].startswith(error)
    assert "the model wrote" not in record["verify_partial_error"]
    assert ("verify_partial_readout" in record) is isinstance(partial, dict)
    assert "verify_error" not in record and record["verify_score"] == 1
    assert attempt.reject == config.BOX_VERIFY_REJECT.format(
        box="[100, 200, 300, 400]", name=NAME, score=1)


@pytest.mark.parametrize("p_yes, yes", [
    (0.5, False), (0.50004, False), (0.50006, True), (0.49, False), (0.51, True), (0.97, True),
])
def test_the_partial_yes_is_the_label_rule(solo, monkeypatch, p_yes, yes):
    top = {"A": p_yes, "B": 1 - p_yes}
    loc, _ = _run(monkeypatch, BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[CONFIDENT],
                                        partial=[top]), solo, verify_partial=True)
    assert loc.attempts[0].verify_partial is yes
    assert yes == (units_judging.judge_label(p_yes)[1] == "PASS")


# ── the cost bound, the refusals ────────────────────────────────────────────


def test_at_most_five_calls_per_attempt_and_five_on_the_worst_path(solo, monkeypatch):
    model = BoxModel(
        asks=[{"bbox": GOOD_BOX}, {"bbox": [100, 100, 900, 900]}] * 2,
        marks=[("Amount 2", "stop", [("Amount", 0.6)])] * 2,
        visible=[UNSURE] * 2, partial=[{"A": 0.1, "B": 0.9}] * 2,
    )
    loc, rows = _run(monkeypatch, model, solo, refine=True, refine_mode="marks",
                     text_lines=LINES, verify_partial=True, max_attempts=2)
    assert loc.calls == 10 and len(rows) == 10
    assert [r["kind"] for r in rows[:5]] == [
        "fast_ask", "fast_refine", "fast_refine", "fast_verify", "fast_verify"]


def _images(prompt: dict) -> list[str]:
    return [part["image_url"]["url"].rsplit(",", 1)[-1]
            for part in prompt["messages"][1]["content"] if part["type"] == "image_url"]


def test_a_fast_loop_shows_each_step_its_examples(solo, monkeypatch):
    """ZT-603 phase 7b, D: the fast loop is guided wherever the reasoned one is — the ask the
    composites, the grid refine, the marks refine and BOTH verify readouts the crops — each
    guided call logged (``guided_calls``: box_ask / box_refine / box_verify)."""
    composite = [BoxExample(criterion="the amount due", verdict="PASS", image_b64="Q09NUA==")]
    crop = [BoxExample(criterion="the amount due", verdict="PASS", image_b64="Q1JPUA==",
                       crop=True)]
    model = BoxModel(
        asks=[{"bbox": GOOD_BOX, "confidence": 90, "reason": "x"},
              {"bbox": GOOD_BOX, "confidence": 90, "reason": "x"}],
        marks=[("1", "stop", [("1", 0.9), ("<|im_end|>", 0.99)])],
        visible=[CONFIDENT], partial=[{"A": 0.1, "B": 0.9}],
    )
    loc, rows = _run(monkeypatch, model, solo, refine=True, refine_mode="marks", text_lines=LINES,
                     verify_partial=True, ask_examples=composite, crop_examples=crop,
                     guide_ask=True, guide_refine=True, guide_verify=True)
    assert loc.accepted_attempt == 1 and loc.guided == {"ask": True, "refine": True, "verify": True}
    by_what = {what: prompt for what, prompt in model.prompts}
    assert _images(by_what["asks"])[0] == "Q09NUA=="
    assert _images(by_what["marks"])[0] == "Q1JPUA=="
    assert _images(by_what["visible"])[0] == _images(by_what["partial"])[0] == "Q1JPUA=="
    assert [c["kind"] for c in loc.guided_calls] == [
        "box_ask", "box_refine", "box_verify", "box_verify"]
    assert all(c["ok"] and c["images"] == 2 for c in loc.guided_calls)
    # The labels never change: a guided fast call is the fast kind it always was.
    assert [r["kind"] for r in rows] == ["fast_ask", "fast_refine", "fast_verify", "fast_verify"]
    # The same examples with every guide flag off show nothing.
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[CONFIDENT])
    loc, _ = _run(monkeypatch, model, solo, ask_examples=composite, crop_examples=crop,
                  guide_ask=False, guide_refine=False, guide_verify=False)
    assert loc.accepted_attempt == 1 and not any(loc.guided.values()) and not loc.guided_calls
    assert all(len(_images(p)) == 1 for _, p in model.prompts)


def test_the_box_mode_refusals(checked_in, solo, monkeypatch):
    model = BoxModel()
    with pytest.raises(ValueError, match="box_mode must be one of"):
        _run(monkeypatch, model, solo, box_mode="adaptive")
    with pytest.raises(ValueError, match="needs a model with a fast block"):
        _run(monkeypatch, model, checked_in.get("muse-glimmer"))
    with pytest.raises(ValueError, match="'the registry default'"):
        _run(monkeypatch, model, None)
    assert model.prompts == []
    # Unset is reasoned; "reasoned" spelled out is the same loop.
    for mode in (None, "reasoned"):
        model = BoxModel(asks=[{"bbox": GOOD_BOX}], verify_json=[{"score": 8, "reason": "ok"}])
        loc, rows = _run(monkeypatch, model, solo, box_mode=mode)
        assert _labels(rows) == [("ask", f"bbox/{NAME}#1"), ("verify", f"verify/{NAME}#1")]
        assert loc.accepted_attempt == 1


# ── llm_bbox_attempts{outcome, mode}; a reasoned record unchanged ──────────


_OUTCOMES = ("accepted", "rejected_invalid", "rejected_verify", "exhausted")


def _attempts() -> dict[tuple[str, str], float]:
    return {(o, m): PROMETHEUS.get_sample_value(
        "classifier_llm_bbox_attempts_total", {"outcome": o, "mode": m}) or 0.0
        for o in _OUTCOMES for m in config.BOX_MODES}


def test_each_box_mode_moves_its_own_attempts_series(solo, monkeypatch):
    scripts = {
        "reasoned": [
            BoxModel(asks=[{"bbox": GOOD_BOX}], verify_json=[{"score": 9, "reason": "ok"}]),
            BoxModel(asks=[{"bbox": [0, 0, 1000, 1000]}, httpx.ConnectError("down")]),
            BoxModel(asks=[{"bbox": GOOD_BOX}], verify_json=[{"score": 2, "reason": "no"}]),
        ],
        "fast": [
            BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[CONFIDENT]),
            BoxModel(asks=[{"bbox": [0, 0, 1000, 1000]}, httpx.ConnectError("down")]),
            BoxModel(asks=[{"bbox": GOOD_BOX}], visible=[UNSURE]),
        ],
    }
    for mode, models in scripts.items():
        other = next(m for m in config.BOX_MODES if m != mode)
        before = _attempts()
        for i, model in enumerate(models):
            _run(monkeypatch, model, solo, box_mode=mode, max_attempts=2 if i == 1 else 1)
        after = _attempts()
        assert {o: after[(o, mode)] - before[(o, mode)] for o in _OUTCOMES} == {
            "accepted": 1, "rejected_invalid": 2, "rejected_verify": 1, "exhausted": 2}
        assert all(after[(o, other)] == before[(o, other)] for o in _OUTCOMES)


def test_a_reasoned_loop_records_no_fast_key(solo, monkeypatch):
    scenarios = [
        (BoxModel(asks=[{"bbox": GOOD_BOX}, {"bbox": [100, 100, 900, 900]}],
                  marks_json=[{"reason": "r", "marks": None}],
                  verify_json=[{"score": 3, "reason": "no", "partial": True}]),
         dict(refine=True, refine_mode="marks", text_lines=LINES, verify_partial=True)),
        (BoxModel(asks=[{"bbox": GOOD_BOX}], marks_json=[{"reason": "r", "marks": [1]}],
                  verify_json=[{"score": 9, "reason": "ok"}]),
         dict(refine=True, refine_mode="marks", text_lines=LINES)),
        (BoxModel(asks=[httpx.ConnectError("down"), {"bbox": GOOD_BOX}],
                  verify_json=["not json"] * 3),
         dict(max_attempts=2)),
    ]
    for model, kwargs in scenarios:
        loc, rows = _run(monkeypatch, model, solo, box_mode=None, **kwargs)
        for record in loc.as_dict()["attempts"]:
            assert not FAST_KEYS & set(record)
        assert all(r["kind"] in ("ask", "refine", "verify") for r in rows)
        assert all(not r["label"].split("/", 1)[0].endswith("_fast") for r in rows)


# ---------------------------------------------------------------------------
# The request: options.boxes.mode (api/criterion_options.py, api/schemas.py)
# ---------------------------------------------------------------------------

DOC = {"type": "text", "data": "x"}
REF = "r000000000000"
SOLO = "qwen3.8-solo"


def _box_criterion(boxes, *, hint="presence", **options) -> dict:
    return {"name": NAME, "options": {"hint": hint, "boxes": boxes, **options}}


def _assess_request(*criteria, **body) -> AssessRequest:
    return AssessRequest.model_validate({"document": DOC, "criteria": list(criteria), **body})


def _assess_error(*criteria, **body) -> str:
    with pytest.raises(ValidationError) as exc:
        _assess_request(*criteria, **body)
    return validation.validation_message(exc.value)


def test_the_box_mode_literal_is_the_config_tuple():
    assert typing.get_args(criterion_options.BoxMode) == config.BOX_MODES


def test_options_used_boxes_carries_the_mode_sent_or_reasoned():
    fast = CriterionInput.model_validate(_box_criterion({"mode": "fast"}, model=SOLO))
    assert list(fast.resolved_options()["boxes"]) == [
        "mode", "max_attempts", "refine", "verify_partial", "verify_min_span"]
    assert fast.resolved_options()["boxes"]["mode"] == "fast"
    for unset in (True, {}, {"mode": None}):
        assert CriterionInput.model_validate(_box_criterion(unset)).resolved_options()[
            "boxes"]["mode"] == "reasoned" == config.DEFAULT_BOX_MODE


@pytest.mark.parametrize("sent", [["ask"], ["refine"], ["verify"], ["text"],
                                  ["ask", "refine", "verify", "text"]])
def test_fast_takes_each_reference_step_sent_true(sent):
    """ZT-603 phase 7b, D: a fast loop is guided wherever a reasoned one is."""
    request = _assess_request(_box_criterion(
        {"mode": "fast"}, model=SOLO,
        reference={"boxes": {k: True for k in sent}}),
        references=[REF])
    loop = box_loop_settings(request.criteria[0].resolved_options())
    on = {"ask": loop["guide_ask"], "refine": loop["guide_refine"],
          "verify": loop["guide_verify"], "text": loop["reference_text"]}
    assert loop["box_mode"] == "fast"
    assert on == {k: k in sent for k in on}


def test_fast_accepts_reference_steps_sent_false():
    request = _assess_request(_box_criterion(
        {"mode": "fast"}, model=SOLO,
        reference={"criterion": "a roof", "boxes": {
            "ask": False, "refine": False, "verify": False, "text": False}}),
        references=[REF])
    resolved = request.criteria[0].resolved_options()
    assert resolved["reference"] == {"criterion": "a roof", "combine": "any", "boxes": {
        "ask": False, "refine": False, "verify": False, "text": False}}
    loop = box_loop_settings(resolved)
    assert (loop["box_mode"], loop["guide_ask"], loop["guide_refine"], loop["guide_verify"],
            loop["reference_text"]) == ("fast", False, False, False, False)


_STEP_DEFAULTS = ("REFERENCE_BOX_ASK", "REFERENCE_BOX_REFINE", "REFERENCE_BOX_VERIFY",
                  "REFERENCE_BOX_TEXT")


def test_fast_resolves_an_env_default_step_as_reasoned_does(monkeypatch):
    """ZT-603 phase 7b, D: an env-default step that is on resolves on under fast too
    (options_used shows it), with and without options.reference — the same as the reasoned
    loop: ReferenceBoxes.resolve forces nothing any more."""
    for name in _STEP_DEFAULTS:
        monkeypatch.setattr(criterion_options, name, True)
    guided = _assess_request(_box_criterion({"mode": "fast"}, model=SOLO, reference={}),
                             references=[REF]).criteria[0].resolved_options()
    assert guided["reference"]["boxes"] == {
        "ask": True, "refine": True, "verify": True, "text": True}
    unguided = CriterionInput.model_validate(
        _box_criterion({"mode": "fast"}, model=SOLO)).resolved_options()
    assert "reference" not in unguided
    reasoned = CriterionInput.model_validate(_box_criterion({})).resolved_options()
    for resolved in (guided, unguided, reasoned):
        loop = box_loop_settings(resolved)
        assert (loop["guide_ask"], loop["guide_refine"], loop["guide_verify"],
                loop["reference_text"]) == (True, True, True, True)


@pytest.mark.parametrize("body, options, source", [
    ({}, {"model": "muse-glimmer"}, "option"),
    ({"model": "muse-glimmer"}, {}, "request"),
    ({}, {}, "default"),
])
def test_fast_needs_a_fast_block_on_the_effective_model(body, options, source):
    registry = get_registry()
    assert registry.default_id == "muse-glimmer" and registry.box_fast_ids() == [SOLO]
    message = _assess_error(_box_criterion({"mode": "fast"}, **options), **body)
    assert message == config.BOX_MODE_NO_FAST_BLOCK.format(
        name=NAME, model="muse-glimmer", source=config.READOUT_MODEL_SOURCE[source],
        capable=[SOLO])
    # The same criterion on a fast-capable model is accepted, from each source.
    if source == "option":
        _assess_request(_box_criterion({"mode": "fast"}, model=SOLO), **body)
    elif source == "request":
        _assess_request(_box_criterion({"mode": "fast"}), model=SOLO)


@pytest.fixture
def no_fast_vision():
    """A registry with no fast-capable vision entry: a fast text-only one (tfast), a vision
    one without a fast block (vslow, the default) and a text-only one without (tslow)."""
    models = {k: REGISTRY["models"][k] for k in ("tfast", "vslow")}
    models["tslow"] = _entry("http://tslow:8000/v1/chat/completions", "tslow-model",
                             vision=False, max_images_per_prompt=0)
    reg = parse_registry({"default": "vslow", "models": models}, env={})
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


def test_the_fast_block_400_says_when_no_model_can(no_fast_vision):
    assert no_fast_vision.box_fast_ids() == []
    assert _assess_error(_box_criterion({"mode": "fast"})) == config.BOX_MODE_NO_FAST_BLOCK.format(
        name=NAME, model="vslow", source=config.READOUT_MODEL_SOURCE["default"],
        capable=config.READOUT_NONE_CAPABLE)


def test_the_fast_block_400_comes_before_the_text_only_one(no_fast_vision):
    """A text-only model without a fast block: the fast-block 400; a text-only one WITH a
    fast block: the text-only refusal (the loop sends page crops)."""
    assert _assess_error(_box_criterion({"mode": "fast"}, model="tslow")) == (
        config.BOX_MODE_NO_FAST_BLOCK.format(
            name=NAME, model="tslow", source=config.READOUT_MODEL_SOURCE["option"],
            capable=config.READOUT_NONE_CAPABLE))
    assert "which is text-only, so it cannot locate" in _assess_error(
        _box_criterion({"mode": "fast"}, model="tfast"))
    assert "which is text-only, so it cannot locate" in _assess_error(
        _box_criterion({}, model="tslow"))


@pytest.mark.parametrize("boxes, options, top", [
    ({"mode": "fast"}, {"mode": "fast"}, {}),
    ({"mode": "fast"}, {"mode": "adaptive"}, {}),
    ({"mode": "fast"}, {"mode": "reasoned"}, {}),
    ({"mode": "fast", "refine": "grid"}, {}, {}),
    ({"mode": "fast", "refine": "marks", "verify_partial": True, "verify_min_span": 0.1,
      "max_attempts": 1}, {}, {}),
    # hint null (unset): a typed answer takes none.
    ({"mode": "fast"}, {"hint": None, "answer": {"type": "label", "kind": "yesno"}}, {}),
    ({"mode": "fast"}, {"hint": None, "answer": {"type": "value"}}, {}),
    ({"mode": "fast"}, {"hint": None, "mode": "fast", "answer": {"type": "value", "format": "number"}}, {}),
    ({"mode": "fast"}, {}, {"score": False}),
    ({"mode": "fast"}, {"hint": "auto"}, {}),
])
def test_fast_is_accepted_beside_every_other_setting(boxes, options, top):
    criterion = _box_criterion(boxes, **{"model": SOLO, **options})
    _assess_request({**criterion, **top})


def test_fast_with_the_scoring_guided():
    """A fast loop and the scoring are both guided by options.reference (ZT-603 phase 7b)."""
    request = _assess_request(_box_criterion(
        {"mode": "fast"}, model=SOLO, reference={"combine": "mean", "boxes": {}}),
        references=[REF])
    assert request.criteria[0].uses_references()


def test_the_box_mode_is_identity():
    def ident(boxes, **options):
        return identity(CriterionInput.model_validate(
            _box_criterion(boxes, **options)).resolved_options(), "llm")

    assert ident(True) == ident({}) == ident({"mode": "reasoned"}) == ident({"mode": None})
    assert ident({"mode": "fast"}, model=SOLO) != ident({}, model=SOLO)
    assert ident({"mode": "fast"}, model=SOLO)["boxes"]["mode"] == "fast"
    # The model is not identity; the box mode is.
    assert ident({}, model=SOLO) == ident({})


def test_references_holding_one_criterion_under_two_box_modes_conflict():
    from api.references import _same_question
    from references.resolve import _same

    fast = CriterionInput.model_validate(_box_criterion({"mode": "fast"}, model=SOLO))
    reasoned = CriterionInput.model_validate(_box_criterion({}, model=SOLO))
    spelled = CriterionInput.model_validate(_box_criterion({"mode": "reasoned"}))
    assert not _same(fast, reasoned) and not _same(reasoned, fast)
    assert _same(reasoned, spelled)
    # A job's fast-located answer never answers a reasoned criterion, nor the reverse.
    assert not _same_question(reasoned, fast) and not _same_question(fast, reasoned)
    assert _same_question(fast, CriterionInput.model_validate(fast.model_dump(mode="json")))


# ── References and the creation job ───────────────────────────────────────


def _reference_request(criteria, **body):
    from api.reference_schemas import ReferenceRequest

    return ReferenceRequest.model_validate({
        "document": {"type": "base64", "data": "ZmFrZQ=="}, "criteria": criteria, **body})


def test_post_references_takes_a_fast_loop_on_a_fast_capable_model():
    request = _reference_request([_box_criterion({"mode": "fast"})], model=SOLO)
    assert request.criteria[0].resolved_options()["boxes"]["mode"] == "fast"
    with pytest.raises(ValidationError) as exc:
        _reference_request([_box_criterion({"mode": "fast"})])
    assert validation.validation_message(exc.value) == config.BOX_MODE_NO_FAST_BLOCK.format(
        name=NAME, model="muse-glimmer", source=config.READOUT_MODEL_SOURCE["default"],
        capable=[SOLO])


def test_the_creation_job_keeps_a_sent_loop_and_forces_the_defaults_on_an_unset_one():
    from jobs.runners import _criteria_to_run

    criteria = [CriterionInput.model_validate(c) for c in (
        _box_criterion({"mode": "fast", "refine": "marks"}, model=SOLO),
        {"name": "has a roof", "options": {"hint": "auto"}},
        {"name": "sharp", "options": {"hint": "quality"}},
        {"name": "has a door", "options": {"hint": "presence"}},
    )]
    run = {c.name: c for c in _criteria_to_run(criteria, {"has a door": {"regions": []}})}
    assert run[NAME].resolved_options()["boxes"] == {
        "mode": "fast", "max_attempts": config.LLM_BBOX_MAX_ATTEMPTS, "refine": "marks",
        "verify_partial": False, "verify_min_span": 0.0}
    assert run["has a roof"].resolved_options()["boxes"]["mode"] == "reasoned"
    assert run["has a roof"].options.boxes == criterion_options.BoxOptions()
    # Never on quality (no location); a criterion with regions supplied is not located.
    assert run["sharp"].resolved_options()["boxes"] is None
    assert run["has a door"].resolved_options()["boxes"] is None
    # The run's copies are valid inputs (a payload re-validates them).
    for c in run.values():
        CriterionInput.model_validate(c.model_dump())


def test_a_reference_criterion_keeps_its_loop_and_drops_its_reference():
    from api.references import _as_reference_criterion

    c = CriterionInput.model_validate(_box_criterion(
        {"mode": "fast", "refine": "marks"}, model=SOLO,
        reference={"combine": "mean", "boxes": {"ask": False}}))
    stored = _as_reference_criterion(c)
    assert stored.options.reference is None
    assert stored.resolved_options()["boxes"] == c.resolved_options()["boxes"]
    assert stored.options.boxes.mode == "fast"
    assert CriterionInput.model_validate(stored.model_dump(mode="json")).resolved_options() == (
        stored.resolved_options())


# ---------------------------------------------------------------------------
# Wiring (analysis/llm_eval.py): the loop runs per options.boxes
# ---------------------------------------------------------------------------


@pytest.fixture
def located(monkeypatch):
    """Record every ``locate_criterion`` call's keywords, then run the real loop."""
    calls: list[dict] = []
    real = llm_boxes.locate_criterion

    async def recording(name, **kwargs):
        calls.append(kwargs)
        return await real(name, **kwargs)

    monkeypatch.setattr(llm_boxes, "locate_criterion", recording)
    return calls


def _pipeline(monkeypatch, criterion: dict, model: BoxModel, *, score=10, readout=CONFIDENT):
    """The whole pipeline on a synthetic page: the reasoned scoring call answers ``score``,
    a fast / adaptive scoring readout (label ``fast/…``) reads ``readout``, and the box loop
    posts to ``model`` (scripted at ``_send``). Returns ``(entry, rows)``."""
    from analysis import pipeline as analysis_pipeline
    from documents import loading

    from test_llm_boxes import _png_bytes, _scoring_call

    real_readout = inference_reading.call_readout

    async def call_readout(prompt, *, label, model=None, **kwargs):
        if label.startswith("fast/"):
            return _option_readout(readout)
        return await real_readout(prompt, label=label, model=model, **kwargs)

    store = _Rows()
    monkeypatch.setattr(calling, "call_model", _scoring_call(score))
    monkeypatch.setattr(inference_reading, "call_readout", call_readout)
    monkeypatch.setattr(transport, "_send", model)
    monkeypatch.setattr(ledger, "usage_store", store)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    doc = loading.load_document_bytes(_png_bytes(), "page.png", "image/png", keep_source=True)
    result = asyncio.run(
        analysis_pipeline.analyze_document(doc, [CriterionInput.model_validate(criterion)]))
    return result["assessment"]["per_criterion_scores"][criterion["name"]], store.rows


@pytest.mark.parametrize("mode", [None, "reasoned", "fast", "adaptive"])
def test_a_fast_loop_runs_after_every_scoring_mode(monkeypatch, located, mode):
    """llm_eval passes box_mode and max_attempts from box_loop_settings; the box mode never
    follows options.mode."""
    options = {"model": SOLO, **({"mode": mode} if mode else {})}
    model = BoxModel(asks=[{"bbox": GOOD_BOX, "confidence": 90, "reason": "x"}],
                     visible=[CONFIDENT])
    entry, rows = _pipeline(monkeypatch, _box_criterion(
        {"mode": "fast", "max_attempts": 2}, **options), model)
    assert entry["status"] == "ok" and entry["score"] == 10
    assert [(k["box_mode"], k["max_attempts"]) for k in located] == [("fast", 2)]
    assert [(r["kind"], r["label"]) for r in rows if r["kind"].startswith("fast_")] == [
        ("fast_ask", f"bbox_fast/{NAME}#1"), ("fast_verify", f"verify_fast/{NAME}#1")]
    loc = entry["localization"]
    assert loc["accepted_attempt"] == 1 and loc["attempts"][0]["mode"] == "fast"
    assert entry["options_used"]["boxes"]["mode"] == "fast"


@pytest.mark.parametrize("mode, readout, score", [
    ("fast", {"1": 0.9, "0": 0.1}, 10), ("reasoned", CONFIDENT, 3)])
def test_the_gate_is_unchanged_under_a_fast_loop(monkeypatch, located, mode, readout, score):
    """The box gate reads the reported score, whatever produced it: a low fast readout or a
    low reasoned score is not located, the fast loop included (3b P14)."""
    model = BoxModel()
    entry, rows = _pipeline(monkeypatch, _box_criterion({"mode": "fast"}, model=SOLO, mode=mode),
                            model, score=score, readout=readout)
    assert entry["score"] < 7
    assert located == [] and model.prompts == []
    assert entry["localization"]["calls"] == 0


def test_a_run_time_missing_fast_block_skips_the_loop(monkeypatch, located):
    """P6: a criterion validated against a registry that had the fast block (here: built
    without the model rules) on a model that has none at run time — the loop is skipped with
    a WARNING, never run reasoned, never a unit error; the scored outcome is unchanged."""
    from service.log import logger

    warnings: list[str] = []
    monkeypatch.setattr(logger, "warning",
                        lambda message, *args: warnings.append(message % args))
    model = BoxModel(asks=[{"bbox": GOOD_BOX}], verify_json=[{"score": 9, "reason": "ok"}])
    entry, rows = _pipeline(monkeypatch, _box_criterion({"mode": "fast"},
                                                        model="muse-glimmer"), model)
    assert entry["status"] == "ok" and entry["score"] == 10 and entry["verdict"] == "PASS"
    assert located == [] and model.prompts == [] and rows == []
    assert entry["localization"] == {"attempts": [], "accepted_attempt": None, "calls": 0}
    assert entry["regions"] == []
    assert entry["options_used"]["boxes"]["mode"] == "fast"
    assert len(warnings) == 1
    assert "options.boxes.mode fast needs a fast block" in warnings[0]
    assert "muse-glimmer" in warnings[0] and NAME in warnings[0]


class _GuideStub:
    """A ``CriterionGuide`` stand-in for ``_box_reference_entry``."""

    def __init__(self, applied: bool, note=None):
        self.applied, self.note = applied, note


def _reference_entry(*, applied=True, note=None, knobs_on=False):
    from analysis import llm_eval

    loc = llm_boxes.Localization()
    ctx = SimpleNamespace(item=0, references=None)
    return llm_eval._box_reference_entry(NAME, ctx, _GuideStub(applied, note), None, loc,
                                         knobs_on)


def test_the_box_loops_reference_note_is_the_same_in_both_box_modes(monkeypatch):
    """The note, in order: the guide's own when it did not apply; else the every-step-off
    notes — no box-mode case (ZT-603 phase 7b, D: a fast loop is guided like a reasoned one)."""
    entry = _reference_entry()
    assert entry["applied"] is False and entry["note"] == "the CLASSIFIER_REFERENCE_BOX_* knobs are off"
    assert (entry["ask"], entry["refine"], entry["verify"], entry["examples"]) == (
        False, False, False, [])
    assert _reference_entry(applied=False, note="no listed reference matched")["note"] == (
        "no listed reference matched")
    monkeypatch.setattr(criterion_options, "REFERENCE_BOX_ASK", True)
    assert _reference_entry()["note"] == (
        "options.reference.boxes turns every step off for this criterion")
