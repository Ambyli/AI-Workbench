#!/usr/bin/env python3
"""SQL text outside a queries module: an advisory report, never a gate.

The classifier's architecture keeps every SQL statement in one ``queries.py``
module of the package that owns the store (``usage/queries.py``, ...), and the
SQL a shared helper must run in ``common.postgres``; logic only runs it. This
lists every string literal anywhere else that reads as a SQL statement — a
``SELECT`` / ``INSERT INTO`` / ``UPDATE … SET`` / ``DELETE FROM`` / ``CREATE`` /
``ALTER`` / ``DROP`` / ``TRUNCATE`` / ``WITH … AS`` at its start (implicitly
concatenated literals and f-strings are read whole; docstrings are left out) —
and always exits 0.

    check_sql.py [--tests] [<path>...]
        Every git-visible ``*.py`` (tracked, or new and not ignored) under each
        path; none = ``ai/classifier``. Test files (``unit-tests/``, a
        ``tests/`` directory, ``test_*.py``, ``conftest.py``) are left out
        unless ``--tests`` (the walk and the test rule are ``repo_files``',
        shared with ``check_sizes.py``). Allowed: any file named ``queries.py``,
        and ``shared/common/src/common/postgres/``.

Only a statement is found: a filter predicate (``"job_id = {}"``) or a column
name passed to a builder cannot be told from other text, so keeping those in
the queries module too is the reviewer's to check.

Run from the repo root: ``uv run --no-sync python scripts/check_sql.py``.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import re
from typing import Iterator, List, Optional, Tuple

import repo_files

DEFAULT_PATHS = ("ai/classifier",)
QUERIES_NAME = "queries.py"
ALLOWED_DIRS = ("shared/common/src/common/postgres/",)
# A statement's opening words. Upper case: every statement in this repo is written so, and
# prose that merely mentions a keyword ("select the …") is not SQL.
STATEMENT = re.compile(
    r"^\s*(?:SELECT\b|INSERT\s+INTO\b|UPDATE\s+\S+\s+SET\b|DELETE\s+FROM\b|CREATE\s+"
    r"(?:TABLE|INDEX|UNIQUE|SCHEMA|EXTENSION|TYPE|OR\s+REPLACE)\b|ALTER\s+TABLE\b|DROP\s+"
    r"(?:TABLE|INDEX|SCHEMA)\b|TRUNCATE\b|WITH\s+\w+\s+AS\b)"
)
SHOWN_CHARS = 70


def is_allowed(path: pathlib.Path) -> bool:
    rel = path.relative_to(repo_files.ROOT).as_posix()
    return path.name == QUERIES_NAME or any(rel.startswith(d) for d in ALLOWED_DIRS)


def _text(node: ast.AST) -> Optional[str]:
    """A string literal's text; an f-string's literal parts with ``{…}`` for each field."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{…}" for v in node.values)
    return None


def _docstrings(tree: ast.AST) -> set:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and _text(body[0].value) is not None:
                out.add(id(body[0].value))
    return out


def statements(path: pathlib.Path) -> Iterator[Tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    skip = _docstrings(tree)
    inner = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            inner.update(id(v) for v in node.values)
    for node in ast.walk(tree):
        if id(node) in skip or id(node) in inner:
            continue
        text = _text(node)
        if text is not None and STATEMENT.match(text):
            yield node.lineno, " ".join(text.split())[:SHOWN_CHARS]


def found(paths: List[str], tests: bool) -> List[Tuple[pathlib.Path, int, str]]:
    rows = []
    for path in repo_files.python_files(paths):
        if not path.exists() or is_allowed(path) or (not tests and repo_files.is_test(path)):
            continue
        rows.extend((path, line, text) for line, text in statements(path))
    return sorted(rows, key=lambda row: (str(row[0]), row[1]))


def report(rows: List[Tuple[pathlib.Path, int, str]]) -> str:
    files = sorted({p for p, _, _ in rows})
    lines = [f"SQL outside a queries module: {len(rows)} statement(s) in {len(files)} file(s)."]
    for path in files:
        lines.append(f"\n  {path.relative_to(repo_files.ROOT).as_posix()}")
        lines.extend(f"    {line:>5}  {text}" for p, line, text in rows if p == path)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", help=f"paths to check (default: {' '.join(DEFAULT_PATHS)})")
    parser.add_argument("--tests", action="store_true", help="include test files")
    args = parser.parse_args(argv)
    print(report(found(args.paths or list(DEFAULT_PATHS), args.tests)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
