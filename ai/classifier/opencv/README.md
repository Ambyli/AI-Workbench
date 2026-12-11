# `opencv`

The OpenCV detector library (GET /cv-detectors): one module per detector with its measurement and verdict curve, each declared with @describes(DetectorSpec) beside it, and REGISTRY.

## Modules

| Module | What it holds |
|---|---|
| `_blur.py` (internal to the package) | The blur detector. |
| `_exposure.py` (internal to the package) | The exposure detector. |
| `_faces.py` (internal to the package) | The faces detector. |
| `_lettering.py` (internal to the package) | The lettering detector (text-like edge blocks): detect_text. |
| `_masking.py` (internal to the package) | A binary mask -> simplified polygons; a detector's box as a region dict. |
| `_sky.py` (internal to the package) | The sky detector. |
| `_vegetation.py` (internal to the package) | The vegetation detector. |
| `_water.py` (internal to the package) | The water detector. |
| `measurement.py` | A detector's declared detail and its assembled result: Measurement, DetectorSpec, @describes, spec_of, cv_result (clamped into its verdict's band), _clean (numpy values). |
| `registry.py` | REGISTRY (name -> detector function; imports every detector in its order) and get_detector (exact, then fuzzy). |
| `settings.py` | Every OpenCV detector's measurement parameters and verdict cut points (CV_*, BLUR_*, EXPOSURE_*), the region extraction limits, the name-match cutoff. |
| `wording.py` | The OpenCV detectors' caller-facing prose: _COVERAGE_THRESHOLDS (what pass_above / marginal_from mean, shared by the coverage detectors' declarations). |

## Environment variables

None.

## Rules

- @describes(DetectorSpec) on each detector; REGISTRY is the lookup GET /cv-detectors serves; a detector's curve shape between its cut points is its definition
- REGISTRY's rows are in the order GET /cv-detectors and the generated schemas read; @describes only attaches the spec to its function (no global registry), so the order the detector modules load in changes nothing (registry.py imports them in the order the old cv package loaded them)
- The detector modules are internal (`_name.py`): service code reaches a detector through REGISTRY / get_detector only

## From cv/__init__.py

OpenCV detectors: the registry, and the name -> detector lookup.

Every CV detection function in the service lives in this package, one
module per detector, split by what it answers:

    _blur.py, _exposure.py   whole-page measurements — ``check_blur``,
                             ``check_exposure``. They emit no regions: a
                             full-frame box is not an answer to "where".
    _vegetation.py, _sky.py, _faces.py, _water.py, _lettering.py
                             "is X in this page?" — vegetation, sky, faces,
                             water, text. Each emits ``regions`` alongside
                             its score.
    _masking.py              the two shared shapes those regions are built with.

All detectors share one return shape, built by ``opencv.measurement.cv_result``
(§ From cv/result.py below lists every key). The one key a detector decides
for itself:
    regions    : list  optional — WHERE the detector found what it scored, in
                       WORKING-IMAGE coordinates (the <=1000-px resize, not the
                       original page). ``analysis.cv_eval._cv_regions``
                       divides by the page's ``working_scale`` and stamps the
                       page index, which is what puts them in the original
                       space every stored Region lives in.

Adding a new detector
---------------------
1. Write a module ``_<name>.py`` with def detect_X(image) -> dict, declared
   beside it with ``@describes(DetectorSpec(...))`` and built with ``cv_result``
   (``opencv.measurement``); its parameters and cut points go in ``settings.py``.
2. Emit ``regions`` when the detector knows where it looked; omit the key
   entirely when it does not.
3. Import it in ``registry.py`` and add it to REGISTRY with one or more
   lowercase criterion name strings.
4. Rebuild the container — no other changes needed.

Process flow position: ``opencv.registry.get_detector`` is called for each
type="cv" criterion by ``analysis.cv_eval`` (the detector then runs on the
page's working image in a worker thread; a name with no match uses the
criterion's ``options.fallback``), by ``api.criterion_options`` (whether a
``cv`` name falls back to the llm), by ``api.schemas`` (a cv criterion's
description) and by ``api.assess`` (whether a cv name falls back to the
detector).
A document with no page image (.txt / .docx) skips cv
criteria. ``opencv.registry.REGISTRY`` is also read by ``api.introspection`` for
GET /cv-detectors.

## From cv/features.py

Feature detectors: is X in this page, and where.

Five "is it there?" detectors, each of which localises what it scored:

    detect_vegetation — HSV green masking
    detect_sky        — upper-region blue/grey analysis
    detect_faces      — OpenCV Haar cascade (frontal faces)
    detect_water      — blue/teal hue + flat-texture validation
    detect_text       — Sobel edge density per block, merged into columns

Every one of them emits ``regions`` built from the SAME mask or boxes the
score was measured from, so the overlay and the number can never describe
different things — a blue car excluded from ``detect_water``'s score is
excluded from its regions too.

Coordinates are in the WORKING image the detector was handed;
``analysis.cv_eval`` rescales them into original page pixels.

Process flow position: registered in ``opencv.registry.REGISTRY`` and run by
``analysis.cv_eval.evaluate``.

## From cv/result.py

Every detector builds its result here, so the numbers are data and the
sentence is the ``reason``:

    {
      "score": 1-10, "verdict": "PASS" | "MARGINAL" | "FAIL", "confidence": 0-100,
      "method": "cv",
      "reason": "a sentence, for a person",
      "detail": {
        "detector":     the detector function's name,
        "metric":       the ONE headline number's name,
        "value":        that number,
        "measurements": every number the detector counted, keyed by name,
        "thresholds":   the lines that decide the score / verdict,
        "parameters":   the ``opencv.settings`` values it measured with,
        "state":        a categorical outcome, when there is one
                        ("underexposed" / "normal" / "overexposed", ...)
      },
      "regions": [...]      # feature detectors only
    }

``score`` is always inside its ``verdict``'s band (ZT-603 phase 3b): a detector's
curve decides the verdict and the score's place on the scale, and ``cv_result`` clamps the
score into the default band of the verdict the detector returned (``scoring.banding.score_band`` —
PASS 7-10, MARGINAL 4-6, FAIL 1-3). So a cv score never contradicts its own verdict (an
exposure PASS at 3, a vegetation MARGINAL at 9 were possible before), and no verdict moves.

``metric`` / ``value`` are the same two keys on every detector, so a consumer
comparing pages or jobs never has to know which detector ran. Names carry
their unit: ``*_ratio`` is 0-1, ``*_px`` is pixels, ``*_count`` a count.
Pixel figures are in the WORKING image the detector was handed (≤1000 px on
the long side); ``analysis.cv_eval`` adds that frame as ``detail.image``.

What each detector returns is also DECLARED, next to it, with the
``@describes`` decorator: its technique, headline metric, every measurement
key (unit and meaning), threshold and parameter keys, and its possible
states. ``GET /cv-detectors`` serves those declarations, and
``unit-tests/classifier/test_cv_measurements.py`` runs every detector and
fails if its real output uses a key or state its declaration does not list —
so the endpoint cannot drift from the code.

Process flow position: imported by every detector module (``opencv._*``); the
specs are read by ``api.introspection`` (GET /cv-detectors) and by the
classifier's ``test_api_schemas.py`` (the generated ``measurements_*`` schemas).
