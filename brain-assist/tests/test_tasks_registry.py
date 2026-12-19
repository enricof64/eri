# SPDX-License-Identifier: MPL-2.0
"""SPEC §36.12: task stores register themselves (`assist/tasks/registry.py`).

A new store is an adapter file with a module-level `STORE`; resolve, features,
routes and shared must not need an edit. Fictional users and data; no network."""
import asyncio
import pkgutil
import textwrap

import httpx
import pytest

from conftest import bearer

from assist import features
from assist import tasks as tasks_pkg
from assist.tasks import caldav, registry, resolve

A = bearer("sbmcp_alice")

DUMMY = textwrap.dedent('''
    from assist.tasks.backend import Capabilities
    from assist.tasks.model import Task, TaskList
    from assist.tasks.registry import StoreSpec


    class DummyBackend:
        name = "dummy"

        def __init__(self, token):
            self.capabilities = Capabilities(sharing=True)   # but no origin/user: must not crash
            self.token = token
            self.rows = {}

        async def lists(self):
            return [TaskList(id="l1", name="Dummy list")]

        async def tasks(self, list_id):
            return list(self.rows.values())


    async def _build(ctx):
        token = str(ctx.cfg.get("dummy_token") or "")
        return DummyBackend(token) if token else None


    STORE = StoreSpec("dummy", "Dummy", _build, order=900)
''')


@pytest.fixture
def extra(tmp_path):
    d = tmp_path / "stores"
    d.mkdir()
    (d / "dummy_store.py").write_text(DUMMY)
    registry.reload([d])
    yield d
    registry.reload()


def test_discovers_the_shipped_stores_and_one_default():
    assert registry.slugs() == ["caldav", "internal", "vikunja"]
    assert registry.default().slug == "caldav"
    assert registry.get(" CalDAV ").slug == "caldav" and registry.get("nope") is None


def test_every_module_is_a_store_or_listed_as_a_helper():
    """Add a helper module to this package? List it in registry._SKIP."""
    import importlib
    from pathlib import Path
    names = {m.name for m in pkgutil.iter_modules([str(Path(tasks_pkg.__file__).parent)])}
    stores = {n for n in names - registry._SKIP
              if getattr(importlib.import_module(f"assist.tasks.{n}"), "STORE", None) is not None}
    assert names - registry._SKIP == stores, (
        f"not adapters and not in registry._SKIP: {sorted(names - registry._SKIP - stores)}")
    assert registry._SKIP <= names, f"stale _SKIP entries: {sorted(registry._SKIP - names)}"


def test_duplicate_slug_and_broken_module_are_loud(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    (d / "again.py").write_text(DUMMY)
    (d / "again2.py").write_text(DUMMY)
    with pytest.raises(ImportError, match="duplicate"):
        registry.reload([d])
    (d / "again2.py").unlink()
    (d / "again.py").write_text("raise RuntimeError('boom')")
    with pytest.raises(ImportError, match="again.py"):
        registry.reload([d])
    registry.reload()


def test_a_dummy_store_is_resolvable_visible_and_served_without_touching_core(client, fake, extra):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.routes["GET mem0/v1/internal/connections/tasks"] = lambda r: httpx.Response(200, json={
        "service": "tasks", "scope": "per_user",
        "users": {"alice": {"backend": "dummy", "dummy_token": "t"}}})
    r = asyncio.run(resolve.resolve("alice"))
    assert r.kind == "dummy" and r.backend.token == "t"
    rows = {x["id"]: x for x in features.rows(features.Facts(task_backend=r.kind))}
    assert rows["tasks"]["state"] == features.READY
    s = client.get("/v1/tasks/status", headers=A).json()
    assert s["configured"] and s["backend"] == "dummy" and s["capabilities"]["sharing"]
    # a store that claims sharing but has no Nextcloud account degrades, never crashes
    ls = client.get("/v1/tasks/lists", headers=A)
    assert ls.status_code == 200 and [x["name"] for x in ls.json()["lists"]] == ["Dummy list"]
    from assist.tasks import routes
    assert asyncio.run(routes._principal_of("alice")) is None
    # without its token the dummy store is not linked (no fallback to caldav)
    fake.routes["GET mem0/v1/internal/connections/tasks"] = lambda r: httpx.Response(200, json={
        "service": "tasks", "scope": "per_user", "users": {"alice": {"backend": "dummy"}}})
    from assist import docstores
    docstores.reset_cache()
    resolve.reset_cache()
    assert client.get("/v1/tasks/status", headers=A).json()["reason"] == "not_linked"


def _patch_conf(monkeypatch, tasks_cfg, **others):
    async def conf(service, user_id):
        return tasks_cfg if service == "tasks" else others.get(service, {})
    monkeypatch.setattr(resolve, "_conf", conf)

    async def discover(self):
        return self
    monkeypatch.setattr(caldav.CalDavBackend, "discover", discover)


NC = {"url": "http://dav", "user": "alice", "password": "pa"}


def test_unknown_slug_falls_back_to_caldav_and_empty_is_caldav(monkeypatch, caplog):
    for cfg in ({"backend": "typo"}, {"backend": ""}, {}):
        _patch_conf(monkeypatch, cfg, nextcloud=NC)
        r = asyncio.run(resolve._resolve("alice"))
        assert r.kind == "caldav" and r.backend.name == "caldav"
    assert "unknown task store 'typo'" in caplog.text


def test_vikunja_without_token_is_not_linked_and_never_caldav(monkeypatch):
    _patch_conf(monkeypatch, {"backend": "vikunja", "vikunja_url": "http://vk"}, nextcloud=NC)
    r = asyncio.run(resolve._resolve("alice"))
    assert r.backend is None and r.kind == "" and r.reason == "not_linked"
    _patch_conf(monkeypatch, {"backend": "Vikunja ", "vikunja_url": "http://vk", "vikunja_token": "x",
                              "default_list": "Inbox"}, nextcloud=NC)
    r = asyncio.run(resolve._resolve("alice"))
    assert r.kind == "vikunja" and r.default_list == "Inbox"


def test_caldav_without_credentials_is_not_linked(monkeypatch):
    _patch_conf(monkeypatch, {"backend": "caldav"})
    r = asyncio.run(resolve._resolve("alice"))
    assert r.backend is None and r.reason == "not_linked"
