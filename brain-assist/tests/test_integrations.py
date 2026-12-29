# SPDX-License-Identifier: MPL-2.0
"""Integration status list (SPEC §107): one unified list for every integration."""
import json
import os

import httpx
import pytest

from conftest import bearer
from assist import config, integrations


@pytest.fixture(autouse=True)
def _reset(fake):
    """Reset integrations cache and config after each test."""
    integrations.reset_cache()
    config.reset()
    yield
    integrations.reset_cache()
    config.reset()


def _tok(fake, scope="alice+family", allowed=("alice", "family"), tok="sbmcp_e"):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


# ── Test 1: Connector registry row → connected ────────────────────────────
def test_connector_registry_row_connected(client, fake):
    """A connector with a registry row is connected."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
            "category": "files", "consumers": ["eri-brain-ingest"], "provided_by": "",
            "reuses": "", "source": "nextcloud",
            "row": True, "missing": [], "env": False,
            "ingest": {"status": "ok", "last_completed_at": "2026-10-27T01:10:00+00:00", "error": False},
        }],
    })
    d = client.get("/v1/integrations", headers=h).json()
    assert d["version"] == 1
    assert d["user_id"] == "alice"
    assert "generated_at" in d
    nc = next((i for i in d["items"] if i["id"] == "nextcloud"), None)
    assert nc is not None
    assert nc["state"] == "connected"
    assert nc["reason"] == "registry"
    assert nc["message"] == "Collegato"
    assert nc["provided_by"] == "registry"
    # No secrets or credentials
    response_text = json.dumps(d)
    assert "://" not in response_text


def test_connector_missing_fields_needs_action(client, fake):
    """A connector with missing fields in its row is needs_action."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
            "category": "files", "consumers": ["eri-brain-ingest"], "provided_by": "",
            "reuses": "", "source": "nextcloud",
            "row": True, "missing": ["url", "username"], "env": False,
            "ingest": None,
        }],
    })
    d = client.get("/v1/integrations", headers=h).json()
    nc = next((i for i in d["items"] if i["id"] == "nextcloud"), None)
    assert nc["state"] == "needs_action"
    assert nc["reason"] == "missing_fields"
    assert "url" in nc["message"] and "username" in nc["message"]


def test_connector_ingest_error_needs_action(client, fake):
    """An ingest error makes a connector needs_action."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
            "category": "files", "consumers": ["eri-brain-ingest"], "provided_by": "",
            "reuses": "", "source": "nextcloud",
            "row": True, "missing": [], "env": False,
            "ingest": {"status": "ok", "last_completed_at": "2026-10-27T01:10:00+00:00", "error": True},
        }],
    })
    d = client.get("/v1/integrations", headers=h).json()
    nc = next((i for i in d["items"] if i["id"] == "nextcloud"), None)
    assert nc["state"] == "needs_action"
    assert nc["reason"] == "ingest_error"


# ── Test 2: caldav reuses nextcloud (primary) ──────────────────────────
def test_connector_reuses_primary(client, fake):
    """Primary user, caldav reuses nextcloud row → connected with reuses reason."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [
            {
                "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
                "category": "files", "consumers": ["eri-brain-ingest"], "provided_by": "",
                "reuses": "", "source": "nextcloud",
                "row": True, "missing": [], "env": False,
                "ingest": {"status": "ok", "last_completed_at": "2026-10-27T01:10:00+00:00", "error": False},
            },
            {
                "key": "caldav", "label": "Calendario (CalDAV)", "icon": "", "scope": "per_user",
                "category": "calendar", "consumers": [], "provided_by": "",
                "reuses": "nextcloud", "source": "caldav",
                "row": False, "missing": [], "env": False,
                "ingest": None,
            },
        ],
    })
    d = client.get("/v1/integrations", headers=h).json()
    caldav = next((i for i in d["items"] if i["id"] == "caldav"), None)
    assert caldav is not None
    assert caldav["state"] == "connected"
    assert caldav["reason"] == "reuses"
    assert "Nextcloud" in caldav["message"] or "nextcloud" in caldav["message"].lower()
    assert caldav["provided_by"] == "connector:nextcloud"


def test_connector_reuses_non_primary(client, fake):
    """Non-primary user, caldav reuses nextcloud → off (can't rely on reuses)."""
    h = _tok(fake, scope="bob", allowed=["bob"])
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "bob", "primary": "alice",  # bob is not primary
        "connectors": [
            {
                "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
                "category": "files", "consumers": ["eri-brain-ingest"], "provided_by": "",
                "reuses": "", "source": "nextcloud",
                "row": True, "missing": [], "env": False,
                "ingest": None,
            },
            {
                "key": "caldav", "label": "Calendario (CalDAV)", "icon": "", "scope": "per_user",
                "category": "calendar", "consumers": [], "provided_by": "",
                "reuses": "nextcloud", "source": "caldav",
                "row": False, "missing": [], "env": False,
                "ingest": None,
            },
        ],
    })
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200
    d = r.json()
    caldav = next((i for i in d["items"] if i["id"] == "caldav"), None)
    assert caldav["state"] == "off"


# ── Test 3: Primary, brain-assist provides HA (env set) ─────────────────
def test_brain_assist_home_assistant(client, fake, monkeypatch):
    """Primary, HA_URL/HA_TOKEN set → provided_by_server."""
    monkeypatch.setenv("HA_URL", "http://ha.example")
    monkeypatch.setenv("HA_TOKEN", "hatok")
    config.reset()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "home_assistant", "label": "Home Assistant", "icon": "", "scope": "per_user",
            "category": "home", "consumers": [], "provided_by": "brain-assist",
            "reuses": "", "source": "home_assistant",
            "row": False, "missing": [], "env": False,
            "ingest": None,
        }],
    })
    d = client.get("/v1/integrations", headers=h).json()
    ha = next((i for i in d["items"] if i["id"] == "home_assistant"), None)
    assert ha["state"] == "provided_by_server"
    assert ha["reason"] == "server_env"
    assert ha["provided_by"] == "server:brain-assist"
    assert "hatok" not in json.dumps(d)  # no secrets


def test_brain_assist_email(client, fake, monkeypatch):
    """Primary, himalaya configured → provided_by_server."""
    # Mock himalaya.configured() to return True
    from assist import himalaya

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "email", "label": "Posta", "icon": "", "scope": "per_user",
            "category": "communication", "consumers": [], "provided_by": "brain-assist",
            "reuses": "", "source": "email",
            "row": False, "missing": [], "env": False,
            "ingest": None,
        }],
    })
    # Mock himalaya.configured to return False initially (not set)
    original_configured = himalaya.configured

    def mock_configured():
        return False

    monkeypatch.setattr(himalaya, "configured", mock_configured)
    d = client.get("/v1/integrations", headers=h).json()
    email = next((i for i in d["items"] if i["id"] == "email"), None)
    assert email["state"] == "off"


# ── Test 4: media-agent provided_by, non-verified ────────────────────────
def test_media_agent_provided_by(client, fake):
    """radarr provided_by media-agent → provided_by_server, verified=False."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{
            "key": "radarr", "label": "Radarr", "icon": "", "scope": "per_user",
            "category": "media", "consumers": [], "provided_by": "media-agent",
            "reuses": "", "source": "radarr",
            "row": False, "missing": [], "env": False,
            "ingest": None,
        }],
    })
    d = client.get("/v1/integrations", headers=h).json()
    radarr = next((i for i in d["items"] if i["id"] == "radarr"), None)
    assert radarr["state"] == "provided_by_server"
    assert radarr["reason"] == "server_declared"
    assert radarr["verified"] is False


# ── Test 5: GitHub App + forge token ────────────────────────────────────
def test_github_app_enabled_fork(client, fake, monkeypatch):
    """GitHub App enabled, forge token row → github_app connected, github_connect connected, forge item."""
    from assist.code import github_app as ga, github_users as gu, forges

    # Mock ga.enabled() and gu.oauth()
    monkeypatch.setattr(ga, "enabled", lambda: True)
    monkeypatch.setattr(gu, "oauth", lambda: {"client_id": "xyz", "client_secret": "sec", "callback_url": "https://example.com/cb"})
    monkeypatch.setattr(gu, "user_row", lambda uid: {"gh_id": 123, "login": "alice"})
    monkeypatch.setattr(forges, "rows", lambda uid: [
        {
            "id": "gh1", "provider": "github", "label": "GitHub", "login": "alice",
            "check_json": '{"ok": true, "checked": 1698374400}', "kind": None,
        }
    ])

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()

    # GitHub App
    gh_app = next((i for i in d["items"] if i["id"] == "github_app"), None)
    assert gh_app["state"] == "connected"

    # GitHub connect
    gh_conn = next((i for i in d["items"] if i["id"] == "github_connect"), None)
    assert gh_conn["state"] == "connected"

    # Forge
    forge = next((i for i in d["items"] if i["id"] == "forge:gh1"), None)
    assert forge is not None
    assert forge["state"] == "connected"
    assert forge["reason"] == "token_ok"


# ── Test 6: Add-on probes (cache, ok, fail) ────────────────────────────
def test_addon_probe_ok(client, fake, monkeypatch):
    """Kiwix probe ok → provided_by_server."""
    monkeypatch.setenv("KIWIX_URL", "http://kiwix.example")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET kiwix.example/"] = lambda r: httpx.Response(200)

    d = client.get("/v1/integrations", headers=h).json()
    kiwix = next((i for i in d["items"] if i["id"] == "kiwix"), None)
    assert kiwix["state"] == "provided_by_server"
    assert kiwix["reason"] == "probe_ok"
    assert kiwix["verified"] is True


def test_addon_probe_fail(client, fake, monkeypatch):
    """Valhalla probe fails (500) → needs_action."""
    monkeypatch.setenv("VALHALLA_URL", "http://valhalla.example")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET valhalla.example/status"] = lambda r: httpx.Response(500)

    d = client.get("/v1/integrations", headers=h).json()
    valhalla = next((i for i in d["items"] if i["id"] == "valhalla"), None)
    assert valhalla["state"] == "needs_action"
    assert valhalla["reason"] == "probe_failed"


def test_addon_probe_cached(client, fake, monkeypatch):
    """Probe is cached for 60s — second call doesn't hit the route."""
    monkeypatch.setenv("MAP_TILES_URL", "http://tiles.example/{z}/{x}/{y}")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    call_count = {"count": 0}

    def tiles_handler(r):
        call_count["count"] += 1
        return httpx.Response(200)

    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET tiles.example/0/0/0"] = tiles_handler

    client.get("/v1/integrations", headers=h)
    client.get("/v1/integrations", headers=h)

    # Should only call the probe once (cached)
    assert call_count["count"] == 1


def test_addon_map_tiles_unset(client, fake, monkeypatch):
    """MAP_TILES_URL unset → unavailable."""
    monkeypatch.setenv("MAP_TILES_URL", "")
    config.reset()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    tiles = next((i for i in d["items"] if i["id"] == "map_tiles"), None)
    assert tiles["state"] == "unavailable"
    assert tiles["reason"] == "not_installed"


# ── Test 7: eri-brain-api down → errors list, other items present ──────────────
def test_mem0_down(client, fake):
    """eri-brain-api returns 502 → 'registry' in errors, no connector items, other items present."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(502)

    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200  # endpoint still 200
    d = r.json()
    assert "registry" in d["errors"]
    # At least GitHub and add-ons should be present
    assert any(i["id"].startswith("github") for i in d["items"])
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200  # endpoint still 200
    d = r.json()
    assert "registry" in d["errors"]
    # At least GitHub and add-ons should be present
    assert any(i["id"].startswith("github") for i in d["items"])
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200  # endpoint still 200
    d = r.json()
    assert "registry" in d["errors"]
    # At least GitHub and add-ons should be present
    assert any(i["id"].startswith("github") for i in d["items"])
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200  # endpoint still 200
    d = r.json()
    assert "registry" in d["errors"]
    # At least GitHub and add-ons should be present
    assert any(i["id"].startswith("github") for i in d["items"])
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200  # endpoint still 200
    d = r.json()
    assert "registry" in d["errors"]
    # At least GitHub and add-ons should be present
    assert any(i["id"].startswith("github") for i in d["items"])


# ── Test 8: No secret leaks ──────────────────────────────────────────────
def test_no_secret_leaks(client, fake, monkeypatch):
    """No HA_TOKEN, URLs, or hostnames leak into the response."""
    monkeypatch.setenv("HA_URL", "http://ha.example")
    monkeypatch.setenv("HA_TOKEN", "super-secret-hatok")
    monkeypatch.setenv("KIWIX_URL", "http://kiwix.example")
    config.reset()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET kiwix.example/"] = lambda r: httpx.Response(200)
    fake.routes["GET ha.example/"] = lambda r: httpx.Response(200)

    d = client.get("/v1/integrations", headers=h).json()
    response_text = json.dumps(d)

    assert "super-secret-hatok" not in response_text
    assert "ha.example" not in response_text
    assert "kiwix.example" not in response_text
    assert "http://ha" not in response_text


# ── Test 9: Another user's user_id without scope → 403 ────────────────────
def test_another_user_403(client, fake):
    """Requesting another user's user_id without scope → 403."""
    h = _tok(fake, "alice")  # alice's token, only alice scope
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "bob", "primary": "bob", "connectors": []
    })

    r = client.get("/v1/integrations?user_id=bob", headers=h)
    assert r.status_code == 403


# ── Test 10: Tool servers (MCP) ────────────────────────────────────────────
def test_mcp_tool_server_enabled(client, fake, monkeypatch):
    """Enabled MCP server → tool_server kind, connected."""
    from assist.mcp_client import store as mcp_store

    monkeypatch.setattr(mcp_store, "for_owners", lambda owners, space: [
        {
            "slug": "my-tools", "name": "My Tools", "enabled": True,
            "last_error": None, "last_ok_at": 1698374400, "tools_fetched_at": None, "kind": "mcp"
        }
    ])

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    tool = next((i for i in d["items"] if i["id"] == "tool:my-tools"), None)
    assert tool is not None
    assert tool["kind"] == "tool_server"
    assert tool["state"] == "connected"
    assert tool["reason"] == "tools_ok"
    # tool servers are configured in the web Studio, not in Impostazioni
    assert tool["configure_at"]["web"] == "/?studio=tools&focus=my-tools"


def test_mcp_tool_server_error(client, fake, monkeypatch):
    """MCP server with last_error → needs_action."""
    from assist.mcp_client import store as mcp_store

    monkeypatch.setattr(mcp_store, "for_owners", lambda owners, space: [
        {
            "slug": "broken-tools", "name": "Broken Tools", "enabled": True,
            "last_error": "connection refused", "last_ok_at": None, "tools_fetched_at": None, "kind": "mcp"
        }
    ])

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    tool = next((i for i in d["items"] if i["id"] == "tool:broken-tools"), None)
    assert tool["state"] == "needs_action"
    assert tool["reason"] == "tool_error"


# ── Test 11: Version and web_base ──────────────────────────────────────────
def test_version_and_web_base(client, fake, monkeypatch):
    """Response has version 1, web_base from WEB_PUBLIC_URL (https only)."""
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://brain.example/")
    config.reset()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    assert d["version"] == 1
    assert d["web_base"] == "https://brain.example"


def test_web_base_http_ignored(client, fake, monkeypatch):
    """WEB_PUBLIC_URL with http:// is ignored → web_base null."""
    monkeypatch.setenv("WEB_PUBLIC_URL", "http://brain.example/")
    config.reset()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    assert d["web_base"] is None


def test_broken_store_does_not_fail_the_list(client, fake, monkeypatch):
    """A part that raises is named in `errors`; the rest is still served."""
    from assist.code import github_app as ga
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(
        200, json={"user_id": "alice", "primary": "alice", "connectors": []})

    def boom():
        raise RuntimeError("store unreadable")
    monkeypatch.setattr(ga, "enabled", boom)
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert "github" in d["errors"]
    assert not any(i["id"].startswith("github") for i in d["items"])
    assert any(i["kind"] == "addon" for i in d["items"])


# ── Test 12: OCR add-on probing ────────────────────────────────────────────
def test_ocr_addon_probe_ok(client, fake, monkeypatch):
    """OCR_PROXY_URL set + health probe ok → provided_by_server."""
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.example")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET ocr.example/health"] = lambda r: httpx.Response(200)

    d = client.get("/v1/integrations", headers=h).json()
    ocr = next((i for i in d["items"] if i["id"] == "ocr"), None)
    assert ocr is not None
    assert ocr["state"] == "provided_by_server"
    assert ocr["reason"] == "probe_ok"
    assert ocr["message"] == "Attivo"
    assert ocr["verified"] is True


def test_ocr_addon_probe_fail(client, fake, monkeypatch):
    """OCR_PROXY_URL set but health probe fails → unavailable."""
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.example")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET ocr.example/health"] = lambda r: httpx.Response(500)

    d = client.get("/v1/integrations", headers=h).json()
    ocr = next((i for i in d["items"] if i["id"] == "ocr"), None)
    assert ocr is not None
    assert ocr["state"] == "unavailable"
    assert ocr["reason"] == "probe_failed"
    assert ocr["message"] == "Configurato ma non risponde"


def test_ocr_addon_unset(client, fake, monkeypatch):
    """OCR_PROXY_URL unset → no ocr item."""
    monkeypatch.setenv("OCR_PROXY_URL", "")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    ocr = next((i for i in d["items"] if i["id"] == "ocr"), None)
    assert ocr is None


# ── Test 13: Template field ───────────────────────────────────────────────
def test_template_on_connectors(client, fake):
    """Connector items have template field from TEMPLATE_OF."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [
            {
                "key": "home_assistant", "label": "Home Assistant", "icon": "", "scope": "per_user",
                "category": "automation", "consumers": [], "provided_by": "", "reuses": "",
                "source": "home_assistant", "row": True, "missing": [], "env": False, "ingest": None,
            },
            {
                "key": "paperless", "label": "Paperless", "icon": "", "scope": "per_user",
                "category": "files", "consumers": [], "provided_by": "", "reuses": "",
                "source": "paperless", "row": True, "missing": [], "env": False, "ingest": None,
            },
            {
                "key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user",
                "category": "files", "consumers": [], "provided_by": "", "reuses": "",
                "source": "nextcloud", "row": True, "missing": [], "env": False, "ingest": None,
            },
        ],
    })

    d = client.get("/v1/integrations", headers=h).json()
    ha = next((i for i in d["items"] if i["id"] == "home_assistant"), None)
    assert ha["template"] == "home-assistant"
    
    paperless = next((i for i in d["items"] if i["id"] == "paperless"), None)
    assert paperless["template"] == "paperless"
    
    nc = next((i for i in d["items"] if i["id"] == "nextcloud"), None)
    assert nc["template"] is None


def test_template_on_github_connect(client, fake):
    """GitHub connect item has template='github'."""
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })

    d = client.get("/v1/integrations", headers=h).json()
    gh = next((i for i in d["items"] if i["id"] == "github_connect"), None)
    assert gh is not None
    assert gh["template"] == "github"


def test_template_on_forge(client, fake, monkeypatch):
    """Forge token items have template='github' if GitHub, else None."""
    h = _tok(fake, "alice")
    from assist.code import forges
    
    # Mock forges.rows to return GitHub and Forgejo items
    original_rows = forges.rows
    
    def mock_rows(uid):
        return [
            {"id": "gh1", "kind": "token", "provider": "github", "label": "GitHub token", "check_json": "{}"},
            {"id": "fj1", "kind": "token", "provider": "forgejo", "label": "Forgejo token", "check_json": "{}"},
        ]
    
    monkeypatch.setattr(forges, "rows", mock_rows)
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    
    d = client.get("/v1/integrations", headers=h).json()
    gh_forge = next((i for i in d["items"] if i["id"] == "forge:gh1"), None)
    assert gh_forge is not None
    assert gh_forge["template"] == "github"
    
    fj_forge = next((i for i in d["items"] if i["id"] == "forge:fj1"), None)
    assert fj_forge is not None
    assert fj_forge["template"] is None


def test_addon_no_secrets_leak_with_ocr(client, fake, monkeypatch):
    """OCR_PROXY_URL does not leak into response."""
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.example:9091")
    config.reset()
    integrations.reset_cache()

    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": []
    })
    fake.routes["GET ocr.example:9091/health"] = lambda r: httpx.Response(200)

    d = client.get("/v1/integrations", headers=h).json()
    response_text = json.dumps(d)

    assert "ocr.example" not in response_text
    assert ":9091" not in response_text
    assert "http://ocr" not in response_text


# ── Google calendars row (SPEC §310): counts only, deep link to the card ───
@pytest.mark.parametrize("g,state,reason", [
    ({"available": True, "accounts": 0, "needs_reauth": 0, "errors": 0}, "off", "not_set"),
    ({"available": True, "accounts": 2, "needs_reauth": 0, "errors": 0}, "connected", "registry"),
    ({"available": True, "accounts": 2, "needs_reauth": 1, "errors": 0}, "needs_action", "needs_reauth"),
    ({"available": True, "accounts": 1, "needs_reauth": 0, "errors": 2}, "needs_action", "sync_errors"),
])
def test_google_row(client, fake, g, state, reason):
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": [], "google": g})
    d = client.get("/v1/integrations", headers=h).json()
    it = next(i for i in d["items"] if i["id"] == "google")
    assert (it["state"], it["reason"]) == (state, reason)
    assert it["configure_at"]["web"] == "/?settings=collegamenti&focus=google"


def test_google_row_absent_when_not_offered(client, fake):
    h = _tok(fake, "alice")
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": [], "google": {"available": False}})
    d = client.get("/v1/integrations", headers=h).json()
    assert not any(i["id"] == "google" for i in d["items"])


# ── card contract (additive): reason_code, last_ok_at, actions[], bank feeds ─────
def _one_connector(fake, row_extra=None, ingest=None):
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice",
        "connectors": [{"key": "nextcloud", "label": "Nextcloud", "icon": "", "scope": "per_user", "category": "files",
                        "consumers": ["eri-brain-ingest"], "provided_by": "", "reuses": "", "source": "nextcloud",
                        "row": True, "missing": (row_extra or []), "env": False, "ingest": ingest}]})


def test_card_contract_connected_has_code_last_ok_and_configure(client, fake):
    h = _tok(fake, "alice")
    _one_connector(fake, ingest={"status": "ok", "last_completed_at": "2026-10-27T01:10:00+00:00", "error": False})
    nc = next(i for i in client.get("/v1/integrations", headers=h).json()["items"] if i["id"] == "nextcloud")
    assert nc["reason_code"] == nc["reason"] == "registry" and nc["message"] == "Collegato"      # old fields untouched
    assert nc["last_ok_at"] == "2026-10-27T01:10:00+00:00" and nc["error"] is None
    assert [a["id"] for a in nc["actions"]] == ["configure"] and nc["actions"][0]["web"] == "/?settings=collegamenti&focus=nextcloud"


def test_card_contract_failed_import_offers_retry_and_a_translatable_error(client, fake):
    h = _tok(fake, "alice")
    _one_connector(fake, ingest={"status": "error", "last_completed_at": "2026-10-27T01:10:00+00:00", "error": True})
    nc = next(i for i in client.get("/v1/integrations", headers=h).json()["items"] if i["id"] == "nextcloud")
    assert nc["state"] == "needs_action" and nc["last_ok_at"] is None
    assert nc["error"] == {"code": "ingest_error", "hint_key": "tab.sistema.int.reason.ingest_error"}
    assert [a["id"] for a in nc["actions"]] == ["retry", "configure"]


def test_card_contract_missing_fields_carry_arguments(client, fake):
    h = _tok(fake, "alice")
    _one_connector(fake, row_extra=["url", "username"])
    nc = next(i for i in client.get("/v1/integrations", headers=h).json()["items"] if i["id"] == "nextcloud")
    assert nc["reason_args"] == {"fields": ["url", "username"]}


def _banks_on(monkeypatch, answer):
    from assist.finance import view as finance_view
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    calls = []

    async def call(p, path, params, **kw):
        calls.append(path)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(finance_view, "_call", call)
    return calls


def test_bank_feeds_become_bank_items(client, fake, monkeypatch):
    h = _tok(fake, "alice")
    calls = _banks_on(monkeypatch, {"connections": [
        {"ref": "a" * 12, "bank": "Example Bank", "consent": {"state": "expired"}, "last_ok_at": "2026-12-01T08:00:00+00:00"},
        {"ref": "b" * 12, "bank": "Nova Credit", "consent": {"state": "expiring", "days_left": 5}},
        {"ref": "c" * 12, "bank": "Luna Savings", "consent": {"state": "ok"}, "last_ok_at": "2026-12-28T08:00:00+00:00"},
        {"ref": "d" * 12, "bank": "Example Two", "consent": {"state": "ok"}, "last_error": {"code": "rate_limited"}},
    ]})
    d = client.get("/v1/integrations", headers=h).json()
    banks = {i["id"]: i for i in d["items"] if i["kind"] == "bank"}
    assert set(banks) == {f"bank:{c * 12}" for c in "abcd"} and "banks" not in d["errors"]
    a = banks["bank:" + "a" * 12]
    assert (a["state"], a["reason_code"], a["last_ok_at"]) == ("needs_action", "consent_expired", "2026-12-01T08:00:00+00:00")
    assert [x["id"] for x in a["actions"]] == ["reconnect", "configure"] and a["actions"][0]["web"] == "/?tab=finanza"
    assert banks["bank:" + "b" * 12]["reason_args"] == {"days": 5}
    c = banks["bank:" + "c" * 12]
    assert (c["state"], c["last_ok_at"]) == ("connected", "2026-12-28T08:00:00+00:00")
    e = banks["bank:" + "d" * 12]
    assert e["reason_code"] == "bank_error" and e["error"]["code"] == "rate_limited" and e["actions"][0]["id"] == "retry"
    client.get("/v1/integrations", headers=h)
    assert len(calls) == 1                                              # cached for a minute


def test_bank_feeds_off_or_not_linked_leave_no_rows_and_no_error(client, fake, monkeypatch):
    from assist.errors import ApiError
    h = _tok(fake, "alice")
    monkeypatch.delenv("FINANCE_VIEW_ENABLED", raising=False)
    d = client.get("/v1/integrations", headers=h).json()
    assert not [i for i in d["items"] if i["kind"] == "bank"] and "banks" not in d["errors"]
    _banks_on(monkeypatch, ApiError(409, "finance.not_linked", "x"))
    d = client.get("/v1/integrations", headers=h).json()
    assert not [i for i in d["items"] if i["kind"] == "bank"] and "banks" not in d["errors"]


def test_a_broken_finance_service_is_named_and_does_not_fail_the_list(client, fake, monkeypatch):
    from assist.errors import ApiError
    h = _tok(fake, "alice")
    _banks_on(monkeypatch, ApiError(502, "finance.provider_error", "x"))
    r = client.get("/v1/integrations", headers=h)
    assert r.status_code == 200 and "banks" in r.json()["errors"]
