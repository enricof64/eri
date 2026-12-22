# SPDX-License-Identifier: MPL-2.0
"""The three agents serve a valid add-on manifest (brain_core.addons contract) without a key, and name what they provide."""
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from brain_core import addons  # noqa: E402

AGENTS = [("integrations/portfolio-tracker/server", "finance_agent", "finance", ["finance"], [{"id": "finanza", "module": "finance"}]),
          ("integrations/open-wearables/server", "health_agent", "health", ["health"], [{"id": "salute", "module": "health"}]),
          ("integrations/mealie/server", "chef_agent", "chef", ["chef"], [])]


@pytest.mark.parametrize("base,pkg,mid,caps,pages", AGENTS)
def test_manifest_is_valid_and_complete(base, pkg, mid, caps, pages):
    path = str(ROOT / base)
    sys.path.insert(0, path)
    try:
        mod = importlib.import_module(f"{pkg}.addon")
        class _App:
            version = "1.0.0"
            def openapi(self):
                return {"paths": {"/x": {"get": {"operationId": "do_x", "summary": "does x"}}}}
        m = addons.validate(mod.manifest(_App()))
    finally:
        sys.path.remove(path)
        for k in [k for k in sys.modules if k == pkg or k.startswith(pkg + ".")]:
            del sys.modules[k]
    assert m.id == mid and m.capabilities == caps and m.needs == ["assist"]
    assert [dict(p) for p in m.pages] == pages and m.tools[0]["name"] == "do_x"
    assert m.transport == {"type": "openapi", "path": "/openapi.json"} and m.hooks == {"health": "/health"}


def test_every_agent_app_includes_the_route():
    for base, pkg, *_ in AGENTS:
        src = (ROOT / base / pkg / "app.py").read_text(encoding="utf-8")
        assert "app.include_router(_addon.router)" in src, pkg
