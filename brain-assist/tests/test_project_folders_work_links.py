# SPDX-License-Identifier: AGPL-3.0-only
"""A chat of an ERI Work project searches the project's linked folders (SPEC §98.8):
`nextcloud_folder` links with the SPACE's Nextcloud account, `code_path` links as
server folders for the allowed people; personal folders are unchanged."""
import asyncio

import pytest

from assist import brain, docstores, project_folders as pf
from assist.docstores import NextcloudConf
from assist.errors import ApiError
from assist.history import service as hsvc

SID = "ws_01ARZ3NDEKTSV4RRFFQ69G5FAV"
SCOPE = "work-acme"
SPACE_NC = NextcloudConf("https://cloud.example.test", "acme", "pw")
ALICE_NC = NextcloudConf("https://cloud.example.test", "alice", "pw")


class _Store:
    def __init__(self, projects, convs=None):
        self.projects, self.convs = projects, convs or {}

    def get_project(self, pid):
        return self.projects.get(pid)

    def get_conversation(self, cid):
        return self.convs.get(cid)


def _managed(folders=None):
    return {"id": "f1", "owner": SCOPE, "kind": "user", "name": "Acme", "space_id": SID,
            "brain_project_id": "bp1", "knowledge_folders": folders or []}


@pytest.fixture
def setup(monkeypatch, tmp_path):
    (tmp_path / "acme-app").mkdir()
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", f"projects={tmp_path}")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_USERS", "alice")
    monkeypatch.delenv("PROJECT_FOLDER_CODE_ROOT", raising=False)
    pf.reset_work_links_cache()
    calls = {"brain": 0}
    state = {"links": [{"kind": "nextcloud_folder", "ref": "/Acme/Docs"},
                       {"kind": "code_path", "ref": "acme-app"},
                       {"kind": "repo", "ref": "https://forge.example.test/acme/app"}],
             "space_conf": SPACE_NC, "fail": False}

    async def space_projects(space_id, person):
        calls["brain"] += 1
        if state["fail"]:
            raise ApiError(502, "upstream.unreachable", "down")
        return [{"id": "bp1", "links": state["links"]}, {"id": "bp2", "links": []}]

    async def nextcloud_conf(owner):
        return state["space_conf"] if owner == SCOPE else ALICE_NC

    monkeypatch.setattr(brain, "space_projects", space_projects)
    monkeypatch.setattr(docstores, "nextcloud_conf", nextcloud_conf)

    def use(projects, convs=None):
        monkeypatch.setattr(hsvc, "store", lambda: _Store(projects, convs))
    yield state, calls, use
    pf.reset_work_links_cache()


def _turn(pid, person="alice", conv=None, scope=SCOPE):
    return asyncio.run(pf.for_turn(pid, scope, conv, person=person, space_scope=scope))


def _paths(tf):
    return [(f["provider"], f["path"]) for f in tf.folders]


def test_work_folders_of_maps_kinds(setup):
    out = pf.work_folders_of([{"kind": "nextcloud_folder", "ref": "Acme//Docs/"},
                              {"kind": "nextcloud_folder", "ref": "/Acme/Docs"},
                              {"kind": "code_path", "ref": "acme-app"},
                              {"kind": "code_path", "ref": "a/b"},
                              {"kind": "note_folder", "ref": "Acme"}, "junk"])
    assert [(f["provider"], f["path"], f["origin"]) for f in out] == [
        ("nextcloud", "/Acme/Docs", "work"), ("local", "/projects/acme-app", "work")]


def test_managed_folder_uses_project_links_and_space_account(setup):
    state, calls, use = setup
    use({"f1": _managed([{"provider": "nextcloud", "path": "/Mine"}])})
    tf = _turn("f1")
    assert _paths(tf) == [("nextcloud", "/Acme/Docs"), ("local", "/projects/acme-app")]
    assert tf.conf is SPACE_NC              # the space's account; the person's /Mine is left out


def test_space_without_own_account_drops_project_nextcloud(setup):
    state, calls, use = setup
    state["space_conf"] = NextcloudConf("https://cloud.example.test", "alice", "pw", root="/acme")
    use({"f1": _managed([{"provider": "nextcloud", "path": "/Mine"}])})
    tf = _turn("f1")
    assert _paths(tf) == [("local", "/projects/acme-app"), ("nextcloud", "/Mine")]
    assert tf.conf is ALICE_NC


def test_server_folder_only_for_allowed_person(setup):
    state, calls, use = setup
    state["links"] = [{"kind": "code_path", "ref": "acme-app"}]
    use({"f1": _managed()})
    assert _paths(_turn("f1", person="alice")) == [("local", "/projects/acme-app")]
    pf.reset_work_links_cache()
    assert _turn("f1", person="bob") is None


def test_personal_folder_unchanged_and_no_brain_call(setup):
    state, calls, use = setup
    use({"p1": {"id": "p1", "owner": "alice", "kind": "user", "name": "Mine",
                "knowledge_folders": [{"provider": "nextcloud", "path": "/Mine"}]}})
    tf = asyncio.run(pf.for_turn("p1", "alice", None, person="alice", space_scope=None))
    assert _paths(tf) == [("nextcloud", "/Mine")] and tf.conf is ALICE_NC
    assert calls["brain"] == 0


def test_mem0_down_falls_back_to_folder_own(setup):
    state, calls, use = setup
    state["fail"] = True
    use({"f1": _managed([{"provider": "nextcloud", "path": "/Mine"}])})
    tf = _turn("f1")
    assert _paths(tf) == [("nextcloud", "/Mine")] and tf.conf is ALICE_NC


def test_links_are_cached(setup):
    state, calls, use = setup
    use({"f1": _managed()})
    _turn("f1")
    _turn("f1")
    assert calls["brain"] == 1


def test_conversation_folders_merge_after_project_links(setup):
    state, calls, use = setup
    state["links"] = [{"kind": "code_path", "ref": "acme-app"}]
    conv = {"id": "c1", "owner": SCOPE, "knowledge_folders": [{"provider": "nextcloud", "path": "/Mine"}]}
    use({"f1": _managed()}, {"c1": conv})
    tf = _turn("f1", conv="c1")
    assert _paths(tf) == [("local", "/projects/acme-app"), ("nextcloud", "/Mine")]
