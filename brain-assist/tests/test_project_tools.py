# SPDX-License-Identifier: MPL-2.0
"""The project tools (SPEC 1008): list, create with faces, change faces, file THIS chat, link a resource.
Reads are free; every write is a draft that needs a later explicit yes; the server (faked here) decides membership."""
import asyncio

import pytest

from assist import brain, orchestrator  # noqa: F401 — imports every tools module
from assist.auth import Principal
from assist.errors import ApiError
from assist.tools import REGISTRY, ToolContext, enabled, packs
from assist.tools import project_tools as PT

PID = "pr_01JABCDEFGHJKMNPQRSTVWXYZ0"


def ctx(user="alice", text="", turn="t1", cid="c1"):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t", declared_scope=user),
                       user_text=text, turn_id=turn, conversation={"id": cid, "owner": user} if cid else None)


def run(coro):
    return asyncio.run(coro)


class Server:
    """eri-brain-api as the person: alice has one personal project; a guest cannot write."""

    def __init__(self, readonly=False):
        self.readonly = readonly
        self.created, self.faces_put, self.links, self.asked = [], [], [], []
        self.projects = [{"id": PID, "name": "Garden", "slug": "garden", "status": "active", "faces": ["event"]}]

    def install(self, mp):
        async def spaces_of(uid):
            self.asked.append(("spaces", uid))
            return [{"id": "ws_other", "kind": "work", "name": "Studio", "status": "active"}]

        async def space_projects(sid, uid):
            self.asked.append(("projects", sid, uid))
            return list(self.projects) if sid == "personal:alice" else []

        async def create(sid, uid, body):
            if self.readonly:
                err = ApiError(403, "upstream.error", "x")
                raise err
            self.created.append((sid, uid, body))
            return {"id": "pr_NEW", "name": body["name"], "faces": body["faces"]}

        async def faces(sid, pid, uid):
            return {"faces": ["event"]}

        async def put_faces(sid, pid, uid, fs):
            self.faces_put.append((sid, pid, uid, fs))
            return {"faces": fs, "applied_now": {"launch": {"docs": ["d1", "d2"], "goals": ["g1"]}}}

        async def link(sid, pid, uid, body):
            self.links.append((sid, pid, uid, body))
            return {}
        mp.setattr(brain, "person_spaces", spaces_of)
        mp.setattr(brain, "space_projects", space_projects)
        mp.setattr(brain, "create_space_project", create)
        mp.setattr(brain, "project_faces", faces)
        mp.setattr(brain, "set_project_faces", put_faces)
        mp.setattr(brain, "set_project_link", link)


@pytest.fixture
def srv(monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    PT.DRAFTS.clear()
    s = Server()
    s.install(monkeypatch)

    async def default_space(uid):
        return {"id": f"personal:{uid}", "kind": "personal", "name": "", "source": "auto"}
    from assist import project_spaces
    monkeypatch.setattr(project_spaces, "default_space", default_space)
    return s


def call(tool, c, **args):
    return run(REGISTRY[tool].handler(c, args))


def confirm_id(out):
    return out.split('confirm_id="')[1].split('"')[0]


# ── registration and vocabulary ─────────────────────────────────────────────

def test_vocabulary_matches_the_server():
    from brain_core.scopes import project_templates as pt
    from brain_core.scopes import spaces as bsp
    assert PT.FACES == pt.FACES
    assert PT.LINK_KINDS == bsp.LINK_KINDS


def test_tools_are_in_the_projects_pack_and_not_in_canonical():
    from assist.tools import CANONICAL
    assert set(PT.NAMES) == set(packs.PACKS["projects"].tools)
    assert not set(PT.NAMES) & set(CANONICAL)
    assert all(n in REGISTRY for n in PT.NAMES)
    assert packs.PACKS["projects"].words.search("create a new project called Business plan")
    assert packs.PACKS["projects"].words.search("crea un progetto")


def test_not_offered_when_spaces_are_off(monkeypatch):
    monkeypatch.delenv("SPACES_ENABLED", raising=False)
    names = run(enabled(list(PT.NAMES), ctx().principal))
    assert names == []
    monkeypatch.setenv("SPACES_ENABLED", "1")
    assert run(enabled(list(PT.NAMES), ctx().principal)) == list(PT.NAMES)


def test_every_write_tool_is_two_step():
    for n in PT.NAMES:
        t = REGISTRY[n]
        if n == "project_list":
            assert t.read_only and t.idempotency == "natural"
        else:
            assert "confirm_id" in t.parameters["properties"] and t.idempotency == "key"


# ── reads ───────────────────────────────────────────────────────────────────

def test_list_shows_name_faces_and_id(srv):
    out = call("project_list", ctx())
    assert "Garden" in out and "event" in out and PID in out
    assert ("projects", "personal:alice", "alice") in srv.asked


# ── create ──────────────────────────────────────────────────────────────────

def test_create_changes_nothing_until_a_later_yes(srv):
    c = ctx()
    out = call("project_create", c, name="Business plan", faces=["business_plan"], move_chat=True)
    assert "DRAFT, NOT DONE YET" in out and "business_plan" in out and "move this chat" in out
    assert srv.created == [] and c.confirm and c.confirm["tool"] == "project_create"
    cid = confirm_id(out)
    # the same turn, or a message that is not a yes: refused
    assert "on your own" in call("project_create", ctx(text="yes", turn="t1"), confirm_id=cid)
    assert "not an explicit confirmation" in call("project_create", ctx(text="make it blue", turn="t2"), confirm_id=cid)
    assert srv.created == []


def test_create_after_yes_writes_once_as_the_person(srv, monkeypatch):
    moved = []

    async def fake_file(ctx_, sid, project):
        moved.append((sid, project["id"]))
        return "This chat is now in the project."
    monkeypatch.setattr(PT, "_file_chat", fake_file)
    out = call("project_create", ctx(), name="Business plan", faces=["Business Plan"], move_chat=True)
    cid = confirm_id(out)
    done = call("project_create", ctx(text="yes", turn="t2"), confirm_id=cid)
    assert "Created project" in done and "business_plan" in done and "now in the project" in done
    assert srv.created == [("personal:alice", "alice", {"name": "Business plan", "faces": ["business_plan"]})]
    assert moved == [("personal:alice", "pr_NEW")]
    assert "Draft expired" in call("project_create", ctx(text="yes", turn="t3"), confirm_id=cid)    # single use
    assert len(srv.created) == 1


def test_create_refuses_an_unknown_face_before_drafting(srv):
    out = call("project_create", ctx(), name="X", faces=["unicorn"])
    assert "Unknown face" in out and "DRAFT" not in out and not PT.DRAFTS


def test_a_draft_belongs_to_one_person_and_one_chat(srv):
    cid = confirm_id(call("project_create", ctx(), name="A"))
    assert "expired or unknown" in call("project_create", ctx(user="bob", text="yes", turn="t2"), confirm_id=cid)
    assert "expired or unknown" in call("project_create", ctx(text="yes", turn="t2", cid="other"), confirm_id=cid)


def test_a_read_only_member_is_refused_in_a_plain_sentence(srv):
    srv.readonly = True
    cid = confirm_id(call("project_create", ctx(), name="A"))
    out = call("project_create", ctx(text="yes", turn="t2"), confirm_id=cid)
    assert out.startswith("Not done:") and "read access" in out


# ── faces ───────────────────────────────────────────────────────────────────

def test_set_faces_add_shows_before_and_after_then_applies(srv):
    out = call("project_set_faces", ctx(), project="garden", add=["launch"])
    assert "faces event → launch, event" in out and srv.faces_put == []
    done = call("project_set_faces", ctx(text="sì yes", turn="t2"), confirm_id=confirm_id(out))
    assert srv.faces_put == [("personal:alice", PID, "alice", ["launch", "event"])]
    assert "2 document(s), 1 goal(s)" in done


def test_set_faces_no_change_and_missing_arguments(srv):
    assert "No change" in call("project_set_faces", ctx(), project="Garden", faces=["event"])
    assert "Say which faces" in call("project_set_faces", ctx(), project="Garden")


# ── lookup never crosses people or spaces ──────────────────────────────────

def test_unknown_project_and_other_peoples_projects_are_not_found(srv):
    out = call("project_set_faces", ctx(), project="Somebody else's thing", add=["code"])
    assert "No project" in out
    assert all(a[0] != "projects" or a[2] == "alice" for a in srv.asked)     # only ever asked as the caller


def test_two_matches_ask_which(srv):
    srv.projects.append({"id": "pr_2", "name": "Garden", "slug": "garden-2", "status": "active"})
    assert "Several projects" in call("project_move_chat", ctx(), project="Garden")


# ── move this chat ──────────────────────────────────────────────────────────

def test_move_chat_is_a_draft_and_then_files_this_conversation(srv, monkeypatch):
    seen = []

    async def folder(ctx_, sid, project):
        return "P", "folder1"

    async def patch(p, cid, folder_id):
        seen.append((cid, folder_id))
    monkeypatch.setattr(PT, "_chat_folder", folder)
    monkeypatch.setattr(PT, "_patch", patch)
    out = call("project_move_chat", ctx(), project=PID)
    assert "DRAFT" in out and seen == []
    done = call("project_move_chat", ctx(text="yes", turn="t2"), confirm_id=confirm_id(out))
    assert seen == [("c1", "folder1")] and "now in the project" in done


def test_move_chat_waits_for_the_running_answer(srv, monkeypatch):
    calls = []

    async def folder(ctx_, sid, project):
        return "P", "folder1"

    async def patch(p, cid, folder_id):
        calls.append(cid)
        if len(calls) == 1:
            raise ApiError(409, "history.turn_running", "still answering")
    monkeypatch.setattr(PT, "_chat_folder", folder)
    monkeypatch.setattr(PT, "_patch", patch)
    monkeypatch.setattr(PT, "WAIT_TURN_S", 0.0)

    async def go():
        c = ctx(text="yes", turn="t2")
        out = await REGISTRY["project_move_chat"].handler(ctx(), {"project": PID})
        done = await REGISTRY["project_move_chat"].handler(c, {"confirm_id": confirm_id(out)})
        await asyncio.gather(*c.background)
        return done
    done = run(go())
    assert "as soon as this answer ends" in done and len(calls) == 2


def test_move_chat_needs_a_saved_conversation(srv):
    assert "not saved" in call("project_move_chat", ctx(cid=""), project=PID)


# ── link ────────────────────────────────────────────────────────────────────

def test_link_validates_then_drafts_then_writes(srv):
    assert "kind must be one of" in call("project_link", ctx(), project="garden", kind="contacts", ref="x")
    assert "role applies to repo" in call("project_link", ctx(), project="garden", kind="calendar", ref="x", role="primary")
    out = call("project_link", ctx(), project="garden", kind="nextcloud_folder", ref="/Home/Garden")
    assert "DRAFT" in out and srv.links == []
    call("project_link", ctx(text="yes", turn="t2"), confirm_id=confirm_id(out))
    assert srv.links == [("personal:alice", PID, "alice", {"kind": "nextcloud_folder", "ref": "/Home/Garden"})]


def test_a_work_space_chat_only_reaches_its_own_space(srv):
    import dataclasses
    c = ctx()
    sp = type("S", (), {"id": "ws_one", "name": "One", "selected": False})()
    c.principal = dataclasses.replace(c.principal, space=sp, speaker="alice")
    assert [s["id"] for s in run(PT._reach(c))] == ["ws_one"]


# ── the real chat-history routes (no fakes below the brain client) ──────────

def test_filing_this_chat_in_a_personal_project_uses_the_real_history_routes(fake, monkeypatch):
    from assist import project_spaces
    from assist.history import service as hsvc
    monkeypatch.setenv("SPACES_ENABLED", "1")
    PT.DRAFTS.clear()
    Server().install(monkeypatch)
    st = hsvc.store()
    st.execute("DELETE FROM conversations")
    st.execute("DELETE FROM projects")
    conv = st.create_conversation("alice", "chat", title="plan", project_id=None)

    async def space_of(uid, pid):
        return f"personal:{uid}"
    monkeypatch.setattr(project_spaces, "space_of", space_of)
    c = ctx(cid=conv["id"])
    out = call("project_move_chat", c, project=PID)
    msg = call("project_move_chat", ctx(text="yes", turn="t2", cid=conv["id"]), confirm_id=confirm_id(out))
    assert "now in the project" in msg
    folder = st.project_for_brain("alice", PID)
    assert folder is not None and folder["owner"] == "alice"
    assert st.get_conversation(conv["id"])["project_id"] == folder["id"]
    # a second chat reuses the same folder: no duplicate
    conv2 = st.create_conversation("alice", "chat", title="again", project_id=None)
    out = call("project_move_chat", ctx(cid=conv2["id"]), project=PID)
    call("project_move_chat", ctx(text="yes", turn="t2", cid=conv2["id"]), confirm_id=confirm_id(out))
    assert st.get_conversation(conv2["id"])["project_id"] == folder["id"]
    assert len([r for r in st.list_projects(["alice"], None) if r.get("brain_project_id") == PID]) == 1
