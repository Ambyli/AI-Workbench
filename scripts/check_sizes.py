#!/usr/bin/env python3
"""Python source files over the size limits: an advisory report, never a gate.

Over ``CONSIDER_LINES`` (500), consider splitting a file; over ``SPLIT_LINES``
(800), split it -- into a same-name package by responsibility, not into halves.
The report lists both groups, largest first, and always exits 0.

    check_sizes.py [--tests] [<path>...]
        Every git-visible ``*.py`` (tracked, or new and not ignored) under each
        path; none = ``ai``, ``shared``, ``widget`` and ``scripts``. Test files
        (``unit-tests/``, a ``tests/`` directory, ``test_*.py``, ``conftest.py``)
        are left out unless ``--tests``. The walk and the test rule are
        ``repo_files``' (shared with ``check_sql.py``).

Run from the repo root: ``uv run --no-sync python scripts/check_sizes.py``.
"""

from __future__ import annotations

import argparse
import pathlib
from typing import List, Optional, Tuple

import repo_files

CONSIDER_LINES = 500
SPLIT_LINES = 800
DEFAULT_PATHS = ("ai", "shared", "widget", "scripts")


def line_count(path: pathlib.Path) -> int:
    with path.open("rb") as handle:
        return sum(1 for _ in handle)


def sized(paths: List[str], tests: bool) -> List[Tuple[int, pathlib.Path]]:
    return sorted(
        (
            (line_count(p), p)
            for p in repo_files.python_files(paths)
            if p.exists() and (tests or not repo_files.is_test(p))
        ),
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
        lines.extend(f"  {n:>6}  {p.relative_to(repo_files.ROOT).as_posix()}" for n, p in group)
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
