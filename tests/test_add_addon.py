# SPDX-License-Identifier: MPL-2.0
"""`./install.sh --add NAME --addon-url URL`: writes the registry the add-on reader parses; idempotent; refuses bad input."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from brain_core import addons  # noqa: E402


def _run(tmp, *args, env=None):
    e = {**os.environ, **(env or {})}
    return subprocess.run(["bash", str(tmp / "install.sh"), *args], cwd=tmp, env={**e, "ROOT": str(tmp)},
                          capture_output=True, text=True, timeout=60)


def _setup(tmp):
    (tmp / "install").mkdir()
    for f in ("lib.sh", "add-addon.sh"):
        (tmp / "install" / f).write_text((ROOT / "install" / f).read_text())
    (tmp / "install.sh").write_text((ROOT / "install.sh").read_text())
    (tmp / ".env").write_text("A=1\n")
    (tmp / "brain-assist.env").write_text("B=2\n")


def _read(p):
    return {k: v for k, _, v in (ln.partition("=") for ln in p.read_text().splitlines() if "=" in ln)}


def test_add_registers_and_the_reader_parses_it(tmp_path):
    _setup(tmp_path)
    tok = tmp_path / "tok"
    tok.write_text("secret-token\n")
    r = _run(tmp_path, "--add", "finance", "--addon-url", "http://finance-agent:8000/", "--addon-token-file", str(tok))
    assert r.returncode == 0, r.stderr
    for f in (".env", "brain-assist.env"):
        kv = _read(tmp_path / f)
        assert kv["ERI_ADDONS"] == "finance" and kv["ERI_ADDON_FINANCE_URL"] == "http://finance-agent:8000"
        assert kv["ERI_ADDON_FINANCE_TOKEN"] == "secret-token"
    reg = addons.registry(_read(tmp_path / ".env"))
    assert [(x.id, x.url, x.token) for x in reg] == [("finance", "http://finance-agent:8000", "secret-token")]
    assert "secret-token" not in r.stdout + r.stderr


def test_second_add_and_idempotence(tmp_path):
    _setup(tmp_path)
    for _ in range(2):
        assert _run(tmp_path, "--add", "finance", "--addon-url", "http://f:1").returncode == 0
    assert _run(tmp_path, "--add", "health", "--addon-url", "http://h:2").returncode == 0
    assert _read(tmp_path / ".env")["ERI_ADDONS"] == "finance,health"
    assert "ERI_ADDON_FINANCE_TOKEN" not in _read(tmp_path / ".env")


def test_bad_input_is_refused(tmp_path):
    _setup(tmp_path)
    assert _run(tmp_path, "--add", "Bad Name", "--addon-url", "http://f:1").returncode != 0
    assert _run(tmp_path, "--add", "finance", "--addon-url", "ftp://f").returncode != 0
    assert _run(tmp_path, "--add", "finance").returncode != 0
    assert _read(tmp_path / ".env") == {"A": "1"}
