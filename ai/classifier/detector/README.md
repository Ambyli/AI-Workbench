# `detector`

The client of the ai/detector service (detector.client: the configured entry points is_configured / status / detect_page and the HTTP body under them) and its settings (detector.settings: DETECTOR_URL is read there at call time, the other three are imported by name).

## Modules

| Module | What it holds |
|---|---|
| `client.py` | The configured detector entry points: is_configured, status, detect_page (chunked labels), and the HTTP body under them (DetectorUnavailable, DetectorStats, the page-result merge, the error detail). |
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
threshold, timeout and chunk size): POST an image and a list of free-text labels,
get boxes back. It is what lets an arbitrary
``has bicycle`` criterion localise — and be scored — without a vision-LLM
call.

Nothing is re-exported. Callers write ``from detector import client as
detector_client`` and reach the module itself; ``is_configured()`` reads
``detector.settings.DETECTOR_URL`` at call time, and a test points that at a
stub by setting that module attribute.

What the PIPELINE does with the boxes is ``analysis.detector_eval``; this
package is only the transport.
