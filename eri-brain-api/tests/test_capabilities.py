# SPDX-License-Identifier: MPL-2.0
"""GET /v1/capabilities: additive, cached, and an install that sets nothing is shown everything it was shown before."""
import pytest

from conftest import CALLERS, srv
from brain_api import capabilities as C
from brain_core import addons

ADMIN = CALLERS["oidc-alice"]

ASSIST_OFF = {"signals": {"finance": False, "mail": False, "crews": False, "needs_you": False}, "addon_capabilities": []}
ASSIST_ON = {"signals": {"finance": True, "mail": True, "crews": True, "needs_you": True}, "addon_capabilities": []}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    for k in ("ERI_MODULES", "ERI_ADDONS", "ERI_CATEGORIES", "WEALTHFOLIO_URL", "WEARABLES_URL", "MONICA_URL",
              "MONICA_TOKEN", "DAWARICH_URL", "WIKI_ENABLED", "SIYUAN_URL"):
        monkeypatch.delenv(k, raising=False)
    C._CACHE.update(exp=0.0, doc=None)
    addons.reset_cache()
    monkeypatch.setattr(C, "_saved_service", lambda name: False)
    yield
    C._CACHE.update(exp=0.0, doc=None)


def _answer(monkeypatch, assist):
    async def fake():
        return assist
    monkeypatch.setattr(C, "_assist_report", fake)


def test_requires_a_caller(client):
    assert client.get("/v1/capabilities").status_code in (401, 403)


def test_shape_and_defaults(client, monkeypatch):
    _answer(monkeypatch, ASSIST_ON)
    r = client.get("/v1/capabilities", headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["version"] == 1 and d["assist"] == {"reachable": True} and d["addons"] == []
    assert d["categories"] == ["personal", "work", "health", "finance", "travel"] and d["categories_configured"] is False
    assert set(d["modules"]) >= {"assist", "finance", "health", "crm", "map", "news", "wiki", "mail", "crews", "work"}
    assert set(d["sources"]) == set(d["modules"])


def test_an_install_with_everything_configured_shows_everything(client, monkeypatch):
    for k, v in (("WEALTHFOLIO_URL", "http://wf.test"), ("WEARABLES_URL", "http://ow.test"), ("MONICA_URL", "http://m.test"),
                 ("DAWARICH_URL", "http://d.test"), ("WIKI_ENABLED", "1")):
        monkeypatch.setenv(k, v)
    _answer(monkeypatch, ASSIST_ON)
    mods = client.get("/v1/capabilities", headers=ADMIN).json()["modules"]
    mods.pop("video_calls")                  # off by design until brain-assist reports it usable (its own test below)
    assert all(mods.values()), {k: v for k, v in mods.items() if not v}


def test_a_bare_install_hides_what_it_cannot_serve(client, monkeypatch):
    _answer(monkeypatch, ASSIST_OFF)
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    m = d["modules"]
    assert not any(m[k] for k in ("finance", "health", "crm", "wiki", "mail", "crews", "needs_you"))
    # nothing says news, work or the map are absent: never hidden by a guess
    assert m["news"] and m["work"] and m["map"] and m["assist"]
    assert d["sources"]["finance"] == "config"


def test_unreachable_assist_does_not_make_finance_vanish(client, monkeypatch):
    _answer(monkeypatch, None)
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["assist"] == {"reachable": False}
    assert d["modules"]["finance"] and d["modules"]["health"] and d["sources"]["finance"] == "default"
    # the three that used to be probed stay hidden, as a failed probe hid them
    assert not d["modules"]["mail"] and not d["modules"]["crews"] and not d["modules"]["needs_you"]


def test_eri_modules_list_and_addon(client, monkeypatch):
    monkeypatch.setenv("ERI_MODULES", "memory,assist")
    monkeypatch.setenv("ERI_ADDONS", "demo")
    monkeypatch.setenv("ERI_ADDON_DEMO_URL", "http://demo.test:8000")
    manifest = {"schema": 1, "id": "demo", "name": "Demo", "version": "1.0.0", "capabilities": ["health"],
                "pages": [{"id": "salute", "module": "health"}]}
    monkeypatch.setattr(addons, "fetch_all", lambda env=None, opener=None: [
        {"id": "demo", "url": "http://demo.test:8000", "ok": True, "manifest": addons.validate(manifest), "error": ""}])
    _answer(monkeypatch, ASSIST_OFF)
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["modules"]["health"] and d["sources"]["health"] == "addon"
    assert d["modules"]["assist"] and d["sources"]["assist"] == "env"
    assert not d["modules"]["finance"] and not d["modules"]["news"]
    assert d["addons"][0]["id"] == "demo" and d["addons"][0]["ok"] and d["addons"][0]["pages"] == [{"id": "salute", "module": "health"}]


def test_configured_categories_are_reported(client, monkeypatch):
    monkeypatch.setenv("ERI_CATEGORIES", "personal,homelab")
    _answer(monkeypatch, ASSIST_ON)
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["categories"] == ["personal", "homelab"] and d["categories_configured"] is True


def test_the_answer_is_cached(client, monkeypatch):
    n = []

    async def fake():
        n.append(1)
        return ASSIST_ON
    monkeypatch.setattr(C, "_assist_report", fake)
    client.get("/v1/capabilities", headers=ADMIN)
    client.get("/v1/capabilities", headers=ADMIN)
    assert len(n) == 1


def test_contacts_are_on_for_a_native_only_install(client, monkeypatch):
    """CRM_BACKEND=pim and no external CRM at all: the Contacts module must still show (it was hidden: the signal looked only
    for the external CRM's own variables or a saved connector). With the flag off, it still follows the external CRM."""
    for k in ("MONICA_URL", "MONICA_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    _answer(monkeypatch, ASSIST_ON)
    monkeypatch.delenv("CRM_BACKEND", raising=False)
    assert client.get("/v1/capabilities", headers=ADMIN).json()["modules"]["crm"] is False      # nothing configured, as before
    C._CACHE.update({"exp": 0.0, "doc": None})
    monkeypatch.setenv("CRM_BACKEND", "pim")
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["modules"]["crm"] is True and d["sources"]["crm"] == "config"


def test_video_calls_flags_come_from_assist_and_default_off(client, monkeypatch):
    _answer(monkeypatch, ASSIST_ON)                                   # an assist that says nothing about video
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["video_calls"] is False and d["video_calls_e2ee_off"] is False and d["modules"]["video_calls"] is False
    C._CACHE.update(exp=0.0, doc=None)
    _answer(monkeypatch, {**ASSIST_ON, "video": {"video_calls": True, "video_calls_e2ee_off": False}})
    d = client.get("/v1/capabilities", headers=ADMIN).json()
    assert d["video_calls"] is True and d["modules"]["video_calls"] is True and d["video_calls_e2ee_off"] is False
    C._CACHE.update(exp=0.0, doc=None)
    _answer(monkeypatch, None)                                        # assist unreachable: off, never a guess
    assert client.get("/v1/capabilities", headers=ADMIN).json()["video_calls"] is False
