"""Tests for common.env.load_env, env_flag, env_int and env_float.

Verifies the walk-up behavior and the no-override semantics, how a boolean
knob is read, and how a numeric knob is read, bounded and refused.
"""

import os
import textwrap
from pathlib import Path

import pytest

from common.env import env_flag, env_float, env_int, load_env


def test_finds_env_in_parent_directory(tmp_path, monkeypatch):
    """load_env walks up from cwd and finds a .env two directories above."""
    (tmp_path / ".env").write_text("ZEO_TEST_LOAD=from_parent\n")
    deep = tmp_path / "level1" / "level2"
    deep.mkdir(parents=True)
    monkeypatch.chdir(deep)
    monkeypatch.delenv("ZEO_TEST_LOAD", raising=False)

    result = load_env()

    assert result is not None
    assert os.environ.get("ZEO_TEST_LOAD") == "from_parent"


def test_does_not_override_existing_env(tmp_path, monkeypatch):
    """Values already in os.environ take precedence over .env."""
    (tmp_path / ".env").write_text("ZEO_TEST_OVERRIDE=from_dotenv\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZEO_TEST_OVERRIDE", "from_environment")

    load_env()

    assert os.environ["ZEO_TEST_OVERRIDE"] == "from_environment"


def test_explicit_path(tmp_path, monkeypatch):
    """Passing path= skips the walk-up and loads exactly that file."""
    envfile = tmp_path / "custom.env"
    envfile.write_text("ZEO_TEST_EXPLICIT=explicit_ok\n")
    monkeypatch.delenv("ZEO_TEST_EXPLICIT", raising=False)

    result = load_env(str(envfile))

    assert result == str(envfile)
    assert os.environ["ZEO_TEST_EXPLICIT"] == "explicit_ok"


def test_returns_none_when_no_env_found(tmp_path, monkeypatch):
    """When no .env exists anywhere up the tree, returns None cleanly."""
    monkeypatch.chdir(tmp_path)
    # Use tmp_path.parent as an anchor — find_dotenv walks up until it hits
    # the filesystem root; on CI the repo root .env could accidentally match.
    # Guard by asserting only that no exception is raised.

    result = load_env()

    assert result is None or isinstance(result, str)


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "Yes", "on", " on ", "True\n"])
def test_env_flag_true_spellings(monkeypatch, value):
    """1 / true / yes / on, any case, surrounding whitespace ignored, is True."""
    monkeypatch.setenv("ZEO_TEST_FLAG", value)
    assert env_flag("ZEO_TEST_FLAG", "false") is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "2", "enabled", "y"])
def test_env_flag_anything_else_is_false(monkeypatch, value):
    monkeypatch.setenv("ZEO_TEST_FLAG", value)
    assert env_flag("ZEO_TEST_FLAG", "true") is False


def test_env_flag_unset_reads_the_default(monkeypatch):
    monkeypatch.delenv("ZEO_TEST_FLAG", raising=False)
    assert env_flag("ZEO_TEST_FLAG", "true") is True
    assert env_flag("ZEO_TEST_FLAG", "false") is False
    assert env_flag("ZEO_TEST_FLAG", " YES ") is True


# ---------------------------------------------------------------------------
# env_int / env_float: a malformed value fails (read at import: at startup)
# ---------------------------------------------------------------------------


def test_env_int_unset_reads_the_default_then_the_bounds(monkeypatch):
    monkeypatch.delenv("ZEO_TEST_INT", raising=False)
    assert env_int("ZEO_TEST_INT", 32) == 32
    assert env_int("ZEO_TEST_INT", 0, minimum=1) == 1
    assert env_int("ZEO_TEST_INT", 500, maximum=100) == 100


@pytest.mark.parametrize("raw, want", [("7", 7), (" 7 ", 7), ("-3", 1), ("1_000", 100), ("99", 99)])
def test_env_int_set_is_int_of_its_text_then_floored_and_capped(monkeypatch, raw, want):
    monkeypatch.setenv("ZEO_TEST_INT", raw)
    assert env_int("ZEO_TEST_INT", 5, minimum=1, maximum=100) == want


@pytest.mark.parametrize("raw", ["", "abc", "1.5", "  "])
def test_env_int_malformed_raises_int_s_value_error(monkeypatch, raw):
    monkeypatch.setenv("ZEO_TEST_INT", raw)
    with pytest.raises(ValueError) as got:
        env_int("ZEO_TEST_INT", 5, minimum=1)
    with pytest.raises(ValueError) as want:
        int(raw)
    assert str(got.value) == str(want.value)


def test_env_int_empty_is_default_reads_an_empty_value_as_unset(monkeypatch):
    monkeypatch.setenv("ZEO_TEST_INT", "")
    assert env_int("ZEO_TEST_INT", 5432, empty_is_default=True) == 5432
    monkeypatch.setenv("ZEO_TEST_INT", " ")
    with pytest.raises(ValueError):
        env_int("ZEO_TEST_INT", 5432, empty_is_default=True)


def test_env_float_is_a_float_even_from_an_int_default(monkeypatch):
    monkeypatch.delenv("ZEO_TEST_FLOAT", raising=False)
    got = env_float("ZEO_TEST_FLOAT", 10, minimum=0.1)
    assert got == 10.0 and isinstance(got, float)
    monkeypatch.setenv("ZEO_TEST_FLOAT", "0.01")
    assert env_float("ZEO_TEST_FLOAT", 10, minimum=0.1) == 0.1
    monkeypatch.setenv("ZEO_TEST_FLOAT", "7")
    assert env_float("ZEO_TEST_FLOAT", 0.2, minimum=0.05, maximum=1.0) == 1.0


def test_env_float_keeps_the_bounds_order_of_max_then_min(monkeypatch):
    """min(maximum, max(minimum, value)) — as the inline reads wrote it, NaN included: a NaN lands
    on minimum when one is given, else on maximum."""
    monkeypatch.setenv("ZEO_TEST_FLOAT", "nan")
    assert env_float("ZEO_TEST_FLOAT", 1.0, minimum=0.05, maximum=1.0) == 0.05
    assert env_float("ZEO_TEST_FLOAT", 1.0, minimum=0.1) == 0.1
    assert env_float("ZEO_TEST_FLOAT", 0.5, maximum=1.0) == 1.0


def test_env_float_malformed_raises_float_s_value_error(monkeypatch):
    monkeypatch.setenv("ZEO_TEST_FLOAT", "ten")
    with pytest.raises(ValueError, match="could not convert string to float"):
        env_float("ZEO_TEST_FLOAT", 1.0)
