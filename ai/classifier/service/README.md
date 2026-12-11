# `service`

The process itself: the 'classifier' logger and the process-wide settings (the /data root, the log level, the model calls' and document fetch's connect timeout). Imports nothing of the service.

## Modules

| Module | What it holds |
|---|---|
| `log.py` | The process logger ('classifier'). |
| `settings.py` | DATA_DIR (CLASSIFIER_DATA_DIR, compose-fixed: the /data root payloads, artifacts and references live under), LOG_LEVEL, HTTP_CONNECT_TIMEOUT (the TCP connect of the model calls and of a document URL fetch; the detector client and the SVG image fetch set their own). |

## Environment variables

- CLASSIFIER_DATA_DIR (compose-fixed)
- LOG_LEVEL

## Rules

- Every service module logs through `from service.log import logger` (one logger name,
  'classifier', in every line), never its own `logging.getLogger(__name__)`: `main.py` sets its
  level from LOG_LEVEL once, and `common.correlation.context.RequestIDFilter` stamps each record
  with the request id.
