# SPDX-License-Identifier: AGPL-3.0-only
"""Push registration superseding (assist/push.py, 2026-10-25).

When a new registration uses the same token name as an existing one on another device,
the old registrations of the same app must be marked superseded so that push
notifications go only to the new device.
"""
import asyncio
import json

import pytest

from assist import push
from conftest import bearer


EP1 = "https://ntfy.example.com/upABC123?up=1"
EP2 = "https://ntfy.example.com/upDEF456?up=1"
EP3 = "https://ntfy.example.com/upGHI789?up=1"


@pytest.fixture(autouse=True)
def _push_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.delenv("NTFY_INTERNAL_BASE", raising=False)
    monkeypatch.delenv("PUSH_ALLOWED_PREFIXES", raising=False)
    push.reset()
    yield
    push.reset()


def _tok(fake, tok="sbmcp_a", scope="alice+family", allowed=("alice", "family")):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


def _ntfy(fake):
    seen = []
    def h(req):
        import httpx
        seen.append(req)
        return httpx.Response(200, json={"id": "x"})
    fake.routes["POST ntfy.example.com/upABC123"] = h
    fake.routes["POST ntfy.example.com/upDEF456"] = h
    fake.routes["POST ntfy.example.com/upGHI789"] = h
    return seen


def test_register_device_a_then_b_same_token_supersedes_a(client, fake, tmp_path):
    """Device B with same token_name as device A -> A becomes superseded."""
    h = _tok(fake)
    seen = _ntfy(fake)

    # Device A registers with token sbmcp_a
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": EP1, "device_id": "phone_a", "app": "chat"})
    assert r.status_code == 200, r.text
    assert r.json()["superseded"] == 0

    # Device B registers with SAME token, same app
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": EP2, "device_id": "phone_b", "app": "chat"})
    assert r.status_code == 200, r.text
    assert r.json()["superseded"] == 1  # A was superseded

    # Check store: A is superseded+stale, B is not
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    by_device = {r["device_id"]: r for r in saved}
    assert by_device["phone_a"]["superseded"] and by_device["phone_a"]["stale"]
    assert not by_device["phone_b"].get("superseded")
    assert not by_device["phone_b"]["stale"]

    # Push only goes to B (use send_push directly)
    res = asyncio.run(push.send_push("alice", {"title": "Test", "body": "Body"}, app="chat"))
    assert res["sent"] == 1
    assert len(seen) == 1 and "/upDEF456" in str(seen[0].url)


def test_different_app_not_superseded(client, fake):
    """Device B with app=brain does NOT supersede device A with app=chat."""
    h = _tok(fake)
    _ntfy(fake)

    # Device A registers for chat app
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP1, "device_id": "phone", "app": "chat"})

    # Device B registers for brain app with same token
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": EP2, "device_id": "phone2", "app": "brain"})
    assert r.status_code == 200, r.text
    assert r.json()["superseded"] == 0  # Different app: not superseded


def test_re_registering_clears_superseded(client, fake, tmp_path):
    """Re-registering a superseded device clears its superseded flag and
    supersedes the device that replaced it."""
    h = _tok(fake)
    _ntfy(fake)

    # A registers
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP1, "device_id": "phone_a", "app": "chat"})
    # B supersedes A
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP2, "device_id": "phone_b", "app": "chat"})
    # A re-registers (new token, same phone) -> clears A's superseded, supersedes B
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": EP3, "device_id": "phone_a", "app": "chat"})
    assert r.status_code == 200, r.text
    assert r.json()["superseded"] == 1  # B was superseded

    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    by_device = {r["device_id"]: r for r in saved}
    assert not by_device["phone_a"].get("superseded"), "A should not be superseded after re-register"
    assert by_device["phone_b"]["superseded"], "B should be superseded by A's re-register"


def test_refresh_stale_keeps_superseded_stale(client, fake, tmp_path, monkeypatch):
    """_refresh_stale never clears stale on a superseded registration,
    even if the token is valid (2026-10-25)."""
    h = _tok(fake)
    _ntfy(fake)

    # Register A, then B (A becomes superseded)
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP1, "device_id": "phone_a", "app": "chat"})
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP2, "device_id": "phone_b", "app": "chat"})

    # Monkeypatch _token_valid to return True (token is valid)
    async def mock_valid(reg):
        return True
    monkeypatch.setattr("assist.push._token_valid", mock_valid)

    # Call _refresh_stale on both regs
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    import asyncio
    asyncio.run(push._refresh_stale(saved))

    # A should still be stale (superseded)
    a_reg = next(r for r in saved if r["device_id"] == "phone_a")
    assert a_reg["stale"], "Superseded registration should remain stale"


def test_same_profile_label_with_another_token_is_not_superseded(client, fake, tmp_path):
    """Two phones of one person may share a profile label: only the token decides."""
    _ntfy(fake)
    fake.add_token("sbmcp_a", "alice+family", ["alice", "family"], name="app-alice-1")
    fake.add_token("sbmcp_b", "alice+family", ["alice", "family"], name="app-alice-2")
    client.post("/v1/app/push/register", headers=bearer("sbmcp_a"),
                json={"endpoint": EP1, "device_id": "phone_a", "app": "chat",
                      "profile_label": "Work"})
    r = client.post("/v1/app/push/register", headers=bearer("sbmcp_b"),
                    json={"endpoint": EP2, "device_id": "phone_b", "app": "chat",
                          "profile_label": "Work"})
    assert r.status_code == 200, r.text
    assert r.json()["superseded"] == 0


def test_superseded_in_public_output(client, fake):
    """The _public output includes superseded flag when set."""
    h = _tok(fake)
    _ntfy(fake)

    # A registers, then B supersedes it
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP1, "device_id": "phone_a", "app": "chat"})
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP2, "device_id": "phone_b", "app": "chat"})

    # List registrations: A should have superseded=True
    regs = client.get("/v1/app/push/register", headers=h).json()["registrations"]
    a = next(r for r in regs if r["device_id"] == "phone_a")
    b = next(r for r in regs if r["device_id"] == "phone_b")
    assert a.get("superseded") is True
    assert b.get("superseded") is None or b.get("superseded") is False
