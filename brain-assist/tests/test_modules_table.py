# SPDX-License-Identifier: MPL-2.0
"""The module table (assist/modules.py): finance mounts only behind its switch or ERI_MODULES; the report merges flags and add-ons."""
import json
import os
import subprocess
import sys
from pathlib import Path

from assist import modules

ROOT = Path(__file__).resolve().parents[1]
PKGS = ROOT.parent / "packages"


def test_mounted_follows_switch_then_list():
    assert modules.mounted("finance", {}) is False
    assert modules.mounted("finance", {"FINANCE_VIEW_ENABLED": "1"}) is True
    assert modules.mounted("finance", {"FINANCE_VIEW_ENABLED": "0", "ERI_MODULES": "finance"}) is True
    assert modules.mounted("finance", {"ERI_MODULES": "assist"}) is False
    # a module with no table row and no signal is on, as before
    assert modules.mounted("work", {}) is True


def test_report_lists_flags_and_addons(monkeypatch):
    monkeypatch.setenv("ERI_MODULES", "")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("MAIL_CLIENT_ENABLED", raising=False)
    monkeypatch.delenv("ERI_ADDONS", raising=False)
    r = modules.report()
    assert r["signals"]["finance"] is True and r["signals"]["mail"] is False
    assert r["modules"]["finance"] == {"on": True, "source": "config"}
    assert r["modules"]["mail"]["on"] is False and r["modules"]["work"]["source"] == "default"
    assert r["addons"] == []


def _routes(env):
    code = ("import json,os;from assist.main import app;from assist.tools import REGISTRY;"
            "print(json.dumps({'finance_routes': sorted(p for p in app.openapi()['paths'] if p.startswith('/v1/finance')),"
            "'finance_tools': sorted(n for n in REGISTRY if n.startswith('finance_'))}))")
    e = {k: v for k, v in os.environ.items() if not k.startswith(("FINANCE_", "ERI_MODULES"))}
    e.update(env, PYTHONPATH=os.pathsep.join([str(ROOT), str(PKGS)]), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=e, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_process_without_the_switch_has_no_finance_surface_and_one_with_it_has_it_all():
    off = _routes({})
    assert off == {"finance_routes": [], "finance_tools": []}
    on = _routes({"FINANCE_VIEW_ENABLED": "1"})
    assert on["finance_routes"] and on["finance_tools"]
    assert _routes({"ERI_MODULES": "finance"}) == on


def test_internal_capabilities_needs_the_service_token(monkeypatch):
    from fastapi.testclient import TestClient
    from assist.main import app
    monkeypatch.setenv("INTERNAL_TOKEN", "tok-test")
    c = TestClient(app)
    assert c.get("/v1/internal/capabilities").status_code == 401
    r = c.get("/v1/internal/capabilities", headers={"Authorization": "Bearer tok-test"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"signals", "addon_capabilities", "modules", "addons", "video"} and "finance" in body["modules"]
