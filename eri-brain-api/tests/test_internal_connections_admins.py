# SPDX-License-Identifier: MPL-2.0
"""/v1/internal/connections/<service> names the administrators: the ingest trusts only their URLs."""
from conftest import REGISTRY, T_SERVICE, bearer


def test_per_user_connections_list_the_active_administrators(client, monkeypatch):
    from brain_api import internal
    monkeypatch.setattr(internal, "registry", lambda force=False: REGISTRY)
    d = client.get("/v1/internal/connections/monica", headers=bearer(T_SERVICE)).json()
    assert d["admins"] == ["alice"]
