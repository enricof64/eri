# SPDX-License-Identifier: MPL-2.0
"""Service health is built from the effective configuration: enabled -> probed, flag off -> `off`, nothing set -> hidden.
Invented hosts only (example.org / 192.0.2.x)."""
import asyncio
import re
from pathlib import Path

import httpx
import pytest

from conftest import srv  # noqa: F401
import brain_api.service_health as sh
import brain_api.service_health_decls as decls

ENV = ("HEALTH_URL_NOVA", "NOVA_URL", "NOVA_ENABLED", "HEALTH_FRESHNESS_FILE")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    saved = dict(sh._DECLS)
    sh._DECLS.clear()
    sh.declare(id="nova", label="Nova", group="integrations", kind="external", url_env=("NOVA_URL",),
               flag_env=("NOVA_ENABLED",), path="/health")
    monkeypatch.setattr(sh, "_connector_decls", lambda: [])
    monkeypatch.setattr(sh, "_saved_url", lambda s: (False, ""))
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    sh.reset_cache()
    yield
    sh._DECLS.clear()
    sh._DECLS.update(saved)
    sh.reset_cache()


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def one(doc, id_):
    return next((s for s in doc["services"] if s["id"] == id_), None)


def test_unconfigured_is_hidden_not_red():
    doc = run(sh.snapshot(force=True))
    assert one(doc, "nova") is None and doc["not_configured"] == 1 and doc["total"] == 0


def test_flag_false_is_off_not_down(monkeypatch):
    monkeypatch.setenv("NOVA_ENABLED", "0")
    doc = run(sh.snapshot(force=True))
    assert one(doc, "nova")["status"] == "off" and doc["total"] == 0 and doc["off_count"] == 1


def test_enabled_without_address_is_unknown(monkeypatch):
    monkeypatch.setenv("NOVA_ENABLED", "1")
    s = one(run(sh.snapshot(force=True)), "nova")
    assert s["status"] == "unknown" and s["code"] == "no_address"


_REAL = httpx.AsyncClient


def _patch_transport(monkeypatch, handler):
    real = _REAL
    monkeypatch.setattr(sh.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_up_degraded_down(monkeypatch):
    monkeypatch.setenv("NOVA_URL", "http://nova.example.org")
    _patch_transport(monkeypatch, lambda r: httpx.Response(200))
    assert one(run(sh.snapshot(force=True)), "nova")["status"] == "up"
    _patch_transport(monkeypatch, lambda r: httpx.Response(503))
    s = one(run(sh.snapshot(force=True)), "nova")
    assert s["status"] == "degraded" and s["code"] == "http_503"
    _patch_transport(monkeypatch, lambda r: httpx.Response(401))
    assert one(run(sh.snapshot(force=True)), "nova")["status"] == "up"

    def boom(r):
        raise httpx.ConnectTimeout("timed out reaching http://nova.example.org/health", request=r)
    _patch_transport(monkeypatch, boom)
    s = one(run(sh.snapshot(force=True)), "nova")
    assert s["status"] == "down" and s["code"] == "timeout"
    assert s["last_ok_at"]            # remembered from the earlier good answers


def test_settings_change_is_picked_up_after_the_cache(monkeypatch):
    run(sh.snapshot(force=True))
    monkeypatch.setenv("NOVA_URL", "http://nova.example.org")
    _patch_transport(monkeypatch, lambda r: httpx.Response(200))
    assert one(run(sh.snapshot()), "nova") is None            # cached: not yet
    sh._state["exp"] = 0.0                                    # the 15 s have passed
    assert one(run(sh.snapshot()), "nova")["status"] == "up"


def test_no_address_or_secret_in_payload(monkeypatch):
    monkeypatch.setenv("NOVA_URL", "http://192.0.2.7:9000/secret-path?token=abc123")
    _patch_transport(monkeypatch, lambda r: httpx.Response(200))
    import json
    blob = json.dumps(run(sh.snapshot(force=True)))
    assert "192.0.2.7" not in blob and "abc123" not in blob and "secret-path" not in blob


def test_error_text_never_leaks_address(monkeypatch):
    monkeypatch.setenv("NOVA_URL", "http://192.0.2.9")

    def boom(r):
        raise httpx.ConnectError("[Errno -2] Name or service not known 192.0.2.9", request=r)
    _patch_transport(monkeypatch, boom)
    s = one(run(sh.snapshot(force=True)), "nova")
    assert s["code"] == "dns" and "192.0.2.9" not in str(s)


def test_override_variable_enables(monkeypatch):
    monkeypatch.setenv("HEALTH_URL_NOVA", "http://nova.example.org")
    _patch_transport(monkeypatch, lambda r: httpx.Response(200))
    assert one(run(sh.snapshot(force=True)), "nova")["status"] == "up"


def test_freshness_hook(monkeypatch, tmp_path):
    f = tmp_path / "fresh.json"
    f.write_text('{"items":[{"id":"dump","label":"Dump","last_ok_at":"2020-01-01T00:00:00Z","max_age_s":60}]}')
    monkeypatch.setenv("HEALTH_FRESHNESS_FILE", str(f))
    s = one(run(sh.snapshot(force=True)), "fresh-dump")
    assert s["status"] == "down" and s["group"] == "infrastructure"


def test_monica_is_retired():
    assert "monica" in sh.RETIRED
    assert all(d.id != "monica" for d in sh.declarations())


def test_every_documented_enable_flag_has_a_declaration_or_a_reason():
    """Fails when docs/operate documents a `*_ENABLED` flag that no declaration covers and decls.NO_PROBE does not list."""
    saved = dict(sh._DECLS)
    sh._DECLS.clear()
    import importlib
    importlib.reload(decls)
    try:
        ds = list(sh._DECLS.values())
        root = Path(__file__).resolve().parents[2] / "docs" / "operate"
        flags = set()
        for p in root.rglob("*.md"):
            if p.name == "compose-and-tests.md":     # test-only variables, not features
                continue
            flags |= set(re.findall(r"`([A-Z][A-Z0-9_]*_ENABLED)`", p.read_text(encoding="utf-8")))
        missing = []
        for fl in sorted(flags):
            covered = any(fl in d.flag_env or any(fl.startswith(pfx) for pfx in d.flag_prefixes) for d in ds)
            excused = fl in decls.NO_PROBE or any(fl.startswith(n) for n in decls.NO_PROBE if n.endswith("_"))
            if not (covered or excused):
                missing.append(fl)
        assert not missing, f"flags with no health declaration (add declare(...) or list in NO_PROBE): {missing}"
    finally:
        sh._DECLS.clear()
        sh._DECLS.update(saved)
