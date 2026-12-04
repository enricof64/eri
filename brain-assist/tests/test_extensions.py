# SPDX-License-Identifier: AGPL-3.0-only
"""The add-on registration hook: nothing by default, a registered router is served, a broken add-on is skipped."""
import sys
import types

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from assist.extensions import load_extensions


def _module(monkeypatch, name, register=None):
    mod = types.ModuleType(name)
    if register:
        mod.register = register
    monkeypatch.setitem(sys.modules, name, mod)


def test_default_loads_nothing():
    app = FastAPI()
    assert load_extensions(app, {}) == []
    assert load_extensions(app, {"ERI_EXTENSIONS": " , "}) == []
    assert not app.routes or all(r.path.startswith(("/openapi", "/docs", "/redoc")) for r in app.routes)


def test_registered_router_is_served(monkeypatch):
    def register(app):
        r = APIRouter()
        r.add_api_route("/ext/ping", lambda: {"pong": True}, methods=["GET"])
        app.include_router(r)
    _module(monkeypatch, "eri_test_ext_ok", register)
    app = FastAPI()
    assert load_extensions(app, {"ERI_EXTENSIONS": "eri_test_ext_ok"}) == ["eri_test_ext_ok"]
    assert TestClient(app).get("/ext/ping").json() == {"pong": True}


def test_broken_addons_are_skipped(monkeypatch):
    def boom(app):
        raise RuntimeError("no")
    _module(monkeypatch, "eri_test_ext_boom", boom)
    _module(monkeypatch, "eri_test_ext_noreg")
    app = FastAPI()
    out = load_extensions(app, {"ERI_EXTENSIONS": "eri_test_ext_missing,eri_test_ext_boom,eri_test_ext_noreg"})
    assert out == []
