"""The repo's git-visible Python files and which of them are tests: the file walk the
advisory reports (``check_sizes.py``, ``check_sql.py``) share.

    python_files(paths)   every git-visible ``*.py`` (tracked, or new and not ignored) under
                          each path, sorted
    is_test(path)         a test file: under ``unit-tests/`` or a ``tests/`` directory, a
                          ``test_*.py``, or a ``conftest.py``

``ROOT`` is the repo root (this file's directory's parent); git runs there.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import List

ROOT = pathlib.Path(__file__).resolve().parents[1]

TEST_DIRS = ("unit-tests", "tests")


def python_files(paths: List[str]) -> List[pathlib.Path]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *paths],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return sorted({ROOT / line for line in out.splitlines() if line.endswith(".py")})


def is_test(path: pathlib.Path) -> bool:
    rel = path.relative_to(ROOT)
    return (
        any(part in TEST_DIRS for part in rel.parts[:-1])
        or rel.name.startswith("test_")
        or rel.name == "conftest.py"
    )
