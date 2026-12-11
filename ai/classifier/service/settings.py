"""DATA_DIR (CLASSIFIER_DATA_DIR, compose-fixed: the /data root payloads, artifacts and references
live under), LOG_LEVEL, HTTP_CONNECT_TIMEOUT (the TCP connect of the model calls and of a document
URL fetch; the detector client and the SVG image fetch set their own).
"""

from __future__ import annotations

import os

# DATA_DIR is the volume root for everything that stays on FILES: the
# payloads of queued jobs, the per-job artifact directories, and the
# reference files.
DATA_DIR: str = os.environ.get("CLASSIFIER_DATA_DIR", "/data")

# Set LOG_LEVEL=DEBUG in docker-compose.classifier.yml to see per-step debug
# output across all modules.  INFO (default) shows the key decision points.
LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO").upper()

# HTTP_CONNECT_TIMEOUT: seconds to wait while establishing the TCP connection.
HTTP_CONNECT_TIMEOUT: float = 10.0
