# `detector`

The classifier's entry points into the ai/detector service (detector.client: is_configured / status / stats_block / detect_page, on top of common.detector.client — the HTTP client itself) and its settings (detector.settings: DETECTOR_URL is read there at call time, the other three are imported by name).

## Modules

| Module | What it holds |
|---|---|
| `client.py` | The configured detector entry points: is_configured, status, stats_block (a job's DetectorStats as its result block) and detect_page — common.detector.client.detect_page (chunked labels, DetectorUnavailable, DetectorStats, the page-result merge) on DETECTOR_URL / _TIMEOUT_S / _MAX_LABELS_PER_CALL / _MIN_SCORE. |
| `settings.py` | DETECTOR_URL (empty = off), DETECTOR_MIN_SCORE, DETECTOR_TIMEOUT_S, DETECTOR_MAX_LABELS_PER_CALL. |

## Environment variables

- DETECTOR_URL (empty = off; read at call time)
- DETECTOR_MIN_SCORE
- DETECTOR_TIMEOUT_S
- DETECTOR_MAX_LABELS_PER_CALL (<= the detector's DETECTOR_MAX_LABELS)

## Rules

- Unreachable fails only the criteria that asked (status error)

## From detector/__init__.py

The open-vocabulary detector service, as this service's client sees it.

``client`` wraps the `ai/detector` container (``settings`` holds its URL,
threshold, timeout and chunk size) through ``common.detector.client``: POST an image
and a list of free-text labels, get boxes back. It is what lets an arbitrary
``has bicycle`` criterion localise — and be scored — without a vision-LLM
call.

Nothing is re-exported. Callers write ``from detector import client as
detector_client`` for the configured entry points and reach the module itself
(tests replace ``detector_client.detect_page``); the detector's types,
``DetectorUnavailable`` and ``DetectorStats``, are imported from their defining
module, ``common.detector.client``. Every entry point reads
``detector.settings.DETECTOR_URL`` at call time, and a test points that at a
stub by setting that module attribute.

What the PIPELINE does with the boxes is ``analysis.detector_eval``; this
package is only the configured way in — the transport is
``common.detector.client``.
