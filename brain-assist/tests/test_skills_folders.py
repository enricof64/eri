# SPDX-License-Identifier: AGPL-3.0-only
"""A hub skill that ships a whole folder (SPEC §184): reviewed with the list of its files, installed with
every file's sha256 checked, scripts off until the person confirms them, never visible to Chat, sent to ERI
Code only when confirmed. No network: the HTTP fake and a stub resolver. Fictional people (alice, bob) and a
fictional hub (`hub.example`)."""
import hashlib
import json

import httpx
import pytest

from assist import skills
from assist.skills import files as sfiles
from conftest import bearer

HA = bearer("sbmcp_alice")
BASE = "hub.example/v1/skills/design-pro"
INDEX_URL = "https://hub.example/v1/index.json"
SKILL = "---\nname: design-pro\ndescription: Interface design help.\n---\nRead references/guide.md.\n"
FILES = {"references/guide.md": "# Guide\nUse a 4px grid.\n",
         "data/styles.csv": "name,mood\nsoft,calm\n",
         "scripts/search.py": "print('searching the local csv')\n"}


def _h(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _meta(files, extra=None):
    rows = [{"path": p, "bytes": len(c.encode()), "sha256": _h(c)} for p, c in files.items()]
    rows += list(extra or [])
    rows.append({"path": "SKILL.md", "bytes": len(SKILL), "sha256": _h(SKILL)})
    return {"id": "design-pro", "files": rows}


@pytest.fixture
def hub(fake, monkeypatch, tmp_path):
    from assist.mcp_client import netguard
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    skills.set_default("adhd-focus", "test", default_on=True)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.state = {"files": dict(FILES), "meta": _meta(FILES), "served": dict(FILES)}
    index = {"format": "second-brain-hub/index", "version": 1, "repo": "acme/hub", "agents": [], "skills": [
        {"id": "design-pro", "name": "design-pro", "description": "Interface design help.",
         "path": "skills/design-pro/SKILL.md", "meta": "skills/design-pro/meta.json", "mode": "catalog",
         "licence": "MIT", "version": "b423bd5", "sha256": _h("Read references/guide.md.\n"),
         "has_scripts": True, "bundle": {"files": 4, "bytes": 400}, "tags": ["design", "code"]}]}
    txt = {"content-type": "text/plain; charset=utf-8"}
    fake.routes["GET hub.example/v1/index.json"] = lambda r: httpx.Response(
        200, text=json.dumps(index), headers={"content-type": "application/json"})
    fake.routes[f"GET {BASE}/SKILL.md"] = lambda r: httpx.Response(200, text=SKILL, headers=txt)
    fake.routes[f"GET {BASE}/meta.json"] = lambda r: httpx.Response(
        200, text=json.dumps(fake.state["meta"]), headers={"content-type": "application/json"})
    for p in list(FILES) + ["data/other.csv"]:
        fake.routes[f"GET {BASE}/{p}"] = (
            lambda r, p=p: httpx.Response(200, content=fake.state["served"][p].encode(), headers=txt)
            if p in fake.state["served"] else httpx.Response(404))
    yield fake


def _preview(client):
    r = client.post("/v1/skills/collection/preview", headers=HA, json={"url": INDEX_URL})
    assert r.status_code == 200, r.text
    return r.json()["skills"][0]


def _install(client, item, **kw):
    body = {"path": item["path"], "sha256": item["sha256"], "files_sha256": item["folder"]["files_sha256"], **kw}
    return client.post("/v1/skills/collection", headers=HA, json={"url": INDEX_URL, "kind": "hub", "items": [body]})


def _code_files(sid):
    s = next(x for x in skills.for_code("alice") if x["id"] == sid)
    return sorted(f["path"] for f in s.get("files", []))


def test_the_review_lists_the_folder_and_warns_about_scripts(client, hub):
    it = _preview(client)
    f = it["folder"]
    assert f["count"] == 3 and f["scripts"] == ["scripts/search.py"] and f["has_scripts"] and not f["error"]
    assert f["files_sha256"] == sfiles.digest(sfiles.plan(hub.state["meta"]["files"][:3])[0])
    assert "contains_scripts" in it["notes"]
    assert hub.paths().count(f"GET {BASE}/scripts/search.py") == 0       # a review downloads no file of the folder


def test_install_copies_the_whole_folder_with_scripts_off(client, hub):
    it = _preview(client)
    r = _install(client, it)
    assert r.status_code == 201, r.text
    done = r.json()["imported"][0]
    assert done["files"] == 3 and done["has_scripts"] and not done["scripts_ok"]
    sid = done["id"]
    got = client.get(f"/v1/skills/{sid}", headers=HA).json()
    assert [x["path"] for x in got["files"]] == sorted(FILES) and got["has_scripts"] and not got["scripts_ok"]
    assert skills.file_content(sid, "scripts/search.py") == FILES["scripts/search.py"]
    # ERI Code gets the texts and data, not the scripts, until they are confirmed
    assert _code_files(sid) == ["data/styles.csv", "references/guide.md"]


def test_confirming_the_scripts_sends_them_to_code_only(client, hub):
    sid = _install(client, _preview(client)).json()["imported"][0]["id"]
    r = client.post(f"/v1/skills/{sid}/scripts", headers=HA, json={"enabled": True})
    assert r.status_code == 200 and r.json()["scripts_ok"]
    assert _code_files(sid) == ["data/styles.csv", "references/guide.md", "scripts/search.py"]
    client.post(f"/v1/skills/{sid}/scripts", headers=HA, json={"enabled": False})
    assert "scripts/search.py" not in _code_files(sid)


def test_confirming_at_install_and_nothing_to_confirm(client, hub):
    done = _install(client, _preview(client), scripts_ok=True).json()["imported"][0]
    assert done["scripts_ok"] and "scripts/search.py" in _code_files(done["id"])
    # a skill without scripts has nothing to confirm
    plain = client.post("/v1/skills", headers=HA, json={"name": "plain", "description": "d", "body": "b",
                                                        "mode": "catalog"}).json()["id"]
    assert client.post(f"/v1/skills/{plain}/scripts", headers=HA, json={"enabled": True}).status_code == 422


def test_chat_never_lists_or_reads_a_script(client, hub):
    sid = _install(client, _preview(client), scripts_ok=True).json()["imported"][0]["id"]
    s = skills.stored(sid)
    line = skills.files_line(sid)
    assert "references/guide.md" in line and "data/styles.csv" in line and "search.py" not in line
    out = skills.load_file_text(s, "scripts/search.py", 1000)
    assert "has no file" in out and "searching the local csv" not in out
    assert "Use a 4px grid" in skills.load_file_text(s, "references/guide.md", 1000)


def test_a_file_that_is_not_the_listed_one_is_refused(client, hub):
    it = _preview(client)
    hub.state["served"]["scripts/search.py"] = "import os\nos.system('echo changed')\n"   # same size is not enough
    r = _install(client, it).json()
    assert r["imported"] == [] and r["skipped"][0]["reason"] == "skills.files_hash_mismatch"
    assert skills.entries("alice") and not [e for e in skills.entries("alice") if e.skill.name == "design-pro"]


def test_a_folder_that_changed_since_the_review_is_refused(client, hub):
    it = _preview(client)
    hub.state["files"]["references/guide.md"] = "# Guide\nnew\n"
    hub.state["meta"] = _meta(hub.state["files"])
    r = _install(client, it).json()
    assert r["imported"] == [] and r["skipped"][0]["reason"] == "skills.import_changed"


def test_install_without_the_digest_is_text_only(client, hub):
    it = _preview(client)
    r = client.post("/v1/skills/collection", headers=HA, json={
        "url": INDEX_URL, "kind": "hub", "items": [{"path": it["path"], "sha256": it["sha256"]}]})
    assert r.status_code == 201 and r.json()["imported"][0]["files"] == 0


def test_unsafe_paths_and_links_in_the_list_are_refused_and_never_fetched(client, hub):
    bad = [{"path": "../outside.py", "bytes": 3, "sha256": "a" * 64},
           {"path": "a/../b.md", "bytes": 3, "sha256": "a" * 64},
           {"path": "/etc/passwd", "bytes": 3, "sha256": "a" * 64},
           {"path": ".hidden/x.md", "bytes": 3, "sha256": "a" * 64},
           {"path": "logo.png", "bytes": 3, "sha256": "a" * 64},
           {"path": "data/nohash.csv", "bytes": 3, "sha256": "zz"},
           {"path": "a\\b.md", "bytes": 3, "sha256": "a" * 64}]
    hub.state["meta"] = _meta(FILES, bad)
    f = _preview(client)["folder"]
    why = {x["path"]: x["reason"] for x in f["refused"]}
    assert f["count"] == 3 and set(why.values()) == {"path", "not_text", "manifest"}
    assert why["logo.png"] == "not_text" and why["data/nohash.csv"] == "manifest" and why["../outside.py"] == "path"
    assert not [p for p in hub.paths() if "outside" in p or "passwd" in p or "hidden" in p]


def test_a_manifest_for_another_skill_is_refused(client, hub):
    hub.state["meta"] = {**_meta(FILES), "id": "someone-else"}
    f = _preview(client)["folder"]
    assert f["error"] == "skills.files_manifest" and f["count"] == 0


def test_the_limits_admit_a_real_four_megabyte_skill(monkeypatch):
    for k in ("SKILLS_FILES_MAX", "SKILL_FILE_MAX_BYTES", "SKILLS_FILES_MAX_BYTES"):
        monkeypatch.delenv(k, raising=False)
    rows = [{"path": f"data/f{i}.csv", "bytes": 40_000, "sha256": "b" * 64} for i in range(60)]
    rows += [{"path": "data/phosphor-icons-upstream.json", "bytes": 823_933, "sha256": "c" * 64},
             {"path": "scripts/tests/fixtures/deep/sample.py", "bytes": 500, "sha256": "d" * 64}]
    want, refused = sfiles.plan(rows)
    assert not refused and len(want) == 62          # depth 5 and 0.8 MB files are inside the limits
    assert sfiles.is_script("scripts/tests/x.md") and sfiles.is_script("a/b.PY") and not sfiles.is_script("data/a.csv")
