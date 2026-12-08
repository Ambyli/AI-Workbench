#!/usr/bin/env python3
"""Python source files over the size limits: an advisory report, never a gate.

Over ``CONSIDER_LINES`` (500), consider splitting a file; over ``SPLIT_LINES``
(800), split it -- into a same-name package by responsibility, not into halves.
The report lists both groups, largest first, and always exits 0.

    check_sizes.py [--tests] [<path>...]
        Every git-visible ``*.py`` (tracked, or new and not ignored) under each
        path; none = ``ai``, ``shared``, ``widget`` and ``scripts``. Test files
        (``unit-tests/``, a ``tests/`` directory, ``test_*.py``, ``conftest.py``)
        are left out unless ``--tests``.

Run from the repo root: ``uv run --no-sync python scripts/check_sizes.py``.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
from typing import List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parents[1]

CONSIDER_LINES = 500
SPLIT_LINES = 800
DEFAULT_PATHS = ("ai", "shared", "widget", "scripts")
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


def line_count(path: pathlib.Path) -> int:
    with path.open("rb") as handle:
        return sum(1 for _ in handle)


def sized(paths: List[str], tests: bool) -> List[Tuple[int, pathlib.Path]]:
    return sorted(
        ((line_count(p), p) for p in python_files(paths) if p.exists() and (tests or not is_test(p))),
        key=lambda pair: (-pair[0], str(pair[1])),
    )


def report(rows: List[Tuple[int, pathlib.Path]]) -> str:
    split = [(n, p) for n, p in rows if n > SPLIT_LINES]
    consider = [(n, p) for n, p in rows if CONSIDER_LINES < n <= SPLIT_LINES]
    lines = [f"{len(rows)} files checked."]
    for title, group in (
        (f"Split (over {SPLIT_LINES} lines)", split),
        (f"Consider splitting (over {CONSIDER_LINES} lines)", consider),
    ):
        lines.append(f"\n{title}: {len(group)}")
        lines.extend(f"  {n:>6}  {p.relative_to(ROOT).as_posix()}" for n, p in group)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", help=f"paths to check (default: {' '.join(DEFAULT_PATHS)})")
    parser.add_argument("--tests", action="store_true", help="include test files")
    args = parser.parse_args(argv)
    print(report(sized(args.paths or list(DEFAULT_PATHS), args.tests)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
