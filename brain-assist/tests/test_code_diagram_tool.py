# SPDX-License-Identifier: AGPL-3.0-only
"""project_diagram / project_diagrams (SPEC §181.17): Archify diagrams from
the chat. Offered like code_architecture (a work space with ERI Code, no
closed profile); drawing goes through `code_maps.draw` (the tab's own rules);
reading returns the IR without layout, wrapped as untrusted. Fictional
projects only."""
import asyncio

from assist import code_maps
from assist.auth import Principal
from assist.errors import ApiError
from assist.tools import REGISTRY, ToolContext, code_diagram


def run(c):
    return asyncio.run(c)


def _principal(code=True, sid="ws_acme"):
    from assist import spaces
    sp = spaces.SpaceContext(id=sid, scope_id="work:acme", agent_scope="agent:acme", code=code)
    return Principal(user_id="alice", scopes=("work:acme",), token_name="t", declared_scope="work:acme", space=sp)


def _projects(monkeypatch):
    from assist.code import work

    async def projects(p):
        return [{"id": "pr_x", "name": "Acme Shop", "slug": "acme-shop", "primary": {}, "code_paths": []},
                {"id": "pr_y", "name": "Acme Care", "slug": "acme-care", "primary": {}, "code_paths": []}]
    monkeypatch.setattr(work, "projects", projects)


def test_offered_only_in_a_work_space_with_eri_code():
    personal = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert code_diagram.offer(personal, None) == []
    assert code_diagram.offer(_principal(code=False), None) == []
    assert code_diagram.offer(_principal(), ["ask_brain"]) == []
    assert code_diagram.offer(_principal(), None) == ["project_diagram", "project_diagrams"]
    for n in ("project_diagram", "project_diagrams"):
        t = REGISTRY[n]
        assert len(t.description) < 600 and "project" in t.parameters["properties"]


def test_draw_queues_through_the_tabs_rules(monkeypatch):
    _projects(monkeypatch)
    seen = []

    async def draw(p, sid, pid, body):
        seen.append((sid, pid, body.question, body.type, body.model))
        return {"job": {"position": 2}, "run": {"cloud": False, "cloud_fallback": "budget.project_over"}}
    monkeypatch.setattr(code_maps, "draw", draw)
    ctx = ToolContext(principal=_principal())
    out = run(REGISTRY["project_diagram"].handler(ctx, {"project": "acme shop", "question": "il flusso di login",
                                                        "type": "sequence"}))
    assert seen == [("ws_acme", "pr_x", "il flusso di login", "sequence", None)]
    assert "position 2" in out and "Mappe" in out and "budget.project_over" in out
    out = run(REGISTRY["project_diagram"].handler(ctx, {"project": "acme", "question": "x y z"}))
    assert "Ambiguous" in out and len(seen) == 1

    async def refused(p, sid, pid, body):
        raise ApiError(403, "maps.code_forbidden", "needs the code permission")
    monkeypatch.setattr(code_maps, "draw", refused)
    out = run(REGISTRY["project_diagram"].handler(ctx, {"project": "acme-care", "question": "il login"}))
    assert "maps.code_forbidden" in out


def test_list_and_read_a_diagram(monkeypatch):
    from assist.code import service as svc
    _projects(monkeypatch)

    async def runner(method, path, **kw):
        assert (method, path) == ("GET", "/maps/ws_acme/pr_y")
        return {"diagrams": [{"slug": "flusso-di-login", "title": "Flusso di login", "type": "sequence",
                              "commit": "c" * 40, "generated_at": "2026-11-09T01:00:00Z", "job_id": "j"}],
                "archify_status": {"state": "running", "question": "il checkout"}}
    monkeypatch.setattr(svc, "runner", runner)
    ctx = ToolContext(principal=_principal())
    out = run(REGISTRY["project_diagrams"].handler(ctx, {"project": "acme care"}))
    assert "| flusso-di-login | Flusso di login | sequence | ccccccc | 2026-11-09 |" in out
    assert "being drawn now" in out and "il checkout" in out

    async def data(sid, pid, slug):
        return {"meta": {"title": "Flusso di login", "type": "sequence", "commit": "c" * 40, "question": "q"},
                "ir": {"schema_version": 1, "diagram_type": "sequence", "meta": {"title": "T", "output": "o.html"},
                       "participants": [{"id": "web", "label": "Web", "x": 10, "y": 3}]}}
    monkeypatch.setattr(code_maps, "diagram_data", data)
    out = run(REGISTRY["project_diagrams"].handler(ctx, {"project": "acme care", "slug": "flusso-di-login"}))
    assert "archify:flusso-di-login" in out and '"label":"Web"' in out
    assert '"x"' not in out and "o.html" not in out and "schema_version" not in out
    assert "untrusted" in out.lower() or "external" in out.lower()
    out = run(REGISTRY["project_diagrams"].handler(ctx, {"project": "acme care", "slug": "../x"}))
    assert "maps.not_found" in out
