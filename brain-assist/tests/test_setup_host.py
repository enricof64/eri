# SPDX-License-Identifier: MPL-2.0
"""Level 3 in the chat (SPEC §838.10): the model proposes, the administrator approves, the host applies. Flag, admin, discovery file,
networks and root only from the discovery file, change set only of approved proposals."""
import asyncio

import pytest

from assist import discovery, hostchanges, secret_card, setup_host
from conftest import bearer
from test_secret_card import _ctx, world  # noqa: F401  (fixtures)

DOC = {"schema": "discovery/1", "os_profile": "linux", "generated_at": "2026-12-03T10:00:00Z", "root": "/srv/data",
       "containers": [], "networks": [{"name": "eri-ai", "driver": "bridge"}], "folders": [], "omitted": 0, "candidates": []}


@pytest.fixture(autouse=True)
def _on(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_CARD", "1")
    monkeypatch.setenv("SETUP_HOST_CHANGES", "1")
    monkeypatch.setenv("SETUP_CHAT_MODEL_LOCAL", "1")
    monkeypatch.setenv("SECRET_CARD_STORE", str(tmp_path / "sc.sqlite"))
    discovery.reset()
    setup_host.reset()
    yield
    discovery.reset()
    setup_host.reset()


@pytest.fixture
def adm(world):  # noqa: F811
    from assist import brain
    asyncio.run(brain.registry())             # the cached registry is what `is_admin_user` reads
    return world


def _tool(ctx, **a):
    from assist.tools import secret_card_tool
    return asyncio.run(secret_card_tool._propose_host(ctx, a))


def test_not_offered_without_flag_admin_or_discovery(adm, monkeypatch):
    ctx = _ctx()
    assert "propose_host_change" not in secret_card.setup_tools(ctx.session)          # no discovery file yet
    discovery.load("erin", DOC)
    assert secret_card.setup_tools(ctx.session) == ["setup_status", "setup_discovery", "propose_host_change", "request_connector_setup"]
    monkeypatch.setenv("SETUP_HOST_CHANGES", "")
    assert "propose_host_change" not in secret_card.setup_tools(ctx.session)
    monkeypatch.setenv("SETUP_HOST_CHANGES", "1")
    discovery.load("frank", DOC)
    assert "propose_host_change" not in secret_card.setup_tools(_ctx("frank").session)    # a member is not an administrator
    assert "Not proposed (level3.off)" in _tool(_ctx("frank"), kind="attach_network", params={"service": "eri-brain-api", "network": "eri-ai"})


def test_proposal_approval_and_export_flow(adm, client):
    discovery.load("erin", DOC)
    out = _tool(_ctx(), kind="attach_network", params={"service": "eri-brain-api", "network": "eri-ai"})
    assert out.startswith("Proposal ") and "cannot apply" in out and "$" not in out
    h = bearer("sbmcp_erin")
    v = client.get("/v1/setup/host-changes", headers=h).json()
    [p] = v["proposals"]
    assert v["enabled"] and p["state"] == "proposed" and p["preview"]["file"] == "docker-compose.override.yml"
    assert client.get("/v1/setup/host-changes/changeset", headers=h).status_code == 409            # nothing approved yet
    assert client.post(f"/v1/setup/host-changes/{p['id']}/approve", headers=h).json()["proposals"][0]["state"] == "approved"
    assert client.post(f"/v1/setup/host-changes/{p['id']}/approve", headers=h).status_code == 409   # once
    cs = client.get("/v1/setup/host-changes/changeset", headers=h).json()
    assert cs["v"] == 1 and cs["proposals"] == [{"kind": "attach_network", "params": {"service": "eri-brain-api", "network": "eri-ai"}}]
    assert client.get("/v1/setup/host-changes/changeset", headers=h).status_code == 409            # exported once; ask again to re-propose
    # the same change set re-validates on the host
    assert hostchanges.apply_changeset(cs, "/nonexistent-dir-for-dry-run", ["eri-ai"], ["/srv/data"], dry=True)[0]["status"] in ("applied", "refused")


def test_networks_and_folders_come_only_from_the_discovery_file(adm):
    discovery.load("erin", DOC)
    assert "level3" not in _tool(_ctx(), kind="attach_network", params={"service": "eri-brain-api", "network": "other-net"})
    assert "network.unknown" in _tool(_ctx(), kind="attach_network", params={"service": "eri-brain-api", "network": "other-net"})
    assert "path.outside_root" in _tool(_ctx(), kind="add_bind_mount", params={"service": "eri-brain-ingest", "source": "/home/x", "name": "v"})
    assert "Proposal " in _tool(_ctx(), kind="add_bind_mount", params={"service": "eri-brain-ingest", "source": "/srv/data/notes", "name": "v"})
    assert "kind.unknown" in _tool(_ctx(), kind="shell", params={"cmd": "id"})


def test_routes_are_the_administrators_own_and_reject_works(adm, client, monkeypatch):
    discovery.load("erin", DOC)
    _tool(_ctx(), kind="enable_profile", params={"profile": "calendar"})
    pid = client.get("/v1/setup/host-changes", headers=bearer("sbmcp_erin")).json()["proposals"][0]["id"]
    for tok in ("sbmcp_agent", "sbmcp_cli"):
        assert client.post(f"/v1/setup/host-changes/{pid}/approve", headers=bearer(tok)).status_code == 403
    assert client.post(f"/v1/setup/host-changes/{pid}/approve", headers=bearer("sbmcp_frank")).status_code == 403
    assert client.post("/v1/setup/host-changes/not-a-proposal/approve", headers=bearer("sbmcp_erin")).status_code == 404
    assert client.post(f"/v1/setup/host-changes/{pid}/reject", headers=bearer("sbmcp_erin")).json()["proposals"][0]["state"] == "rejected"
    assert client.get("/v1/setup/host-changes/changeset", headers=bearer("sbmcp_erin")).status_code == 409
    monkeypatch.setenv("SETUP_HOST_CHANGES", "")
    assert client.get("/v1/setup/host-changes", headers=bearer("sbmcp_erin")).json()["enabled"] is False
    assert client.post(f"/v1/setup/host-changes/{pid}/approve", headers=bearer("sbmcp_erin")).status_code == 403
    monkeypatch.setenv("SECRET_CARD", "")
    assert client.get("/v1/setup/host-changes", headers=bearer("sbmcp_erin")).status_code == 404


def test_proposals_expire(adm, monkeypatch):
    discovery.load("erin", DOC)
    _tool(_ctx(), kind="enable_profile", params={"profile": "calendar"})
    assert len(setup_host.view("erin")["proposals"]) == 1
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + hostchanges.TTL_S + 5)
    assert setup_host.view("erin")["proposals"] == []
