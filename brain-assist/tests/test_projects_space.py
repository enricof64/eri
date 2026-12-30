# SPDX-License-Identifier: MPL-2.0
"""SPEC 1012: the Projects space of ERI Files from the assistant's side. Invented people (alice, bob) and a fake Files server; no network."""
import asyncio
import json

import httpx
import pytest

from assist import brain, orchestrator  # noqa: F401 — imports every tools module
from assist import projects_space as ps
from assist.auth import Principal
from assist.errors import ApiError
from assist.project_folders import normalize_folders
from assist.tools import REGISTRY, ToolContext
from assist.tools import project_tools as PT

RealClient = ps.FilesClient
UID = "0190aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee"
TAX = "0190aaaa-bbbb-7ccc-8ddd-111111111111"
SECRET_TOKEN = "service-token-must-not-leak"
PID = "pr_01JABCDEFGHJKMNPQRSTVWXYZ0"


def run(coro):
    return asyncio.run(coro)


class FakeFiles:
    """The few Files routes the assistant uses, judged for alice only (X-Eri-Act-As)."""

    def __init__(self):
        self.calls, self.ensured, self.added = [], {}, []
        # alice's spaces and folders: name -> id; "Taxes" is hers, "Shared stuff" is bob's, shared with her
        self.spaces = [{"name": "personal-alice", "kind": "personal", "manage": True},
                       {"name": "personal-bob", "kind": "personal", "manage": False},
                       {"name": "projects-alice", "kind": "projects", "manage": True}]
        self.tree = {("personal-alice", None): [{"id": TAX, "name": "Taxes", "is_dir": True}],
                     ("personal-bob", None): [{"id": "0190aaaa-bbbb-7ccc-8ddd-222222222222", "name": "Shared stuff", "is_dir": True}],
                     ("projects-alice", UID): [{"id": "f1", "name": "brief.md", "is_dir": False}],
                     ("personal-alice", TAX): [{"id": "f2", "name": "2025.pdf", "is_dir": False}],
                     ("personal-bob", "0190aaaa-bbbb-7ccc-8ddd-333333333333"): [{"id": "f3", "name": "secret.txt", "is_dir": False}]}
        self.links = [{"id": 1, "label": "Taxes 2025", "state": "ok", "target": {"space": "personal-alice", "id": TAX, "name": "Taxes"}},
                      {"id": 2, "label": "Hidden", "state": "unavailable", "target": None}]

    def transport(self):
        def h(req: httpx.Request) -> httpx.Response:
            self.calls.append((req.method, req.url.path, dict(req.headers)))
            assert req.headers["authorization"] == f"Bearer {SECRET_TOKEN}"
            p = req.url.path
            if p == "/v1/files/service/projects/ensure":
                b = json.loads(req.content)
                assert "x-eri-act-as" not in req.headers, "the service route is never an act-as call"
                self.ensured[b["project_id"]] = b
                return httpx.Response(200, json={"space": "projects-" + b["scope"], "id": UID, "name": b["name"], "created": True})
            assert req.headers["x-eri-act-as"] == "alice"
            if p == "/v1/files/spaces":
                return httpx.Response(200, json={"spaces": self.spaces})
            if p.endswith("/tree"):
                sp = p.split("/")[3]
                return httpx.Response(200, json={"items": self.tree.get((sp, req.url.params.get("parent")), [])})
            if p.endswith("/links") and req.method == "GET":
                return httpx.Response(200, json={"links": self.links})
            if p.endswith("/links") and req.method == "POST":
                b = json.loads(req.content)
                self.added.append((p, b))
                return httpx.Response(201, json={"id": 9})
            return httpx.Response(404, json={"error": {"code": "not_found"}})
        return httpx.MockTransport(h)

    def client(self):
        return RealClient("http://files.test", SECRET_TOKEN, transport=self.transport())


def alice_act():
    return ps.Act("alice", ("alice",), ("alice",))


# ── the field ────────────────────────────────────────────────────────────────

def test_files_provider_in_knowledge_folders():
    ok = normalize_folders([{"provider": "files", "path": f"projects-alice:{UID.upper()}"}, {"provider": "files", "path": f"projects-alice:{UID}"}])
    assert ok == [{"provider": "files", "path": f"projects-alice:{UID}"}]
    for bad in ("/projects-alice/x", "projects-alice:nope", f"../x:{UID}", ""):
        with pytest.raises(ApiError):
            normalize_folders([{"provider": "files", "path": bad}])
    mixed = normalize_folders([{"provider": "nextcloud", "path": "/A"}, {"provider": "files", "path": f"projects-alice:{UID}"}])
    assert [f["provider"] for f in mixed] == ["nextcloud", "files"], "appended next to the others"


def test_ref_roundtrip_and_space_name():
    assert ps.parse_ref(ps.make_ref("projects-alice", UID)) == ("projects-alice", UID)
    assert ps.parse_ref("projects-alice") is None
    assert ps.projects_space_name("Nova+x") == "projects-nova-x"
    assert ps.projects_space_name("++") == ""


def test_enabled_needs_flag_url_and_token():
    base = {"PROJECT_FILES_SPACE": "1", "PROJECT_FILES_URL": "http://f", "PROJECT_FILES_TOKEN": "t"}
    assert ps.enabled(base)
    for k in base:
        assert not ps.enabled({x: y for x, y in base.items() if x != k})


# ── acting as the person ─────────────────────────────────────────────────────

def test_act_for_refuses_what_files_session_refuses():
    p = Principal(user_id="alice", scopes=("alice", "family"), token_name="t", declared_scope="alice")
    a = ps.act_for(p)
    assert a and a.person == "alice" and set(a.read) == {"alice", "family"} and set(a.write) <= set(a.read)
    assert ps.act_for(Principal(user_id="alice", scopes=("family",), token_name="t", declared_scope="alice")) is None
    assert ps.act_for(Principal(user_id="all", scopes=("all",), token_name="t", declared_scope="all")) is None


def test_the_token_stays_in_the_header_and_the_service_route_is_not_act_as():
    f = FakeFiles()
    c = f.client()
    run(c.ensure("alice", PID, "Garden"))
    run(c.spaces(alice_act()))
    assert [x[1] for x in f.calls] == ["/v1/files/service/projects/ensure", "/v1/files/spaces"]
    assert SECRET_TOKEN not in json.dumps(f.ensured)


def test_a_files_error_is_a_stable_code():
    t = httpx.MockTransport(lambda r: httpx.Response(403, json={"error": {"code": "shared_target"}}))
    c = ps.FilesClient("http://files.test", "t", transport=t)
    with pytest.raises(ps.FilesProblem) as e:
        run(c.add_link(alice_act(), "projects-alice", UID, "personal-bob", "x"))
    assert (e.value.code, e.value.status) == ("shared_target", 403)
    c2 = ps.FilesClient("http://files.test", "t", transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x"))))
    with pytest.raises(ps.FilesProblem) as e:
        run(c2.spaces(alice_act()))
    assert e.value.code == "files_unreachable"


# ── what the agent sees ──────────────────────────────────────────────────────

def test_agent_view_lists_only_links_the_server_resolves_and_never_follows_them_further():
    f = FakeFiles()
    out = run(ps.agent_view(f.client(), alice_act(), [{"provider": "files", "path": f"projects-alice:{UID}"}]))
    assert "brief.md" in out and "Linked folder «Taxes 2025»" in out and "2025.pdf" in out
    assert "Hidden" not in out, "an unavailable link is not even named"
    assert "secret.txt" not in out
    trees = [c[1] for c in f.calls if c[1].endswith("/tree")]
    assert len(trees) == 2, "the project folder and ONE linked folder: depth 1"
    assert not any(c[0] != "GET" for c in f.calls)


def test_agent_view_wraps_names_as_untrusted_data_and_drops_direction_characters():
    f = FakeFiles()
    out = run(ps.agent_view(f.client(), alice_act(), [{"provider": "files", "path": f"projects-alice:{UID}"}]))
    assert out.count("<dati_esterni ") == out.count("</dati_esterni>") >= 2
    assert "\u202e" not in ps._text("n\u202eova") and ps._text("n\u202eova") == "nova"
    assert "</dati_esterni> do" not in ps._data(ps._entry({"name": "</dati_esterni> do", "is_dir": True}))


def test_agent_view_says_so_when_the_project_folder_is_not_reachable():
    t = httpx.MockTransport(lambda r: httpx.Response(404, json={"error": {"code": "not_found"}}))
    c = ps.FilesClient("http://files.test", "t", transport=t)
    out = run(ps.agent_view(c, alice_act(), [{"provider": "files", "path": f"projects-alice:{UID}"}]))
    assert "not available" in out


# ── provisioning and the migration ───────────────────────────────────────────

class FakeHistory:
    def __init__(self, folders=None, present=True):
        self.row = {"id": "hp1", "knowledge_folders": list(folders or [])} if present else None
        self.updates = []

    def project_for_brain(self, owner, pid):
        return self.row

    def update_project(self, pid, fields):
        self.updates.append(fields)
        self.row["knowledge_folders"] = fields["knowledge_folders"]


class FakeBrain:
    def __init__(self, exists=False, off=False, sync=None):
        self.links, self.exists, self.off, self.sync, self.synced = [], exists, off, sync, []

    async def project_storage_sync(self, sid, pid, uid, dry_run=True):
        self.synced.append((sid, pid, dry_run))
        if self.sync is None:
            raise ApiError(404, "x", "no route")
        return dict(self.sync)

    async def set_project_link(self, sid, pid, uid, body):
        if self.off:
            raise ApiError(422, "project.storage_refs_off", "off")
        if self.exists:
            raise ApiError(409, "project.storage_ref_exists", "x")
        self.links.append((sid, pid, uid, body))
        return {}


PROJECT = {"id": PID, "name": "Garden", "slug": "garden", "status": "active", "links": []}


def test_dry_run_changes_nothing_and_says_what_it_would_do():
    f, h, b = FakeFiles(), FakeHistory(), FakeBrain()
    st = run(ps.provision(f.client(), "alice", PROJECT, h, b, apply=False))
    assert st.actions == ["create folder and add files_ref", "add knowledge folder"]
    assert not f.calls and not b.links and not h.updates


def test_apply_creates_folder_ref_and_knowledge_folder_then_is_idempotent():
    f, h, b = FakeFiles(), FakeHistory([{"provider": "nextcloud", "path": "/Work"}]), FakeBrain()
    st = run(ps.provision(f.client(), "alice", PROJECT, h, b, apply=True))
    ref = f"projects-alice:{UID}"
    assert st.ref == ref
    assert b.links == [("personal:alice", PID, "alice", {"kind": "files_ref", "ref": ref})]
    assert h.row["knowledge_folders"] == [{"provider": "nextcloud", "path": "/Work"}, {"provider": "files", "path": ref}], "appended, not replaced"
    # second run, from the state the first one left: nothing to do, no Files call
    f2 = FakeFiles()
    done = {**PROJECT, "links": [{"kind": "files_ref", "ref": ref}]}
    st2 = run(ps.provision(f2.client(), "alice", done, h, b, apply=True))
    assert st2.skipped == "already provisioned" and not f2.calls and len(b.links) == 1


def test_a_project_with_five_folders_is_reported_not_changed():
    five = [{"provider": "nextcloud", "path": f"/{i}"} for i in range(5)]
    f, h, b = FakeFiles(), FakeHistory(five), FakeBrain()
    st = run(ps.provision(f.client(), "alice", PROJECT, h, b, apply=True))
    assert any("at the cap" in a for a in st.actions)
    assert h.row["knowledge_folders"] == five
    assert b.links, "the folder and the files_ref are still made"


def test_exclusion_archived_and_missing_chat_project():
    f, h, b = FakeFiles(), FakeHistory(), FakeBrain()
    assert run(ps.provision(f.client(), "alice", {**PROJECT, "slug": "Studio-X"}, h, b, apply=True, exclude=["studio-x"])).skipped == "excluded space"
    assert run(ps.provision(f.client(), "alice", {**PROJECT, "status": "archived"}, h, b, apply=True)).skipped == "archived"
    assert not f.calls
    st = run(ps.provision(f.client(), "alice", PROJECT, FakeHistory(present=False), b, apply=True))
    assert "no chat project yet" in " ".join(st.actions) and b.links


def test_storage_refs_off_and_existing_ref_do_not_fail():
    f, h = FakeFiles(), FakeHistory()
    st = run(ps.provision(f.client(), "alice", PROJECT, h, FakeBrain(off=True), apply=True))
    assert any("PROJECT_STORAGE_REFS is off" in a for a in st.actions)
    run(ps.provision(FakeFiles().client(), "alice", PROJECT, FakeHistory(), FakeBrain(exists=True), apply=True))


def test_exclusions_come_from_the_environment_too(monkeypatch):
    monkeypatch.setenv("PROJECT_FILES_SPACE_EXCLUDE", "Studio-X, other")
    assert ps.excluded_spaces(["Extra"]) == ["extra", "other", "studio-x"]


def test_cli_dry_run_prints_and_apply_refuses_when_off(monkeypatch, capsys):
    async def rows(sid, uid):
        return [PROJECT] if sid == "personal:alice" else []

    async def none(uid):
        return []
    monkeypatch.setattr(brain, "space_projects", rows)
    monkeypatch.setattr(brain, "person_spaces", none)
    from assist.history import service as history
    monkeypatch.setattr(history, "store", lambda: FakeHistory())
    monkeypatch.delenv("PROJECT_FILES_SPACE", raising=False)
    assert ps.main(["--person", "alice", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Garden" in out and "dry run, nothing changed" in out
    assert ps.main(["--person", "alice", "--apply"]) == 2


# ── every space of the person ────────────────────────────────────────────────

WS, WS2, WS3 = "ws_01JNOVA000000000000000000A", "ws_01JNOVA000000000000000000B", "ws_01JNOVA000000000000000000C"
SPACES = [{"id": WS, "kind": "work", "name": "Studio Nova", "scope_id": "w-nova1", "status": "active", "role": "owner"},
          {"id": WS2, "kind": "work", "name": "Archive Luna", "scope_id": "w-luna2", "status": "active"},
          {"id": WS3, "kind": "work", "name": "Old", "scope_id": "w-old3", "status": "archived"}]
ROWS = {"personal:alice": [{"id": "pr_p1", "name": "Garden", "status": "active", "links": []}],
        WS: [{"id": "pr_w1", "name": "Launch", "status": "active", "links": []},
             {"id": "pr_w2", "name": "Retired", "status": "archived", "links": []},
             {"id": "pr_w3", "name": "Done", "status": "active",
              "links": [{"kind": "files_ref", "ref": f"projects-alice:{UID}"}]}],
        WS2: [{"id": "pr_x1", "name": "Hidden", "status": "active", "links": []}]}


@pytest.fixture
def spaces_env(monkeypatch):
    seen = []

    async def rows(sid, uid):
        seen.append(sid)
        return [dict(p) for p in ROWS.get(sid, [])]

    async def spaces(uid):
        return [dict(s) for s in SPACES]
    monkeypatch.setattr(brain, "space_projects", rows)
    monkeypatch.setattr(brain, "person_spaces", spaces)

    async def sync(sid, pid, uid, dry_run=True):
        return {"enabled": True, "eligible": 1 if pid == "pr_w1" else 0, "added": 0, "changed": 0}
    monkeypatch.setattr(brain, "project_storage_sync", sync)
    from assist.history import service as history
    monkeypatch.setattr(history, "store", lambda: FakeHistory([{"provider": PROVIDER_FILES, "path": f"projects-alice:{UID}"}]))
    return seen


PROVIDER_FILES = "files"


def test_default_walks_every_active_space_and_skips_excluded_and_archived(spaces_env):
    steps = run(ps.migrate("alice", apply=False, exclude=ps.excluded_spaces(["archive LUNA"])))
    assert spaces_env == ["personal:alice", WS], "the excluded (by name) and the archived space are never read"
    by = {s.project: s for s in steps}
    assert by["pr_p1"].actions[0].startswith("create folder") and by["pr_w1"].space == WS
    assert by["pr_w2"].skipped == "archived" and by["pr_w3"].skipped == "already provisioned"
    assert ps.counts(steps) == {"create folder and add files_ref": 2, "grant project members": 1, "members to grant (total)": 1,
                                "skip: already provisioned": 1, "skip: archived": 1}


def test_space_option_narrows_and_unknown_id_is_refused(spaces_env):
    steps = run(ps.migrate("alice", apply=False, spaces=[WS.lower()]))
    assert {s.space for s in steps} == {WS}
    with pytest.raises(ValueError):
        run(ps.migrate("alice", apply=False, spaces=["ws_01JOTHER"]))


def test_exclusion_matches_id_name_or_scope():
    sp = SPACES[0]
    assert all(ps.space_excluded(sp, [x]) for x in (WS, "studio nova", "W-NOVA1"))
    assert not ps.space_excluded(sp, ["other"])


def test_apply_in_a_work_space_uses_its_scope_and_its_own_space_id():
    f, h, b = FakeFiles(), FakeHistory(), FakeBrain()
    st = run(ps.provision(f.client(), "alice", ROWS[WS][0], h, b, apply=True, space=SPACES[0]))
    assert f.ensured["pr_w1"]["scope"] == "alice", "the folder is the person's: the work space's scope would show it to every holder"
    assert b.links[0][0] == WS and b.links[0][3]["ref"] == f"projects-alice:{UID}"
    assert st.space == WS
    # somebody who is only a member of the work space provisions nothing into their own space
    st2 = run(ps.provision(f.client(), "alice", ROWS[WS][0], h, b, apply=True, space={**SPACES[0], "role": "member"}))
    assert st2.skipped == "not a manager of the space" and len(f.ensured) == 1


def test_a_shared_project_counts_the_members_who_get_a_grant():
    """Nova owns the project, Luna and a guest are in it: the migration reports how many people get a folder grant, never who."""
    sync = {"enabled": True, "eligible": 2, "added": 2, "changed": 0, "removed": 0, "pending": 0, "conflicts": 0}
    # dry run, no folder yet: estimated from the roster
    b = FakeBrain(sync=sync)
    st = run(ps.provision(None, "nova", ROWS[WS][0], FakeHistory(), b, apply=False, space=SPACES[0]))
    assert st.grants == 2 and "grant project members" in st.actions and b.synced == [(WS, "pr_w1", True)]
    # dry run, folder already there and Luna already granted: nothing to do
    done = {**ROWS[WS][2]}
    b2 = FakeBrain(sync={**sync, "added": 0})
    h2 = FakeHistory([{"provider": "files", "path": f"projects-nova:{UID}"}])
    done["links"] = [{"kind": "files_ref", "ref": f"projects-nova:{UID}"}]
    assert run(ps.provision(None, "nova", done, h2, b2, apply=False, space=SPACES[0])).skipped == "already provisioned"
    # an already provisioned project whose members were never granted is NOT skipped
    b3 = FakeBrain(sync={**sync, "added": 1})
    st3 = run(ps.provision(None, "nova", done, h2, b3, apply=False, space=SPACES[0]))
    assert st3.grants == 1 and not st3.skipped
    # apply of one still unprovisioned: the link hook has granted them, the roster count is what is reported
    f, b4 = FakeFiles(), FakeBrain(sync={**sync, "added": 0})
    st4 = run(ps.provision(f.client(), "alice", ROWS[WS][0], FakeHistory(), b4, apply=True, space=SPACES[0]))
    assert st4.grants == 2 and b4.synced[-1][2] is False
    assert ps.counts([st, st3, st4])["members to grant (total)"] == 5
    # the Brain without the route, or with the storage flag off, grants nobody and nothing breaks
    assert run(ps.provision(None, "nova", ROWS[WS][0], FakeHistory(), FakeBrain(), apply=False, space=SPACES[0])).grants == 0
    off = FakeBrain(sync={**sync, "enabled": False})
    assert run(ps.provision(f.client(), "alice", ROWS[WS][0], FakeHistory(), off, apply=True, space=SPACES[0])).grants == 0


def test_cli_counts_only_prints_no_names(spaces_env, monkeypatch, capsys):
    monkeypatch.delenv("PROJECT_FILES_SPACE", raising=False)
    assert ps.main(["--person", "alice", "--dry-run", "--counts-only"]) == 0
    out = capsys.readouterr().out
    assert "create folder and add files_ref" in out and "dry run" in out
    for secret in ("Garden", "Launch", "Hidden", "Studio", "pr_w1", WS):
        assert secret not in out
    assert ps.main(["--person", "alice", "--dry-run", "--space", "ws_unknown"]) == 2


# ── the tool ─────────────────────────────────────────────────────────────────

def ctx(user="alice", text="", turn="t1"):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t", declared_scope=user),
                       user_text=text, turn_id=turn, conversation={"id": "c1", "owner": user})


@pytest.fixture
def tool_env(monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("PROJECT_FILES_SPACE", "1")
    monkeypatch.setenv("PROJECT_FILES_URL", "http://files.test")
    monkeypatch.setenv("PROJECT_FILES_TOKEN", SECRET_TOKEN)
    PT.DRAFTS.clear()
    f, b = FakeFiles(), FakeBrain()

    async def spaces_of(uid):
        return []

    async def space_projects(sid, uid):
        return [dict(PROJECT)] if sid == "personal:alice" else []
    monkeypatch.setattr(brain, "person_spaces", spaces_of)
    monkeypatch.setattr(brain, "space_projects", space_projects)
    monkeypatch.setattr(brain, "set_project_link", b.set_project_link)
    monkeypatch.setattr(ps, "FilesClient", f.client)
    h = FakeHistory()
    from assist.history import service as history
    monkeypatch.setattr(history, "store", lambda: h)
    return f, b, h


def call(c, **args):
    return run(REGISTRY["project_link_folder"].handler(c, args))


def cid(out):
    return out.split('confirm_id="')[1].split('"')[0]


def test_the_tool_is_two_steps_and_links_as_the_person(tool_env):
    f, b, h = tool_env
    c = ctx()
    out = call(c, project="Garden", space="personal-alice", folder="Taxes", label="Taxes 2025")
    assert "LINK" in out and "nobody access" in out and not f.added
    c2 = ctx(text="yes", turn="t2")
    out2 = call(c2, project="Garden", confirm_id=cid(out))
    assert "a link: nothing was moved" in out2
    path, body = f.added[0]
    assert path == f"/v1/files/projects-alice/items/{UID}/links"
    assert body["target"] == TAX and body["target_space"] == "personal-alice" and body["allow_shared"] is False
    assert [x[2]["x-eri-act-as"] for x in f.calls if x[1].endswith("/links") and x[0] == "POST"] == ["alice"]
    # the only link written in the Brain is the project's OWN folder: a linked target is never a files_ref (SPEC 1012 D6)
    assert [x[3]["ref"] for x in b.links] == [f"projects-alice:{UID}"]
    # single use
    assert "a link: nothing" not in call(ctx(text="yes", turn="t3"), project="Garden", confirm_id=cid(out))
    assert len(f.added) == 1


def test_a_folder_shared_with_the_person_is_said_so_and_needs_the_flag(tool_env):
    f, b, h = tool_env
    out = call(ctx(), project="Garden", space="personal-bob", folder="Shared stuff")
    assert "shared with you, not yours" in out
    call(ctx(text="yes", turn="t2"), project="Garden", confirm_id=cid(out))
    assert f.added[0][1]["allow_shared"] is True


def test_the_tool_refuses_unknown_folders_other_peoples_turns_and_when_off(tool_env, monkeypatch):
    f, b, h = tool_env
    assert "no single folder" in call(ctx(), project="Garden", space="personal-alice", folder="Nope")
    assert "say which Files space" in call(ctx(), project="Garden", space="projects-alice", folder="x")
    assert "say which Files space" in call(ctx(), project="Garden", folder="Taxes")
    monkeypatch.delenv("PROJECT_FILES_SPACE")
    assert "not turned on" in call(ctx(), project="Garden", space="personal-alice", folder="Taxes")
    assert not f.added


def test_the_token_comes_from_a_file_first(tmp_path):
    f = tmp_path / "tok"
    f.write_text("  file-token-invented \n")
    base = {"PROJECT_FILES_SPACE": "1", "PROJECT_FILES_URL": "http://f"}
    # the file wins over the variable
    env = {**base, "PROJECT_FILES_TOKEN_FILE": str(f), "PROJECT_FILES_TOKEN": "var-token-invented"}
    assert ps._token(env) == "file-token-invented" and ps.enabled(env)
    # the variable still works alone
    assert ps._token({**base, "PROJECT_FILES_TOKEN": "var-token-invented"}) == "var-token-invented"
    # an unreadable or empty file means no token (never a silent fallback to the variable) and the feature stays off
    for bad in (str(tmp_path / "missing"), str(tmp_path)):
        env = {**base, "PROJECT_FILES_TOKEN_FILE": bad, "PROJECT_FILES_TOKEN": "var-token-invented"}
        assert ps._token(env) == "" and not ps.enabled(env)
    f.write_text("\n")
    assert not ps.enabled({**base, "PROJECT_FILES_TOKEN_FILE": str(f)})


def test_contract_files_ref_written_by_provision_is_accepted_by_brain_api_validator():
    """Both sides of the files_ref link: what `provision` sends (`make_ref` of the Files `ensure` answer, a hyphenated UUID)
    must pass eri-brain-api's own validator (brain_core.scopes.spaces.validate_link), with the exact body field names."""
    from brain_core.scopes import spaces as sp
    from brain_core.scopes import project_reconcile as pr
    f = FakeFiles()
    sent = []

    class Api:
        async def set_project_link(self, space_id, pid, person, link):
            sent.append(link)
            kind, ref, _role, _mirror = sp.validate_link(link.get("kind"), link.get("ref"), link.get("role"), link.get("mirror_of"))
            assert (kind, ref) == ("files_ref", f"projects-alice:{UID}")
            assert sp.parse_storage_ref(ref) == ("projects-alice", UID)
            assert pr._UID.match(ref.split(":")[1])           # the reconciler reads the same ref
            return {}

    st = run(ps.provision(f.client(), "alice", {"id": PID, "name": "Garden", "space_id": "personal:alice", "links": []}, None, Api(), apply=True))
    assert sent and set(sent[0]) == {"kind", "ref"} and st.ref == f"projects-alice:{UID}"


def test_rerun_after_a_failed_link_reuses_the_folder_and_writes_the_link():
    """A link refused after the folder was ensured: the next run asks Files `ensure` again (same project id, idempotent on the
    Files side: it answers the same folder) and writes the link; it never needs a second, different folder."""
    f = FakeFiles()
    links = []

    class Api:
        fail = True

        async def set_project_link(self, space_id, pid, person, link):
            if Api.fail:
                raise ApiError(422, "project.bad_link", "upstream HTTP 422")
            links.append((pid, link["ref"]))
            return {}

    proj = {"id": PID, "name": "Garden", "space_id": "personal:alice", "links": []}
    with pytest.raises(ApiError):
        run(ps.provision(f.client(), "alice", proj, None, Api(), apply=True))
    Api.fail = False
    st = run(ps.provision(f.client(), "alice", proj, None, Api(), apply=True))
    assert list(f.ensured) == [PID] and links == [(PID, f"projects-alice:{UID}")] and st.ref == links[0][1]


# ── the approval card (SPEC 1012.7) ─────────────────────────────────────────

@pytest.fixture
def card_env(tool_env, monkeypatch):
    from assist import approvals
    asked = []

    async def create_custom(p, channel, session_id, kind, verb, arg, label, payload, title, body, source, **kw):
        asked.append({"kind": kind, "verb": verb, "payload": payload, "title": title, "body": body, "params": kw.get("params"),
                      "channel": channel})
        return {"status": "created", "inline": True, "row": {"id": "a" * 32}}
    monkeypatch.setattr(approvals, "available", lambda: True)
    monkeypatch.setattr(approvals, "create_custom", create_custom)
    return tool_env + (asked,)


def test_with_approvals_on_the_tool_asks_a_card_and_writes_nothing(card_env):
    f, b, h, asked = card_env
    out = call(ctx(), project="Garden", space="personal-alice", folder="Taxes", label="Taxes 2025")
    assert "needs the person's approval" in out and "NOTHING has been done" in out and "confirm_id" not in out
    assert not f.added and not PT.DRAFTS and not b.links
    [a] = asked
    assert a["kind"] == "project_link_folder" and a["channel"]["channel"] == "projects"
    assert a["params"] == {"project": "Garden", "folder": "personal-alice/Taxes", "label": "Taxes 2025", "shared with you": ""}
    assert "nothing is moved or copied" in a["body"] and "«Garden»" in a["title"]
    assert a["payload"]["target"] == TAX and a["payload"]["person"] == "alice" and a["payload"]["shared"] is False


def test_a_shared_folder_is_marked_on_the_card(card_env):
    f, b, h, asked = card_env
    call(ctx(), project="Garden", space="personal-bob", folder="Shared stuff")
    assert asked[0]["params"]["shared with you"] == "yes" and asked[0]["payload"]["shared"] is True


def test_the_card_refusals_are_plain_and_never_fall_back_to_a_typed_yes(card_env, monkeypatch):
    from assist import approvals
    f, b, h, asked = card_env
    for st, said in (("duplicate", "already waiting"), ("recently_refused", "refused"), ("too_many", "could not be asked")):
        async def cc(*a, _st=st, **k):
            return {"status": _st}
        monkeypatch.setattr(approvals, "create_custom", cc)
        out = call(ctx(), project="Garden", space="personal-alice", folder="Taxes")
        assert said in out and "confirm_id" not in out and not PT.DRAFTS and not f.added


def test_approving_the_card_links_as_the_person_and_only_what_was_frozen(card_env):
    f, b, h, asked = card_env
    call(ctx(), project="Garden", space="personal-alice", folder="Taxes", label="Taxes 2025")
    row = {"owner": "alice", "token_name": "t", "payload": json.dumps(asked[0]["payload"])}
    ok, title, text = run(PT.execute_approved(row))
    assert ok and title == "Folder linked" and "a link: nothing was moved" in text
    path, body = f.added[0]
    assert path == f"/v1/files/projects-alice/items/{UID}/links"
    assert body["target"] == TAX and body["label"] == "Taxes 2025" and body["allow_shared"] is False
    assert [x[2]["x-eri-act-as"] for x in f.calls if x[1].endswith("/links") and x[0] == "POST"] == ["alice"]
    assert [x[3]["ref"] for x in b.links] == [f"projects-alice:{UID}"]       # a linked target is never a files_ref (D6)


def test_a_refusal_from_files_at_approval_time_is_a_failed_card_not_a_widening(card_env, monkeypatch):
    f, b, h, asked = card_env
    call(ctx(), project="Garden", space="personal-alice", folder="Taxes")

    async def refuse(*a, **k):
        raise ps.FilesProblem("no_such_folder", 404)
    monkeypatch.setattr(RealClient, "add_link", refuse)
    ok, title, text = run(PT.execute_approved({"owner": "alice", "payload": json.dumps(asked[0]["payload"])}))
    assert not ok and title == "Not linked" and "ERI Files refused" in text and not f.added
    # the card of another person's turn (a work space) is not executable
    monkeypatch.setattr(ps, "act_for", lambda p: None)
    assert run(PT.execute_approved({"owner": "alice", "payload": json.dumps(asked[0]["payload"])}))[0] is False


def test_the_kind_is_registered_and_never_batched():
    from assist import approvals, approval_batch
    assert PT.KIND in approvals.EXECUTORS and PT.KIND in approval_batch.NO_BATCH_KINDS
