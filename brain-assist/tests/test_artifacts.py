# SPDX-License-Identifier: AGPL-3.0-only
"""Artifacts (SPEC §18): tool, versions, limits, API, sandboxed render.

Fictional users only: `alice` and `bob` (separate tokens, no shared scope).
"""
import json

import pytest

from conftest import bearer

from assist import orchestrator
from assist.artifacts import render, spec, tool
from assist.artifacts.routes import sweep
from assist.artifacts.store import store

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")

PAGE = "<!doctype html><html><body><h1>Hi</h1><script>document.title='x'</script></body></html>"
CHART = {"kind": "line", "title": "Temperatures", "unit": "°C",
         "labels": ["Mon", "Tue", "Wed"], "series": [{"name": "Max", "values": [21, 23.5, 19]}]}


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    return fake


def art_turn(client, fake, args, text="make it", reply="Here it is.", h=A, **body):
    fake.llm_reply("", tool_calls=[("artifact", args)])
    fake.llm_reply(reply)
    r = client.post("/v1/assist", json={"text": text, **body}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def offered(fake, i=-1):
    return [t["function"]["name"] for t in fake.llm_requests[i].get("tools") or []]


# ── spec (pure) ─────────────────────────────────────────────────────────────

def test_validate_types_and_fences():
    assert spec.validate("markdown", "```markdown\n# T\n```") == "# T"
    assert spec.validate("code", "```py\nx=1\n```", "python").startswith("```")   # code kept
    with pytest.raises(spec.ArtifactInvalid):
        spec.normalise_type("pdf")
    assert spec.normalise_type("diagram") == "mermaid"
    with pytest.raises(spec.ArtifactInvalid):
        spec.validate("html", "   ")


def test_svg_must_be_svg_without_doctype():
    spec.validate("svg", '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>')
    for bad in ("<div/>", '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "b">]><svg></svg>',
                "<svg><rect/>"):
        with pytest.raises(spec.ArtifactInvalid):
            spec.validate("svg", bad)


def test_chart_spec_is_checked_and_normalised():
    out = json.loads(spec.validate("chart", json.dumps(CHART)))
    assert out["kind"] == "line" and out["series"][0]["values"] == [21.0, 23.5, 19.0]
    assert json.loads(spec.validate("chart", CHART))["title"] == "Temperatures"   # dict accepted
    bad = [{"kind": "radar", "series": [{"values": [1]}]},
           {"kind": "bar", "labels": ["a", "b"], "series": [{"values": [1]}]},
           {"kind": "line", "series": []},
           {"kind": "scatter", "series": [{"values": [1, 2]}]},
           {"kind": "pie", "labels": ["a"], "series": [{"values": [1]}, {"values": [2]}]},
           {"kind": "line", "series": [{"values": ["x"]}]}]
    for b in bad:
        with pytest.raises(spec.ArtifactInvalid):
            spec.validate("chart", json.dumps(b))
    with pytest.raises(spec.ArtifactInvalid):
        spec.validate("chart", "{not json")


def test_size_cap(monkeypatch):
    monkeypatch.setenv("ARTIFACT_MAX_BYTES", "100")
    with pytest.raises(spec.ArtifactInvalid, match="too large"):
        spec.validate("markdown", "x" * 101)


def test_filename():
    assert spec.filename("Weekly report!", "markdown") == "weekly-report.md"
    assert spec.filename("Parser", "code", "python") == "parser.py"
    assert spec.filename("x", "code", "dockerfile") == "Dockerfile"
    assert spec.filename("", "html") == "artifact.html"


# ── the tool in a turn ──────────────────────────────────────────────────────

def test_create_returns_ref_records_it_and_lists_it(client, users):
    res = art_turn(client, users, {"action": "create", "type": "html", "title": "Demo", "content": PAGE})
    assert offered(users, 0)[-5:] == ["create_office_file", "send_file", "ask_user", "timer", "follow_up"]   # last, after the canonical tools
    assert users.llm_requests[0]["max_tokens"] >= 8000          # room for a whole page
    [ref] = res["artifacts"]
    assert ref["type"] == "html" and ref["version"] == 1 and ref["title"] == "Demo"
    cid = res["conversation_id"]
    assert ref["conversation_id"] == cid
    # the assistant message carries the ref (not the content)
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-1]["artifacts"] == [{"id": ref["id"], "version": 1, "type": "html", "title": "Demo"}]
    lst = client.get(f"/v1/history/conversations/{cid}/artifacts", headers=A).json()["artifacts"]
    assert len(lst) == 1 and lst[0]["versions"][0]["message_id"] == res["message_id"]
    got = client.get(f"/v1/artifacts/{ref['id']}", headers=A).json()
    assert got["content"] == PAGE and got["filename"] == "demo.html" and got["latest_version"] == 1
    # the session history keeps a compact call (content is small: kept as is)
    sess = orchestrator.SESSIONS[res["session_id"]]
    calls = [c for m in sess.history for c in (m.get("tool_calls") or [])]
    assert calls and json.loads(calls[0]["function"]["arguments"])["content"] == PAGE


def test_update_makes_versions_full_and_by_edit(client, users):
    res = art_turn(client, users, {"action": "create", "type": "markdown", "title": "Plan",
                                   "content": "# Plan\n\nstep one"})
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    r2 = art_turn(client, users, {"action": "update", "id": aid, "content": "# Plan\n\nstep two"},
                  conversation_id=cid)
    assert r2["artifacts"][0]["version"] == 2
    # no id: the only artifact of the conversation; small edit by old/new text
    r3 = art_turn(client, users, {"action": "update", "old_text": "two", "new_text": "three",
                                  "title": "Plan v3"}, conversation_id=cid)
    assert r3["artifacts"][0] == {**r3["artifacts"][0], "version": 3, "title": "Plan v3"}
    assert client.get(f"/v1/artifacts/{aid}", headers=A).json()["content"].endswith("step three")
    v1 = client.get(f"/v1/artifacts/{aid}?version=1", headers=A).json()
    assert v1["content"].endswith("step one") and v1["version"] == 1 and len(v1["versions"]) == 3
    assert client.get(f"/v1/artifacts/{aid}?version=9", headers=A).status_code == 404


def test_invalid_call_goes_back_to_the_model(client, users):
    users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "chart",
                                                  "content": "{bad"})])
    users.llm_reply("Sorry.")
    res = client.post("/v1/assist", json={"text": "chart"}, headers=A).json()
    assert "artifacts" not in res
    tool_msg = [m for m in users.llm_requests[1]["messages"] if m["role"] == "tool"][0]
    assert "NOT saved" in tool_msg["content"] and "JSON" in tool_msg["content"]


def test_limits_per_conversation_and_versions(client, users, monkeypatch):
    monkeypatch.setenv("ARTIFACT_MAX_PER_CONVERSATION", "1")
    monkeypatch.setenv("ARTIFACT_MAX_VERSIONS", "2")
    res = art_turn(client, users, {"action": "create", "type": "code", "language": "python",
                                   "title": "a", "content": "print(1)"})
    cid, aid = res["conversation_id"], res["artifacts"][0]["id"]
    r = art_turn(client, users, {"action": "create", "type": "code", "title": "b", "content": "x"},
                 conversation_id=cid)
    assert "artifacts" not in r
    assert art_turn(client, users, {"action": "update", "id": aid, "content": "print(2)"},
                    conversation_id=cid)["artifacts"][0]["version"] == 2
    # SPEC §116: past the cap the oldest versions but v1 are pruned, never an error
    r3 = art_turn(client, users, {"action": "update", "id": aid, "content": "print(3)"},
                  conversation_id=cid)
    assert r3["artifacts"][0]["version"] == 3
    vs = client.get(f"/v1/artifacts/{aid}", headers=A).json()["versions"]
    assert [v["version"] for v in vs] == [1, 3]
    assert client.get(f"/v1/artifacts/{aid}?version=2", headers=A).status_code == 404


def test_large_content_is_left_out_of_session_history(client, users):
    big = "# Doc\n\n" + "word " * 3000
    res = art_turn(client, users, {"action": "create", "type": "markdown", "title": "Big", "content": big})
    sess = orchestrator.SESSIONS[res["session_id"]]
    assert not [m for m in sess.history if m.get("tool_calls") or m["role"] == "tool"]
    assert [m["role"] for m in sess.history] == ["user", "assistant"]
    assert client.get(f"/v1/artifacts/{res['artifacts'][0]['id']}", headers=A).json()["content"] == big
    # the next turn still knows it exists, from the artifact list in the user message
    users.llm_reply("ok")
    client.post("/v1/assist", json={"text": "shorter please", "session_id": res["session_id"],
                                    "conversation_id": res["conversation_id"]}, headers=A)
    last_user = [m for m in users.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert res["artifacts"][0]["id"] in last_user and "action=update" in last_user


def test_placeholder_content_is_refused(client, users):
    r = art_turn(client, users, {"action": "create", "type": "svg", "title": "x",
                                 "content": "[stored in the artifact: use action=read to see it]"})
    assert "artifacts" not in r
    tool_msg = [m for m in users.llm_requests[1]["messages"] if m["role"] == "tool"][0]
    assert "NOT saved" in tool_msg["content"]


def test_cannot_touch_another_conversations_artifact(client, users):
    a1 = art_turn(client, users, {"action": "create", "type": "markdown", "title": "one", "content": "1"})
    aid = a1["artifacts"][0]["id"]
    cid2 = client.post("/v1/history/conversations", json={}, headers=A).json()["id"]
    r = art_turn(client, users, {"action": "update", "id": aid, "content": "changed"},
                 conversation_id=cid2)
    assert "artifacts" not in r
    assert client.get(f"/v1/artifacts/{aid}", headers=A).json()["content"] == "1"
    tool_msg = [m for m in users.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "not found in this conversation" in tool_msg["content"]


# ── who gets the tool ───────────────────────────────────────────────────────

def test_offered_to_chat_clients_only(client, users, monkeypatch):
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello", "client": "quick"}, headers=A)
    assert "artifact" not in offered(users)
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello", "client": "chat"}, headers=A)
    assert offered(users)[-5:] == ["create_office_file", "send_file", "ask_user", "timer",
                                  "follow_up"]
    monkeypatch.setenv("ARTIFACT_CLIENTS", "")
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello", "client": "chat"}, headers=A)
    assert "artifact" not in offered(users)


def test_ws_event_then_done(client, users):
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "client": "chat"})
        assert ws.receive_json()["type"] == "ready"
        users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "chart",
                                                      "title": "Temps", "content": json.dumps(CHART)})])
        users.llm_reply("Done: the chart is in the panel.")
        ws.send_json({"type": "text", "turn_id": "t1", "text": "chart of the week"})
        seen = []
        while (m := ws.receive_json())["type"] != "done":
            seen.append(m)
        ev = [x for x in seen if x["type"] == "artifact"]
        assert len(ev) == 1 and ev[0]["turn_id"] == "t1"
        assert ev[0]["artifact"]["type"] == "chart" and ev[0]["artifact"]["version"] == 1
        assert m["artifacts"] == [ev[0]["artifact"]]
        # the event comes before the final text
        assert seen.index(ev[0]) < max(i for i, x in enumerate(seen) if x["type"] == "text_done")
    assert "artifact" in offered(users, -1)


def test_assist_ws_without_client_has_no_artifacts(client, users):
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False})
        ws.receive_json()
        users.llm_reply("hi")
        ws.send_json({"type": "text", "turn_id": "t1", "text": "hello"})
        while ws.receive_json()["type"] != "done":
            pass
    assert "artifact" not in offered(users)


# ── API: visibility, download, render ───────────────────────────────────────

def test_isolation_between_users(client, users):
    res = art_turn(client, users, {"action": "create", "type": "markdown", "title": "Private",
                                   "content": "secret plan"})
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    for path in (f"/v1/artifacts/{aid}", f"/v1/artifacts/{aid}/download", f"/v1/artifacts/{aid}/render",
                 f"/v1/history/conversations/{cid}/artifacts"):
        r = client.get(path, headers=B)
        assert r.status_code == 404, path
        assert "secret" not in r.text
    assert client.get(f"/v1/artifacts/{aid}").status_code == 401


def test_download_is_an_attachment(client, users):
    res = art_turn(client, users, {"action": "create", "type": "html", "title": "Página demo",
                                   "content": PAGE})
    r = client.get(f"/v1/artifacts/{res['artifacts'][0]['id']}/download?version=1", headers=A)
    assert r.status_code == 200 and r.content == PAGE.encode()
    # SPEC §867: RFC 6266: an ASCII fallback (accents folded) AND the UTF-8 form
    assert r.headers["content-disposition"] == "attachment; filename=\"pagina-demo.html\"; filename*=UTF-8''p%C3%A1gina-demo.html"
    assert r.headers["content-security-policy"].startswith("sandbox")
    assert r.headers["x-content-type-options"] == "nosniff"
    # SPEC §116: the latest number may still be amended by its turn: not cached
    assert r.headers["cache-control"] == "no-store"
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    art_turn(client, users, {"action": "update", "id": aid, "content": PAGE + "<!-- 2 -->"},
             conversation_id=cid)
    r = client.get(f"/v1/artifacts/{aid}/download?version=1", headers=A)
    assert "immutable" in r.headers["cache-control"]


def _render(client, aid, **q):
    r = client.get(f"/v1/artifacts/{aid}/render", params=q, headers=A)
    assert r.status_code == 200, r.text
    return r


def test_render_html_is_sandboxed_and_offline(client, users):
    res = art_turn(client, users, {"action": "create", "type": "html", "title": "Demo", "content": PAGE})
    r = _render(client, res["artifacts"][0]["id"], version=1)
    c = r.headers["content-security-policy"]
    assert c.startswith("sandbox allow-scripts;") and "allow-same-origin" not in c
    for d in ("default-src 'none'", "connect-src 'none'", "form-action 'none'", "base-uri 'none'",
              "frame-ancestors 'self'", "script-src 'unsafe-inline'"):
        assert d in c
    assert "http" not in c                                       # no allowlisted host at all
    assert r.text.startswith('<meta http-equiv="Content-Security-Policy"') and PAGE in r.text
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in r.headers["permissions-policy"]


def test_render_libraries_run_with_a_nonce_only(client, users):
    res = art_turn(client, users, {"action": "create", "type": "mermaid", "title": "Flow",
                                   "content": "graph TD\n A[Start] --> B{Ok?}\n B --> C[End]</script><b>"})
    aid = res["artifacts"][0]["id"]
    r = client.get(f"/v1/artifacts/{aid}/render", params={"version": 1, "theme": "dark"},
                   headers={**A, "Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip"           # ~2.8 MB of mermaid
    c = r.headers["content-security-policy"]
    assert "'unsafe-inline'" not in c.split("style-src")[0] and "'nonce-" in c
    nonce = c.split("'nonce-")[1].split("'")[0]
    body = r.text
    assert body.count(f'nonce="{nonce}"') == 2 and 'data-theme="dark"' in body
    assert "</script><b>" not in body                           # data cannot close the script
    assert "securityLevel:'strict'" in body
    # every response gets a fresh nonce
    assert _render(client, aid).headers["content-security-policy"] != c


def test_render_svg_is_an_image(client, users):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script></svg>'
    res = art_turn(client, users, {"action": "create", "type": "svg", "title": "Dot", "content": svg})
    body = _render(client, res["artifacts"][0]["id"]).text
    assert 'src="data:image/svg+xml;base64,' in body and "<script>alert" not in body


def test_render_code_and_markdown_escape(client, users):
    res = art_turn(client, users, {"action": "create", "type": "code", "language": "html",
                                   "title": "snippet", "content": "<img src=x onerror=alert(1)>"})
    body = _render(client, res["artifacts"][0]["id"]).text
    assert "&lt;img src=x onerror=alert(1)&gt;" in body and "<img src=x" not in body
    doc, nonce = render.document({"type": "markdown", "title": "t"},
                                 {"type": "markdown", "title": "t", "content": "<b>x</b>"})
    assert "\\u003cb\\u003e" in doc and "<b>x</b>" not in doc
    assert "marked.use({renderer:{html:" in doc                 # raw HTML shown as text


def test_render_chart(client, users):
    res = art_turn(client, users, {"action": "create", "type": "chart", "title": "T",
                                   "content": json.dumps(CHART)})
    body = _render(client, res["artifacts"][0]["id"]).text
    assert 'id="artifact-data"' in body and "Temperatures" in body and "createElementNS" in body


def test_deleting_the_conversation_deletes_its_artifacts(client, users):
    """SPEC §74: the trash hides them (a restore brings them back); deleting
    the chat forever deletes them, and so does the sweep after the purge."""
    res = art_turn(client, users, {"action": "create", "type": "markdown", "title": "x", "content": "y"})
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code == 200
    assert client.get(f"/v1/artifacts/{aid}", headers=A).status_code == 404
    sweep()
    assert store().get(aid) is not None                     # kept while in the trash
    assert client.post(f"/v1/history/trash/{cid}/restore", headers=A).status_code == 200
    assert client.get(f"/v1/artifacts/{aid}", headers=A).status_code == 200
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code == 200
    assert client.delete(f"/v1/history/trash/{cid}", headers=A).status_code == 200
    assert store().get(aid) is None
    assert client.get(f"/v1/artifacts/{aid}", headers=A).status_code == 404


def test_compact_history_unit():
    small = {"id": "c1", "type": "function", "function": {"name": "artifact",
             "arguments": json.dumps({"action": "create", "content": "z" * 10})}}
    big = {"id": "c2", "type": "function", "function": {"name": "artifact",
           "arguments": json.dumps({"action": "create", "content": "z" * 9000})}}
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [small, big]},
            {"role": "tool", "tool_call_id": "c1", "content": "ok1"},
            {"role": "tool", "tool_call_id": "c2", "content": "ok2"},
            {"role": "assistant", "content": "done"}]
    out = tool.compact_history(msgs)
    assert [c["id"] for c in out[1]["tool_calls"]] == ["c1"]
    assert [m.get("tool_call_id") for m in out if m["role"] == "tool"] == ["c1"]


def test_every_agent_may_use_artifacts():
    from assist.agents import service as agents
    a = agents.AgentTurn("ag1", "Cook", tools=["web_search"])
    none = agents.AgentTurn("ag2", "Quiet", tools=[])
    assert a.allows("artifact") and none.allows("artifact") and not none.allows("web_search")
    block = agents.turn_block(none, ["web_search", "artifact"])
    assert "This agent has no tools" in block and "artifact stays available" in block
    assert agents.ALWAYS == {"artifact", "convert_file", "create_office_file", "ask_user", "load_skill", "timer",
                             "follow_up", "piano_lavoro", "mostra_ui",
                             "save_skill", "python"}   # SPEC §18, §81, §22, §42, §33, §48, §159, §158


def test_mermaid_bridge_requires_pan():
    """Bridge only has effect when pan=True and bridge=True. Pan without bridge
    should work as before (existing test). Bridge without pan adds nothing."""
    mmd = "flowchart LR\n  a --> b\n"
    art, ver = {"type": "mermaid", "title": "x"}, {"type": "mermaid", "content": mmd}

    # With pan=True, bridge=True: bridge code included
    doc_bridge, nonce = render.document(art, ver, pan=True, bridge=True)
    assert "arch/1" in doc_bridge
    assert "function arch(" in doc_bridge
    assert "arch(r);" in doc_bridge
    assert doc_bridge.count(f'nonce="{nonce}"') >= 3  # mermaid, pan, arch scripts
    # Every <script> has nonce
    import re
    scripts = re.findall(r'<script[^>]*>', doc_bridge)
    for script in scripts:
        assert f'nonce="{nonce}"' in script or 'type="application/json"' in script

    # With pan=True, bridge=False: bridge code not included
    doc_no_bridge, nonce2 = render.document(art, ver, pan=True, bridge=False)
    assert "arch/1" not in doc_no_bridge
    assert "function arch(" not in doc_no_bridge
    assert "arch(r);" not in doc_no_bridge
    # Replace nonce to compare structure (both have nonce, so they should be identical except for nonce)
    doc_bridge_normalized = re.sub(f'nonce="{nonce}"', 'nonce="NONCE"', doc_bridge)
    doc_no_bridge_normalized = re.sub(f'nonce="{nonce2}"', 'nonce="NONCE"', doc_no_bridge)
    # The bridge version should have more content (ARCH_CSS and ARCH_JS)
    assert len(doc_bridge_normalized) > len(doc_no_bridge_normalized)

    # With pan=False, bridge=True: bridge code not included (bridge requires pan)
    doc_no_pan, _ = render.document(art, ver, pan=False, bridge=True)
    assert "arch/1" not in doc_no_pan
    assert "function arch(" not in doc_no_pan
    assert "pz(" not in doc_no_pan  # Also no pan code


def test_list_can_be_filtered_by_project(client, users):
    pr = client.post("/v1/history/projects", json={"name": "Trip"}, headers=A).json()
    conv = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A).json()
    art_turn(client, users, {"action": "create", "type": "html", "title": "In project", "content": PAGE},
             conversation_id=conv["id"])
    art_turn(client, users, {"action": "create", "type": "html", "title": "Elsewhere", "content": PAGE})
    everything = client.get("/v1/artifacts", headers=A).json()["results"]
    assert {a["title"] for a in everything} == {"In project", "Elsewhere"}
    only = client.get(f"/v1/artifacts?project_id={pr['id']}", headers=A).json()["results"]
    assert [a["title"] for a in only] == ["In project"]
    assert only[0]["conversation_title"] is not None
    assert client.get("/v1/artifacts?project_id=nope", headers=A).json()["results"] == []
