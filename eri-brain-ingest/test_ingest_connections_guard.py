# SPDX-License-Identifier: MPL-2.0
"""The periodic ingest vets the URL a member typed (SSRF), like the "Prova" button of eri-brain-api."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages"))

from ingest_core import scopes  # noqa: E402


def _wire(monkeypatch, users, admins=(), env=None):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    monkeypatch.delenv("OUTBOUND_ALLOWED_NETWORKS", raising=False)
    monkeypatch.delenv("OUTBOUND_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(scopes, "_fetch_connections",
                        lambda svc: {"users": users, "admins": list(admins)})
    monkeypatch.setattr(scopes, "_env_config", lambda svc: env or {})


def test_a_members_internal_url_is_not_contacted(monkeypatch):
    _wire(monkeypatch, {"bob": {"url": "http://169.254.169.254", "token": "t"},
                        "carol": {"url": "http://10.0.0.5:8050", "token": "t"},
                        "dave": {"url": "https://8.8.8.8", "token": "t"}})
    assert [u for u, _ in scopes.connections("monica")] == ["dave"]


def test_the_administrators_url_is_trusted(monkeypatch):
    _wire(monkeypatch, {"alice": {"url": "http://10.0.0.5:8050", "token": "t"},
                        "bob": {"url": "http://10.0.0.5:8050", "token": "t"}}, admins=["alice"])
    assert [u for u, _ in scopes.connections("monica")] == ["alice"]


def test_a_url_from_the_environment_is_trusted(monkeypatch):
    env = {"url": "http://monica:80", "token": "e"}
    monkeypatch.setenv("MONICA_OWNER", "bob")
    _wire(monkeypatch, {}, env=env)
    assert [u for u, _ in scopes.connections("monica")] == ["bob"]


def test_the_allowlist_still_admits_a_lan_host(monkeypatch):
    _wire(monkeypatch, {"bob": {"url": "http://10.0.0.5:8050", "token": "t"}})
    monkeypatch.setenv("OUTBOUND_ALLOWED_NETWORKS", "10.0.0.0/24")
    assert [u for u, _ in scopes.connections("monica")] == ["bob"]


def test_a_connector_without_url_is_untouched(monkeypatch):
    _wire(monkeypatch, {"bob": {"path": "/data"}})
    assert [u for u, _ in scopes.connections("local_folder")] == ["bob"]
