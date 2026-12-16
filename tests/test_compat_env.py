# SPDX-License-Identifier: MPL-2.0
"""brain_core.compat_env (SPEC 947.2.1): new wins, old works, both different = error, one deprecation line."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from brain_core import compat_env  # noqa: E402

NEW, OLD1, OLD2 = "ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API"  # compat:old-name


@pytest.fixture(autouse=True)
def _fresh():
    compat_env._WARNED.clear()


def test_default_when_nothing_is_set():
    assert compat_env.get(NEW, OLD1, OLD2, default="d", environ={}) == "d"
    assert compat_env.get(NEW, default=None, environ={}) is None


def test_new_name_wins_and_is_silent(capsys):
    assert compat_env.get(NEW, OLD1, OLD2, default="d", environ={NEW: "http://a"}) == "http://a"
    assert capsys.readouterr().err == ""


def test_old_name_works_with_one_deprecation_line(capsys):
    env = {OLD2: "http://b"}
    assert compat_env.get(NEW, OLD1, OLD2, default="d", environ=env) == "http://b"
    assert compat_env.get(NEW, OLD1, OLD2, default="d", environ=env) == "http://b"
    err = capsys.readouterr().err
    assert err.count("DEPRECATED") == 1 and OLD2 in err and NEW in err


def test_first_old_name_has_priority_over_the_second():
    assert compat_env.get(NEW, OLD1, OLD2, environ={OLD1: "x", OLD2: "x"}) == "x"


def test_empty_value_falls_back():
    assert compat_env.get(NEW, OLD1, default="d", environ={NEW: "", OLD1: "http://c"}) == "http://c"
    assert compat_env.get(NEW, OLD1, default="d", environ={NEW: ""}) == "d"


def test_same_value_in_both_is_fine_different_values_are_an_error():
    assert compat_env.get(NEW, OLD1, environ={NEW: "x", OLD1: "x"}) == "x"
    with pytest.raises(ValueError, match="ERI_BRAIN_API_URL"):
        compat_env.get(NEW, OLD1, environ={NEW: "x", OLD1: "y"})


def test_shared_copy_is_byte_identical():
    """The MCP, noop-bridge and vdirsyncer images do not carry brain_core: they copy shared/compat_env.py."""
    assert (ROOT / "shared/compat_env.py").read_bytes() == (ROOT / "packages/brain_core/compat_env.py").read_bytes()
