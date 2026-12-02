# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/_secrets.py: env-line parsing (one matching pair of quotes) and the
world-readable warning. Every value is invented."""
import importlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


@pytest.fixture
def sec(tmp_path, monkeypatch):
    monkeypatch.setenv("SB_HOST_ENV", str(tmp_path / "none.env"))
    monkeypatch.setenv("BRAIN_ENV_FILE", str(tmp_path / "none2.env"))
    sys.modules.pop("_secrets", None)
    mod = importlib.import_module("_secrets")
    yield mod
    sys.modules.pop("_secrets", None)


@pytest.mark.parametrize("line,expect", [
    ('K=abc', "abc"),
    ('K="abc"', "abc"),
    ("K='abc'", "abc"),
    ('K="a b"', "a b"),
    ('export K="abc"', "abc"),
    ('K=  "abc"  ', "abc"),
    ("K='\"abc\"'", '"abc"'),            # only ONE pair removed
    ('K="\'abc\'"', "'abc'"),
    ('K="abc', '"abc'),                  # unmatched: the quote is part of the value
    ('K=abc"', 'abc"'),
    ("K='abc\"", "'abc\""),              # mismatched pair
    ('K=pa"ss', 'pa"ss'),
    ('K=pa\'ss\'', "pa'ss'"),
    ('K="abc\\"', 'abc\\'),              # no escape processing: backslash is literal
    ('K=""', ""),
    ('K="', '"'),
    ("K=a=b", "a=b"),
])
def test_unquote_strips_one_matching_pair_only(sec, line, expect):
    assert sec._parse_env_line(line) == ("K", expect)


def test_comments_blank_and_no_equals(sec):
    for line in ("", "   ", "# K=1", "novalue"):
        assert sec._parse_env_line(line) is None


def test_warns_on_secretish_key_in_world_readable_file(tmp_path, monkeypatch, capsys):
    f = tmp_path / "host.env"
    f.write_text("LITELLM_KEY=sk-not-real\nSB_MAIL_PREFIX=ERI\n")
    f.chmod(0o644)
    monkeypatch.setenv("SB_HOST_ENV", str(f))
    monkeypatch.setenv("BRAIN_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.delenv("LITELLM_KEY", raising=False)
    sys.modules.pop("_secrets", None)
    importlib.import_module("_secrets")
    err = capsys.readouterr().err
    assert "world-readable" in err and "LITELLM_KEY" in err
    assert "sk-not-real" not in err                 # never the value
    sys.modules.pop("_secrets", None)


def test_no_warning_for_0600_or_for_non_secret_keys(tmp_path, monkeypatch, capsys):
    a = tmp_path / "a.env"
    a.write_text("LITELLM_KEY=x\n")
    a.chmod(0o600)
    b = tmp_path / "b.env"
    b.write_text("SB_MAIL_PREFIX=ERI\nBRAIN_ENV_FILE=/x\n")
    b.chmod(0o644)
    monkeypatch.setenv("SB_HOST_ENV", str(b))
    monkeypatch.setenv("BRAIN_ENV_FILE", str(a))
    monkeypatch.delenv("LITELLM_KEY", raising=False)
    sys.modules.pop("_secrets", None)
    m = importlib.import_module("_secrets")
    m.get("LITELLM_KEY")
    assert capsys.readouterr().err == ""
    sys.modules.pop("_secrets", None)
