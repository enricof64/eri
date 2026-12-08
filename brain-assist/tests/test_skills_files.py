# SPDX-License-Identifier: AGPL-3.0-only
"""Files a skill bundles (SPEC §184): fetched with a GitHub skill folder as
text data, reviewed, stored, listed, read by ERI on request, sent to ERI Code.
No network: the HTTP fake and a stub resolver. Fictional people (alice =
administrator, bob) and a fictional repository laid out like a real one
(`skills/<name>/SKILL.md` + references next to it)."""
import io
import zipfile

import httpx
import pytest

from assist import skills
from assist.skills import files as sfiles
from conftest import bearer

HA, HB = bearer("sbmcp_alice"), bearer("sbmcp_bob")
API, RAW = "api.github.com", "raw.githubusercontent.com"
SHA = "b" * 40
URL = "https://github.com/acme/audit-skill"
SKILL = ("---\nname: audit\ndescription: Security review of a codebase.\n---\n# Audit\n"
         "Read HUNTING.md, then validate with validate.cjs and report-schema.json.\n")
FILES = {"HUNTING.md": "# Hunting\nLook for trust boundaries.\n", "report-schema.json": '{"type": "object"}\n',
         "validate.cjs": "const fs = require('fs');\nconsole.log('ok');\n", "refs/notes.md": "notes\n",
         "nul.txt": "a\x00b"}
TREE = [{"path": "SKILL.md", "type": "blob", "size": 100}, {"path": "refs", "type": "tree"},
        {"path": "logo.png", "type": "blob", "size": 10}, {"path": "link.md", "type": "blob", "mode": "120000"},
        {"path": "big.md", "type": "blob", "size": 1100 * 1024}, {"path": ".github/ci.yml", "type": "blob"},
        {"path": "vendor", "type": "commit"}]


@pytest.fixture
def repo(fake, monkeypatch, tmp_path):
    from assist.mcp_client import netguard
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    skills.set_default("adhd-focus", "test", default_on=True)   # an install that made the style its default (SPEC §831)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.state = {"files": dict(FILES), "skill": SKILL}
    txt = {"content-type": "text/plain; charset=utf-8"}
    fake.routes[f"GET {API}/repos/acme/audit-skill/commits/HEAD"] = lambda r: httpx.Response(200, text=SHA, headers=txt)
    fake.routes[f"GET {API}/repos/acme/audit-skill/git/trees/{SHA}"] = lambda r: httpx.Response(200, json={"tree": [
        {"path": "skills", "type": "tree"}, {"path": "README.md", "type": "blob"}, {"path": "LICENSE", "type": "blob"}]})

    def skills_tree(r):
        if r.url.params.get("recursive") == "1":
            return httpx.Response(200, json={"truncated": False, "tree": [
                {"path": "audit/SKILL.md", "type": "blob"}, {"path": "audit/HUNTING.md", "type": "blob"}]})
        return httpx.Response(200, json={"tree": [{"path": "audit", "type": "tree"}]})
    fake.routes[f"GET {API}/repos/acme/audit-skill/git/trees/{SHA}:skills"] = skills_tree

    def folder_tree(r):
        listed = [{"path": p, "type": "blob", "size": len(c.encode())} for p, c in fake.state["files"].items()]
        return httpx.Response(200, json={"truncated": False, "tree": TREE + listed})
    fake.routes[f"GET {API}/repos/acme/audit-skill/git/trees/{SHA}:skills/audit"] = folder_tree
    fake.routes[f"GET {RAW}/acme/audit-skill/HEAD/skills/audit/SKILL.md"] = lambda r: httpx.Response(
        200, text=fake.state["skill"], headers=txt)
    fake.routes[f"GET {RAW}/acme/audit-skill/HEAD/LICENSE"] = lambda r: httpx.Response(
        200, text="MIT License\n", headers=txt)
    for p in list(FILES) + ["logo.png", "link.md", "big.md", "added.md"]:
        fake.routes[f"GET {RAW}/acme/audit-skill/{SHA}/skills/audit/{p}"] = (
            lambda r, p=p: httpx.Response(200, content=fake.state["files"][p].encode(), headers=txt)
            if p in fake.state["files"] else httpx.Response(404))
    yield fake


def _preview(client, h=HA, url=URL):
    r = client.post("/v1/skills/import/preview", headers=h, json={"url": url})
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, pv, h=HA, **kw):
    body = {"url": URL, "sha256": pv["sha256"], "files_sha256": pv["files_sha256"], "enabled": True,
            "target": "both", **kw}
    return client.post("/v1/skills/import", headers=h, json=body)


def test_preview_finds_the_one_skill_and_its_files(client, repo):
    pv = _preview(client)
    # the repository root has no SKILL.md: its one skill is found under skills/
    assert pv["source_url"] == f"https://{RAW}/acme/audit-skill/HEAD/skills/audit/SKILL.md"
    assert pv["name"] == "audit" and pv["licence"] == "MIT License"
    assert [f["path"] for f in pv["files"]] == ["HUNTING.md", "refs/notes.md", "report-schema.json", "validate.cjs"]
    assert pv["files"][0]["content"].startswith("# Hunting") and pv["files_commit"] == SHA
    assert pv["files_sha256"] == sfiles.digest(pv["files"]) and pv["files_bytes"] > 0
    why = {s["path"]: s["reason"] for s in pv["files_skipped"]}
    assert why == {"logo.png": "not_text", "link.md": "symlink", "big.md": "too_large", "vendor": "submodule",
                   "nul.txt": "binary"}
    assert {"files_bundled", "files_skipped"} <= set(pv["notes"]) and "scripts_ignored" not in pv["notes"]
    # never downloaded: the image, the link, the big file, hidden files
    asked = repo.paths()
    for p in ("logo.png", "link.md", "big.md", ".github/ci.yml"):
        assert f"GET {RAW}/acme/audit-skill/{SHA}/skills/audit/{p}" not in asked
    # nothing stored by a preview
    assert all(s["origin"] == "builtin" for s in client.get("/v1/skills", headers=HA).json()["skills"])


def test_import_stores_reviewed_files_and_shows_them(client, repo):
    pv = _preview(client)
    r = _import(client, pv)
    assert r.status_code == 201, r.text
    s = r.json()
    assert [f["path"] for f in s["files"]] == [f["path"] for f in pv["files"]]
    assert s["files_sha256"] == pv["files_sha256"] and "content" not in s["files"][0]
    got = client.get(f"/v1/skills/{s['id']}/file", headers=HA, params={"path": "validate.cjs"})
    assert got.status_code == 200 and got.json()["content"] == FILES["validate.cjs"]
    for bad in ("../SKILL.md", "/etc/passwd", "SKILL.md", "missing.md", ".github/ci.yml"):
        assert client.get(f"/v1/skills/{s['id']}/file", headers=HA, params={"path": bad}).status_code == 404
    # another person sees neither the skill nor its files
    assert client.get(f"/v1/skills/{s['id']}/file", headers=HB, params={"path": "HUNTING.md"}).status_code == 404
    # export: the files next to SKILL.md
    z = zipfile.ZipFile(io.BytesIO(client.get("/v1/skills/export", headers=HA).content))
    assert f"{s['id']}/HUNTING.md" in z.namelist() and f"{s['id']}/refs/notes.md" in z.namelist()
    # delete: the files go too
    assert client.delete(f"/v1/skills/{s['id']}", headers=HA).status_code == 204
    assert skills.files_meta(s["id"]) == []


def test_import_text_only_or_refused_when_files_changed(client, repo):
    pv = _preview(client)
    plain = _import(client, pv, files_sha256=None)
    assert plain.status_code == 201 and plain.json()["files"] == []
    repo.state["files"]["HUNTING.md"] = "# Hunting\nchanged after the review\n"
    r = _import(client, pv)
    assert r.status_code == 409 and "skills.import_changed" in r.text


def test_chat_lists_files_and_reads_one_as_data(client, repo):
    sid = _import(client, _preview(client)).json()["id"]
    repo.llm_reply("", tool_calls=[("load_skill", {"id": sid})])
    repo.llm_reply("", tool_calls=[("load_skill", {"id": sid, "file": "HUNTING.md"})])
    repo.llm_reply("fatto")
    client.post("/v1/assist", headers=HA, json={"text": "usa la skill audit"})
    tools = [m["content"] for m in repo.llm_requests[-1]["messages"] if m.get("role") == "tool"]
    assert "Files bundled with this skill (3;" in tools[0] and "HUNTING.md, refs/notes.md" in tools[0]
    assert "validate.cjs" not in tools[0].split("Files bundled")[1]                # Chat never sees a script (§184)
    assert "Look for trust boundaries." in tools[1] and "<dati_esterni" in tools[1]
    assert tools[1].count("</dati_esterni>") == 1


def test_for_code_carries_the_files(client, repo):
    sid = _import(client, _preview(client), target="code").json()["id"]
    got = {x["id"]: x for x in skills.for_code("alice")}
    # SPEC §184: the script (validate.cjs) stays home until the owner confirms it
    assert [f["path"] for f in got[sid]["files"]] == ["HUNTING.md", "refs/notes.md", "report-schema.json"]
    assert "files" not in got["adhd-focus"]
    assert client.post(f"/v1/skills/{sid}/scripts", headers=HA, json={"enabled": True}).status_code == 200
    got = {x["id"]: x for x in skills.for_code("alice")}
    assert [f["path"] for f in got[sid]["files"]] == ["HUNTING.md", "refs/notes.md", "report-schema.json",
                                                     "validate.cjs"]


def test_update_from_source_sees_changed_files(client, repo):
    sid = _import(client, _preview(client)).json()["id"]
    chk = client.post(f"/v1/skills/{sid}/update", headers=HA, json={}).json()
    assert chk["changed"] is False and chk["files_changed"] is False
    repo.state["files"]["added.md"] = "new reference\n"
    chk = client.post(f"/v1/skills/{sid}/update", headers=HA, json={}).json()
    assert chk["changed"] is True and chk["files_changed"] is True
    r = client.post(f"/v1/skills/{sid}/update", headers=HA,
                    json={"apply": True, "sha256": chk["sha256"], "files_sha256": chk["files_sha256"]})
    assert r.status_code == 200, r.text
    assert "added.md" in [f["path"] for f in r.json()["files"]]


def test_store_enforces_limits_and_paths(client, repo, monkeypatch):
    sid = client.post("/v1/skills", headers=HA, json={"name": "x", "body": "y"}).json()["id"]
    monkeypatch.setenv("SKILLS_FILES_MAX", "2")
    monkeypatch.setenv("SKILLS_FILE_MAX_BYTES", "10")
    monkeypatch.setenv("SKILLS_FILES_MAX_BYTES", "15")
    refused = skills.set_files(sid, [
        {"path": "../escape.md", "content": "x"}, {"path": "/abs.md", "content": "x"},
        {"path": "a/../../b.md", "content": "x"}, {"path": ".env", "content": "x"},
        {"path": "a\\b.md", "content": "x"}, {"path": "SKILL.md", "content": "x"},
        {"path": "a.md", "content": "1234567"}, {"path": "b.md", "content": "12345678901"},
        {"path": "c.md", "content": "1234567890"}, {"path": "d.md", "content": "1"},
        {"path": "e.md", "content": "a\x00"}])
    assert [f["path"] for f in skills.files_meta(sid)] == ["a.md", "d.md"]
    why = {r["path"]: r["reason"] for r in refused}
    assert why["../escape.md"] == why["/abs.md"] == why["a/../../b.md"] == why[".env"] == "path"
    assert why["SKILL.md"] == "path" and why["b.md"] == "too_large" and why["c.md"] == "total"
    assert why["e.md"] == "binary"


def test_safe_path():
    for ok in ("a.md", "refs/a.md", "a/b/c/d.json", "LICENSE", "validate-findings.test.cjs"):
        assert sfiles.safe_path(ok) == ok
    for bad in ("", "/a", "a/", "../a", "a/../b", "./a", ".a", "a//b", "a/b/c/d/e/f", "node_modules/x.js",
                "skill.md", "a\\b", "x" * 201, None, 3):
        assert sfiles.safe_path(bad) is None, bad
    assert sfiles.is_text_name("x.cjs") and sfiles.is_text_name("LICENSE") and not sfiles.is_text_name("x.png")
    assert sfiles.digest([{"path": "b", "content": "1"}, {"path": "a", "content": "2"}]) == sfiles.digest(
        [{"path": "a", "content": "2"}, {"path": "b", "content": "1"}])
