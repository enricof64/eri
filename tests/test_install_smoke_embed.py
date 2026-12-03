# SPDX-License-Identifier: AGPL-3.0-only
"""install/smoke.py `embed`: a model of the wrong width gets the exact fix (SPEC §830.1)."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages"))


def _smoke():
    spec = importlib.util.spec_from_file_location("eri_smoke", ROOT / "install" / "smoke.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _run(monkeypatch, model, width, **env):
    for k in ("EMBED_DIMENSIONS", "EMBED_DIMENSIONS_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EMBED_BASE_URL", "http://e/v1")
    monkeypatch.setenv("EMBED_MODEL", model)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    m = _smoke()
    sent = []
    m.call = lambda method, url, body=None, headers=None, timeout=60: (
        sent.append(body), (200, {"data": [{"embedding": [0.1] * width}]}, 5))[1]
    return m.embed(), (sent[0] if sent else None)


def test_bge_m3_ok_and_no_dimensions_sent(monkeypatch):
    line, body = _run(monkeypatch, "bge-m3", 1024)
    assert line.startswith("ok") and "dimensions" not in body


def test_openai_small_ok_with_dimensions(monkeypatch):
    line, body = _run(monkeypatch, "text-embedding-3-small", 1024)
    assert line.startswith("ok") and body["dimensions"] == 1024


def test_wrong_width_names_the_fix(monkeypatch):
    line, _ = _run(monkeypatch, "other-model", 1536)
    assert line.startswith("FAIL") and "EMBED_DIMENSIONS_MODE=api" in line and "--with-models" in line


def test_bad_mode_is_a_readable_failure(monkeypatch):
    line, _ = _run(monkeypatch, "bge-m3", 1024, EMBED_DIMENSIONS_MODE="zzz")
    assert line.startswith("FAIL") and "EMBED_DIMENSIONS_MODE must be one of" in line
