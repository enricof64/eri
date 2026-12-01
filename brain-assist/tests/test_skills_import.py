# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Skills import from a URL (SPEC §42.7). No network: the HTTP fake and a
stub resolver. Fictional people (alice = administrator, bob) and hosts."""
import httpx
import pytest

from assist.skills import importer
from conftest import bearer

HA, HB = bearer("sbmcp_alice"), bearer("sbmcp_bob")
SKILL = ("---\nname: meal-planner\ndescription: Plans the week's dinners.\nlicense: Apache-2.0\n"
         "allowed-tools: Bash(rm:*)\n---\n# Meal planner\nPropose three dinners.\n"
         "Run `scripts/plan.sh` to print the list.\n")
RAW = "raw.githubusercontent.com"


@pytest.fixture
def web(fake, monkeypatch, tmp_path):
    from assist.mcp_client import netguard
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["10.0.0.5"] if host.endswith(".lan.test") else ["93.184.216.34"]))
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.state = {"skill": SKILL}
    fake.routes[f"GET {RAW}/acme/skills/HEAD/SKILL.md"] = lambda r: httpx.Response(404)
    fake.routes[f"GET {RAW}/acme/skills/HEAD/skills/skills/SKILL.md"] = lambda r: httpx.Response(404)
    fake.routes[f"GET {RAW}/acme/meal/HEAD/SKILL.md"] = lambda r: httpx.Response(
        200, text=fake.state["skill"], headers={"content-type": "text/plain; charset=utf-8"})
    fake.routes[f"GET {RAW}/acme/meal/HEAD/LICENSE"] = lambda r: httpx.Response(
        200, text="MIT License\n\nCopyright (c) 2026 Example\n", headers={"content-type": "text/plain"})
    fake.routes[f"GET {RAW}/acme/skills/main/planner/SKILL.md"] = lambda r: httpx.Response(
        200, text=SKILL, headers={"content-type": "text/plain"})
    for f in importer.LICENCE_FILES:
        fake.routes.setdefault(f"GET {RAW}/acme/skills/main/{f}", lambda r: httpx.Response(404))
    fake.routes["GET pages.example/skill"] = lambda r: httpx.Response(
        200, text="<!doctype html><html>…</html>", headers={"content-type": "text/html"})
    fake.routes["GET big.example/SKILL.md"] = lambda r: httpx.Response(
        200, text="x" * (importer.max_bytes() + 10), headers={"content-type": "text/plain"})
    yield fake


def test_plan_github_shapes():
    p = importer.plan("https://github.com/acme/meal")
    assert p.candidates == [f"https://{RAW}/acme/meal/HEAD/SKILL.md",
                            f"https://{RAW}/acme/meal/HEAD/skills/meal/SKILL.md"]
    assert p.licences[0] == f"https://{RAW}/acme/meal/HEAD/LICENSE"
    assert importer.plan("https://github.com/acme/skills/tree/main/planner").candidates == [
        f"https://{RAW}/acme/skills/main/planner/SKILL.md"]
    assert importer.plan("https://github.com/acme/skills/blob/v2/x/SKILL.md").candidates == [
        f"https://{RAW}/acme/skills/v2/x/SKILL.md"]
    raw = f"https://{RAW}/acme/skills/v2/x/SKILL.md"
    assert importer.plan(raw).candidates == [raw] and importer.plan(raw).ref == "v2"
    assert importer.plan("https://example.org/a/SKILL.md").licences == []


def test_preview_records_licence_and_ignores_scripts(client, web, monkeypatch):
    from assist.tools import web as webtool
    seen, real = [], webtool.fetch

    async def spy(url, **kw):
        seen.append(url)
        return await real(url, **kw)
    monkeypatch.setattr(webtool, "fetch", spy)
    r = client.post("/v1/skills/import/preview", headers=HB, json={"url": "https://github.com/acme/meal"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["name"] == "meal-planner" and d["description"] == "Plans the week's dinners."
    assert d["licence"] == "MIT License" and d["licence_from"] == "file"
    assert d["source_url"] == f"https://{RAW}/acme/meal/HEAD/SKILL.md" and d["ref"] == "HEAD"
    # SPEC §184: the folder's files are looked up on GitHub's API; here it is not
    # mocked, so the skill comes as text only (and the scripts are not fetched)
    assert set(d["notes"]) == {"allowed_tools_ignored", "scripts_ignored", "files_unavailable"}
    assert d["files"] == [] and d["files_sha256"] is None
    assert d["body"].startswith("# Meal planner") and len(d["sha256"]) == 64
    # nothing stored by a preview
    assert all(s["origin"] == "builtin" for s in client.get("/v1/skills", headers=HB).json()["skills"])
    # only the SKILL.md and the licence were requested: no script, no other file
    assert [u for u in seen if "api.github.com" not in u] == [
        f"https://{RAW}/acme/meal/HEAD/SKILL.md", f"https://{RAW}/acme/meal/HEAD/LICENSE"]


def test_import_starts_off_and_isolated(client, web):
    pv = client.post("/v1/skills/import/preview", headers=HB, json={"url": "https://github.com/acme/meal"}).json()
    r = client.post("/v1/skills/import", headers=HB, json={"url": "https://github.com/acme/meal",
                                                           "sha256": pv["sha256"]})
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["origin"] == "personal" and s["enabled"] is False and s["mode"] == "on_request"
    assert s["source"] == {"url": pv["source_url"], "licence": "MIT License", "version": "HEAD"}
    assert s["sha256"] == pv["sha256"]
    assert s["id"] not in {x["id"] for x in client.get("/v1/skills", headers=HA).json()["skills"]}
    # the stored text is wrapped when it reaches the model
    from assist import skills
    client.put(f"/v1/skills/{s['id']}/state", headers=HB, json={"enabled": True, "mode": "always"})
    block = skills.prompt_block("bob")
    assert 'fonte="skill «meal-planner»"' in block and "Propose three dinners" in block


def test_import_refuses_a_changed_text(client, web):
    pv = client.post("/v1/skills/import/preview", headers=HB, json={"url": "https://github.com/acme/meal"}).json()
    web.state["skill"] = SKILL.replace("three", "five")
    r = client.post("/v1/skills/import", headers=HB, json={"url": "https://github.com/acme/meal",
                                                           "sha256": pv["sha256"]})
    assert r.status_code == 409 and "skills.import_changed" in r.text


def test_manual_update_check_and_apply(client, web):
    url = "https://github.com/acme/meal"
    pv = client.post("/v1/skills/import/preview", headers=HB, json={"url": url}).json()
    sid = client.post("/v1/skills/import", headers=HB, json={"url": url, "sha256": pv["sha256"]}).json()["id"]
    chk = client.post(f"/v1/skills/{sid}/update", headers=HB, json={}).json()
    assert chk["changed"] is False
    web.state["skill"] = SKILL.replace("three", "five")
    chk = client.post(f"/v1/skills/{sid}/update", headers=HB, json={}).json()
    assert chk["changed"] is True and "five" in chk["body"] and chk["current_sha256"] == pv["sha256"]
    # still the old text until applied
    assert "three" in client.get(f"/v1/skills/{sid}", headers=HB).json()["body"]
    assert client.post(f"/v1/skills/{sid}/update", headers=HB,
                       json={"apply": True, "sha256": "0" * 64}).status_code == 409
    r = client.post(f"/v1/skills/{sid}/update", headers=HB, json={"apply": True, "sha256": chk["sha256"]})
    assert r.status_code == 200 and "five" in r.json()["body"]
    # someone else cannot touch it; a skill without a source cannot be updated
    assert client.post(f"/v1/skills/{sid}/update", headers=HA, json={}).status_code == 404
    own = client.post("/v1/skills", headers=HB, json={"name": "a", "body": "b"}).json()["id"]
    assert client.post(f"/v1/skills/{own}/update", headers=HB, json={}).status_code == 422
    assert client.post("/v1/skills/adhd-focus/update", headers=HB, json={}).status_code == 403


def test_folder_url_and_front_matter_licence(client, web):
    d = client.post("/v1/skills/import/preview", headers=HB,
                    json={"url": "https://github.com/acme/skills/tree/main/planner"}).json()
    assert d["licence"] == "Apache-2.0" and d["licence_from"] == "front_matter" and d["ref"] == "main"


@pytest.mark.parametrize("url,status,code", [
    ("http://github.com/acme/meal", 422, "skills.import_url"),
    ("https://skills.lan.test/SKILL.md", 422, "skills.import_blocked"),     # SSRF: private address
    ("https://pages.example/skill", 422, "skills.import_not_markdown"),
    ("https://big.example/SKILL.md", 413, "skills.import_too_large"),
    ("https://github.com/acme/skills", 404, "skills.import_not_found"),
])
def test_refusals(client, web, url, status, code):
    r = client.post("/v1/skills/import/preview", headers=HB, json={"url": url})
    assert r.status_code == status and code in r.text


def test_shared_import_admin_only(client, web):
    url = "https://github.com/acme/meal"
    pv = client.post("/v1/skills/import/preview", headers=HB, json={"url": url}).json()
    body = {"url": url, "sha256": pv["sha256"], "shared": True, "default_on": True}
    assert client.post("/v1/skills/import", headers=HB, json=body).status_code == 403
    r = client.post("/v1/skills/import", headers=HA, json=body)
    assert r.status_code == 201 and r.json()["origin"] == "shared"
    bob = {s["id"]: s for s in client.get("/v1/skills", headers=HB).json()["skills"]}
    assert bob[r.json()["id"]]["enabled"] is True
