"""The artifact file-name grammar both ways: layer_name, base_image_name, artifact_url,
REFERENCES_NAME, and the parsers — LAYER_FILE_RE and FORMAT_FOR_SUFFIX (the labeler's and the
routes'), _BASE_FILE_RE and _TEXT_FILE_RE (the labeler's), TEXT_TXT_RE (the routes').
"""

from __future__ import annotations

import re
from typing import Optional

from artifacts.settings import LAYER_FILE_SUFFIXES

_SUFFIX = dict(LAYER_FILE_SUFFIXES)

# The references record a guided job writes (analysis.pipeline).
REFERENCES_NAME = "references.json"


def artifact_url(job_id: str, name: str) -> str:
    """The path the artifact file endpoint serves ``name`` at.

    Relative on purpose: the same job is reachable directly on :8005 and
    through LiteLLM's ``/v1/classifier`` pass-through, and a stored absolute
    URL would be wrong for one of them.
    """
    return f"/jobs/{job_id}/artifacts/{name}"


def base_image_name(page: int) -> str:
    """``p{n}.base.jpg`` — the un-annotated item every preview is built on."""
    return f"p{page}.base.jpg"


def layer_name(fmt: str, slug: Optional[str] = None, page: int = 0) -> str:
    """``p{n}.svg`` / ``p{n}.<slug>.layer.png`` / … for one format."""
    middle = f"{slug}." if slug else ""
    return f"p{page}.{middle}{_SUFFIX[fmt]}"


# The name grammar of this directory. ``n`` is the global item, ``i`` the document; a slug is
# common.vision's lowercase [a-z0-9-] (always ending in a hash, so it can never be "base" or
# "layer").
# A layer (artifacts._labelling's and api.artifacts'): p{n}.svg | p{n}.layer.png |
# p{n}.preview.jpg, optionally with a criterion slug in the middle: p{n}.<slug>.svg.
LAYER_FILE_RE = re.compile(
    r"^p(?P<item>\d+)\.(?:(?P<slug>[a-z0-9][a-z0-9-]*)\.)?"
    r"(?P<suffix>svg|layer\.png|preview\.jpg)$"
)
# The base image and a text layer's JSON (artifacts._labelling's).
_BASE_FILE_RE = re.compile(r"^p(?P<item>\d+)\.base\.jpg$")
_TEXT_FILE_RE = re.compile(
    r"^text\.(?:p(?P<item>\d+)|d(?P<document>\d+))\.[A-Za-z0-9_-]+\.json$"
)
# A layer file's suffix → its format (artifacts._labelling's and api.artifacts').
FORMAT_FOR_SUFFIX = {suffix: fmt for fmt, suffix in LAYER_FILE_SUFFIXES}
# text.p{n}.<key>.txt / text.d{i}.<key>.txt → the matching .json's text (api.artifacts').
TEXT_TXT_RE = re.compile(r"^text\.(?P<key>[A-Za-z0-9_.-]+)\.txt$")
