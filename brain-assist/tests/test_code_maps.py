# SPDX-License-Identifier: MPL-2.0
"""Code maps of a work project, the «Mappe» tab (SPEC §181 P1).

* the tab follows the project's READ permission; generating needs the code
  permission from the person's own client; outside the space: 404;
* the runner is asked for the project's folder (code_path first, else a
  remote that is the primary), never a path from the client;
* the map page: the artifacts' `html` CSP (opaque origin, no network),
  Floorplan's export shape (no folder path, no git remotes, no Ask bar), and
  the Health block only with the code permission (removed, not hidden);
* the meta a reader gets has no Health counts and no agent report.
Fictional people and projects only."""
import json

import httpx
import pytest

from assist import code_maps, spaces
from test_work_hub import BASE, H, PID, WS, _ctx, world  # noqa: F401

RUNNER_MAPS = f"runner/maps/{WS}/{PID}"
GRAPH = {"project": {"name": "Acme"}, "meta": {"root": "/srv/projects/acme", "repos": [
    {"name": "acme", "remote": "https://user:tok@example.com/acme/care.git", "head": "abc"}]},
    "files": [{"p": "app.py", "note": "x"}], "flows": [], "tour": [],
    "health": {"summary": {"high": 2}, "issues": [{"id": "secret:app.py", "severity": "high"}]}}
HTML = ('<!doctype html><html><head></head><body><script>window.FLOORPLAN = '
        + json.dumps(GRAPH) + ';</script><script>render()</script></body></html>')
META = {"tool": "floorplan", "commit": "a" * 40, "generated_at": "2026-11-08T01:00:00Z", "model": "local-maps",
        "stats": {"files": 10, "files_described": 10, "health_high": 2}, "summary": "Report: 2 high"}


@pytest.fixture
def maps_world(fake, world, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("WORK_BUDGET_STORE", str(tmp_path / "work_budget.sqlite"))
    monkeypatch.setenv("CODE_RUNNER_URL", "http://runner")
    monkeypatch.setenv("CODE_RUNNER_TOKEN", "rt")
    box = {"calls": [], "jobs": [], "code": True, "status": {"state": "done", "id": "j1"}, "meta": META,
           "folders": [{"path": "acme-care", "remotes": [{"name": "origin", "url": "git@github.com:acme/care.git"}]},
                       {"path": "other", "remotes": [{"name": "origin", "url": "https://github.com/acme/other"}]}]}

    def ctx(r):
        res = _ctx(r.url.params.get("as_user"))
        if res.status_code != 200:
            return res
        body = json.loads(res.content)
        body["code"] = box["code"]
        return httpx.Response(200, json=body)
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    spaces.reset_cache()
    fake.routes[f"GET {BASE}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "has_repo": True, "links": [
             {"kind": "repo", "ref": "https://github.com/acme/care", "role": "primary", "meta": {}}]}]})

    def projects(r):
        assert r.headers["authorization"] == "Bearer rt"
        return httpx.Response(200, json={"results": box["folders"]})

    def state(r):
        box["calls"].append(dict(r.url.params))
        return httpx.Response(200, json={"status": box["status"], "meta": box["meta"], "history": [box["meta"]],
                                         "enabled": True, "head": {"branch": "main", "commit": "b" * 40},
                                         "behind": 3})

    def jobs(r):
        body = json.loads(r.content)
        box["jobs"].append(body)
        return httpx.Response(200, json={"job": {"id": "j2", "state": "queued", "position": 1}})

    def file_(r):
        box["file"] = r.url.params.get("path")
        return httpx.Response(200, content=HTML.encode(), headers={"content-type": "text/html"})
    fake.routes["GET runner/projects"] = projects
    fake.routes[f"GET {RUNNER_MAPS}"] = state
    fake.routes["POST runner/maps/jobs"] = jobs
    fake.routes[f"GET {RUNNER_MAPS}/file"] = file_
    return box


def _set_code(box, on):
    box["code"] = on
    spaces.reset_cache()


def test_the_tab_state_with_the_folder_and_staleness(client, maps_world):
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["available"] is True and d["can_generate"] is True and d["health"] is True
    assert d["behind"] == 3 and d["head"]["commit"] == "b" * 40
    assert d["meta"]["summary"] == "Report: 2 high" and d["meta"]["stats"]["health_high"] == 2
    # the folder whose remote IS the primary, not the other one
    assert maps_world["calls"] == [{"repo": "acme-care"}]


def test_a_reader_without_the_code_permission_sees_no_health(client, maps_world):
    _set_code(maps_world, False)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["available"] is True and d["can_generate"] is False and d["health"] is False
    assert "summary" not in d["meta"] and "health_high" not in d["meta"]["stats"]
    assert d["meta"]["stats"]["files"] == 10
    assert all("summary" not in m for m in d["history"])


def test_generate_queues_a_job_for_the_projects_folder(client, maps_world):
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert r.status_code == 200, r.text
    assert r.json()["job"]["state"] == "queued"
    assert maps_world["jobs"] == [{"space_id": WS, "project_id": PID, "repo": "acme-care", "tool": "floorplan",
                                   "requested_by": "alice", "reason": "manual"}]
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={"tool": "archify"})
    assert r.status_code == 422


def test_generate_needs_the_code_permission_and_the_persons_client(client, fake, maps_world):
    _set_code(maps_world, False)
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert r.status_code == 403 and maps_world["jobs"] == []
    _set_code(maps_world, True)
    fake.add_token("sbmcp_cron", "alice", ["alice"], name="hermes-cron")
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate",
                    headers={"Authorization": "Bearer sbmcp_cron", "X-Brain-Space": WS}, json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.client_forbidden"
    assert maps_world["jobs"] == []


def test_no_local_folder_cannot_generate(client, maps_world):
    maps_world["folders"] = [maps_world["folders"][1]]
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["reason"] == "no_local_repo" and d["can_generate"] is False
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.no_local_repo"


def test_outside_the_space_is_404(client, maps_world):
    for method, url in (("get", f"/v1/app/spaces/{WS}/projects/{PID}/maps"),
                        ("post", f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate")):
        r = getattr(client, method)(url, headers={"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS},
                                    **({"json": {}} if method == "post" else {}))
        assert r.status_code == 404
    r = client.get(f"/v1/app/spaces/{WS}/projects/pr_01JZZZZZZZZZZZZZZZZZZZZZZZ/maps", headers=H)
    assert r.status_code == 404


def test_the_map_page_is_sandboxed_and_exported(client, maps_world):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/floorplan/view"
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_alice"})      # an iframe: no X-Brain-Space
    assert r.status_code == 200, r.text
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "connect-src 'none'" in csp
    assert "default-src 'none'" in csp and "allow-same-origin" not in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "private, no-store"
    assert maps_world["file"] == "floorplan/index.html"
    g = _graph(r.text)
    assert g["meta"]["root"] is None and g["meta"]["repos"] == [{"name": "acme", "head": "abc"}]
    assert g["meta"]["exported"]["include"] == ["flows", "notes", "recent", "health"]
    assert g["health"]["summary"]["high"] == 2
    assert "tok@" not in r.text and "/srv/projects" not in r.text
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify/view", headers=H).status_code == 404
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_bob"})
    assert r.status_code == 404


def test_the_map_page_of_a_reader_has_no_health_block(client, maps_world):
    _set_code(maps_world, False)
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps/floorplan/view", headers=H)
    g = _graph(r.text)
    assert "health" not in g and "secret:app.py" not in r.text
    assert g["meta"]["exported"]["include"] == ["flows", "notes", "recent"]


def _graph(page):
    a = page.index(code_maps.MARK) + len(code_maps.MARK)
    return json.loads(page[a:page.index(code_maps.END, a)])


def test_floorplan_view_keeps_the_page_and_escapes_the_data():
    g = {"meta": {}, "project": {"name": "</script><script>alert(1)</script>"}}
    html = "<p>x</p><script>window.FLOORPLAN = " + json.dumps(g) + ";</script><p>y</p>"
    out = code_maps.floorplan_view(html, health=False, now=0)
    assert out.startswith("<p>x</p>") and out.endswith("<p>y</p>")
    assert "</script><script>alert" not in out
    assert _graph(out)["project"]["name"] == "</script><script>alert(1)</script>"
    from assist.errors import ApiError
    for bad in ("<html></html>", "<script>window.FLOORPLAN = {nope;</script>", "<script>window.FLOORPLAN = [1];</script>"):
        with pytest.raises(ApiError):
            code_maps.floorplan_view(bad, health=True)


# ── the model of a run (owner decisions 7 and 8) ────────────────────────────

SC = "w-7k2m9q4z"


def _byok(monkeypatch, tmp_path, upstream="claude-haiku-4-5-20251001", budget=10.0, enabled=1):
    import time as _t

    from assist import model_registry, paid_models
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "paid.sqlite"))
    monkeypatch.setenv("CODE_MAPS_INITIAL_MODEL", "claude-haiku-4-5")     # the cloud first map is a CHOICE (default: local)
    now = _t.time()
    paid_models._q("INSERT INTO paid_providers (id, owner, kind, label, key_enc, key_hint, monthly_budget, currency,"
                   " created, updated, last_check, space_id, added_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("p3f", SC, "anthropic", "Anthropic", "x", "…abcd", budget, "USD", now, now, now, WS, "alice"))
    paid_models._q("INSERT INTO paid_models (id, provider_id, owner, upstream, label, uses, code_roles, cost,"
                   " context_window, max_tokens, enabled, synced, litellm_id, note, created)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
                   (f"p3f/{upstream}", "p3f", SC, upstream, "Claude Haiku", '["chat"]', "[]",
                    '{"input_per_mtok": 1, "output_per_mtok": 5, "currency": "USD"}', 200000, 16384, enabled,
                    "lid", "", now))
    model_registry.reset()
    return f"p3f/{upstream}"


def _state(maps_world, fake, meta, settings=None):
    def state(r):
        return httpx.Response(200, json={"status": None, "meta": meta, "history": [], "enabled": True,
                                         "settings": settings or {"initial_model": "auto"},
                                         "local_model": "local-maps", "head": {"commit": "b" * 40}, "behind": 0})
    fake.routes[f"GET {RUNNER_MAPS}"] = state


def test_the_first_map_runs_on_the_spaces_haiku_and_refreshes_run_locally(client, fake, maps_world,
                                                                         monkeypatch, tmp_path):
    mid = _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, None)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["next_run"]["kind"] == "initial" and d["next_run"]["cloud"] is True
    assert d["next_run"]["model"] == mid and d["next_run"]["vendor"] == "anthropic"
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert r.status_code == 200, r.text
    job = maps_world["jobs"][-1]
    assert job["model"] == mid and job["cloud"] is True and job["context_window"] == 200000
    # once a map exists: the local model, nothing leaves the server
    _state(maps_world, fake, META)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["next_run"] == {"kind": "refresh", "model": "local-maps", "cloud": False}
    client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert "model" not in maps_world["jobs"][-1] and "cloud" not in maps_world["jobs"][-1]


def test_a_project_can_force_the_local_model_and_without_byok_it_is_local(client, fake, maps_world,
                                                                          monkeypatch, tmp_path):
    _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, None, {"initial_model": "local"})
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["next_run"] == {"kind": "initial", "model": "local-maps", "cloud": False}
    monkeypatch.setenv("CODE_MAPS_INITIAL_MODEL", "local")
    _state(maps_world, fake, None)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["next_run"]["cloud"] is False


def test_no_byok_model_means_a_local_first_map(client, fake, maps_world, monkeypatch, tmp_path):
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "empty.sqlite"))
    _state(maps_world, fake, None)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["next_run"] == {"kind": "initial", "model": "local-maps", "cloud": False}


def test_a_used_up_budget_refuses_a_cloud_first_map(client, fake, maps_world, monkeypatch, tmp_path):
    from assist import paid_models
    mid = _byok(monkeypatch, tmp_path, budget=1.0)
    paid_models.record("alice", mid, "chat", "x", 1_000_000, 0)
    _state(maps_world, fake, None)
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert r.status_code == 402 and maps_world["jobs"] == []


def test_a_finished_cloud_run_is_recorded_once_on_the_spaces_key(client, fake, maps_world, monkeypatch, tmp_path):
    from assist import paid_models
    mid = _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, {**META, "model": mid, "cloud": True, "job_id": "j9", "requested_by": "alice",
                              "input_tokens": 300_000, "output_tokens": 40_000})
    for _ in range(2):
        client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H)
    rows = paid_models._q("SELECT * FROM paid_usage WHERE source='maps'")
    assert len(rows) == 1 and rows[0]["ref"] == "j9" and rows[0]["amount"] == 0.5


def test_settings_are_an_owner_or_admin_choice(client, fake, maps_world):
    seen = []
    fake.routes[f"PUT {RUNNER_MAPS}/settings"] = lambda r: (seen.append(json.loads(r.content)),
                                                            httpx.Response(200, json={"settings": {
                                                                "initial_model": "local"}}))[1]
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/settings"
    r = client.put(url, headers=H, json={"initial_model": "local"})
    assert r.status_code == 200 and r.json()["settings"] == {"initial_model": "local"}
    assert seen == [{"initial_model": "local"}]
    assert client.put(url, headers=H, json={"initial_model": "cloud"}).status_code == 422

    def member(r):
        res = _ctx(r.url.params.get("as_user"))
        body = json.loads(res.content)
        body["role"] = "member"
        return httpx.Response(200, json=body)
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = member
    spaces.reset_cache()
    r = client.put(url, headers=H, json={"initial_model": "auto"})
    assert r.status_code == 403 and len(seen) == 1


# ── the person's choice per run (SPEC §181 decision 9) ──────────────────────

def test_the_tab_offers_local_or_haiku_and_the_language(client, fake, maps_world, monkeypatch, tmp_path):
    _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, None, {"initial_model": "auto", "language": "fr"})
    ch = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()["choices"]
    assert ch["models"] == [{"id": "local", "available": True},
                            {"id": "cloud", "available": True, "label": "Claude Haiku", "vendor": "anthropic"}]
    assert ch["default_model"] == "cloud" and ch["language"] == "fr"
    assert ch["languages"] == ["it", "en", "fr", "es", "de"]
    _state(maps_world, fake, META)                        # a refresh: local unless chosen
    ch = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()["choices"]
    assert ch["default_model"] == "local" and ch["models"][1]["available"] is True and ch["language"] == ""


def test_without_a_key_or_under_the_local_policy_haiku_is_disabled_with_the_reason(client, fake, maps_world,
                                                                                    monkeypatch, tmp_path):
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "empty.sqlite"))
    _state(maps_world, fake, None)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps"
    ch = client.get(url, headers=H).json()["choices"]
    assert ch["models"][1] == {"id": "cloud", "available": False, "reason": "no_key"}
    assert ch["default_model"] == "local"
    r = client.post(f"{url}/generate", headers=H, json={"model": "cloud"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.cloud_no_key" and maps_world["jobs"] == []
    _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, None, {"initial_model": "local"})
    ch = client.get(url, headers=H).json()["choices"]
    assert ch["models"][1]["available"] is False and ch["models"][1]["reason"] == "policy"
    r = client.post(f"{url}/generate", headers=H, json={"model": "cloud"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.cloud_policy"


def test_generate_runs_the_chosen_model_and_language(client, fake, maps_world, monkeypatch, tmp_path):
    mid = _byok(monkeypatch, tmp_path)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate"
    _state(maps_world, fake, None)
    r = client.post(url, headers=H, json={"model": "local", "language": "de"})     # a first map, kept local
    assert r.status_code == 200 and r.json()["run"] == {"kind": "initial", "model": "local-maps", "cloud": False}
    job = maps_world["jobs"][-1]
    assert job["language"] == "de" and "model" not in job and "cloud" not in job
    _state(maps_world, fake, META)
    r = client.post(url, headers=H, json={"model": "cloud", "language": "IT"})     # a refresh on Haiku
    assert r.status_code == 200 and r.json()["run"]["cloud"] is True and r.json()["run"]["kind"] == "refresh"
    job = maps_world["jobs"][-1]
    assert job["model"] == mid and job["cloud"] is True and job["language"] == "it"
    client.post(url, headers=H, json={})                                            # no language: the runner's
    assert "language" not in maps_world["jobs"][-1]
    for bad in ({"model": "gpt"}, {"language": "xx"}):
        r = client.post(url, headers=H, json=bad)
        assert r.status_code == 422, bad
    assert len(maps_world["jobs"]) == 3


def test_the_options_of_a_new_projects_map(client, fake, maps_world, monkeypatch, tmp_path):
    _byok(monkeypatch, tmp_path)
    d = client.get(f"/v1/app/spaces/{WS}/maps/options", headers=H).json()
    assert d["models"][1]["available"] is True and d["default_model"] == "cloud" and d["language"] == ""
    assert client.get("/v1/app/spaces/ws_01JZZZZZZZZZZZZZZZZZZZZZZZ/maps/options", headers=H).status_code == 404


# ── P2: the automatic refresh (SPEC §181.15) ────────────────────────────────

def _settings_route(fake, seen, extra=None):
    def put(r):
        body = json.loads(r.content)
        seen.append(body)
        out = {"initial_model": "auto", "language": "", "auto": body.get("auto", False),
               "auto_model": body.get("auto_model", "local"), "auto_repo": body.get("auto_repo"),
               "auto_by": body.get("auto_by"), "auto_cloud": body.get("auto_cloud"), **(extra or {})}
        return httpx.Response(200, json={"settings": out})
    fake.routes[f"PUT {RUNNER_MAPS}/settings"] = put


def test_auto_on_sends_the_projects_folder_and_the_person_local_by_default(client, fake, maps_world):
    seen = []
    _settings_route(fake, seen)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/auto"
    r = client.put(url, headers=H, json={"auto": True})
    assert r.status_code == 200, r.text
    assert seen == [{"auto": True, "auto_repo": "acme-care", "auto_by": "alice", "auto_model": "local",
                     "clear_auto_cloud": True}]
    d = r.json()
    assert d["auto"] == {"enabled": True, "model": "local", "by": "alice", "state": {}}
    assert "auto_repo" not in d["settings"] and "auto_cloud" not in d["settings"]
    r = client.put(url, headers=H, json={"auto": False})
    assert r.status_code == 200 and seen[-1] == {"auto": False}
    assert client.put(url, headers=H, json={"auto": True, "model": "gpt"}).status_code == 422


def test_auto_needs_the_code_permission_and_a_local_folder(client, fake, maps_world):
    seen = []
    _settings_route(fake, seen)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/auto"
    _set_code(maps_world, False)
    r = client.put(url, headers=H, json={"auto": True})
    assert r.status_code == 403
    _set_code(maps_world, True)
    fake.add_token("sbmcp_cron", "alice", ["alice"], name="hermes-cron")
    r = client.put(url, headers={"Authorization": "Bearer sbmcp_cron", "X-Brain-Space": WS}, json={"auto": True})
    assert r.status_code == 403
    maps_world["folders"] = [maps_world["folders"][1]]
    r = client.put(url, headers=H, json={"auto": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.no_local_repo"
    assert seen == []


def test_auto_on_cloud_only_with_the_spaces_key_and_budget(client, fake, maps_world, monkeypatch, tmp_path):
    from assist import paid_models
    seen = []
    _settings_route(fake, seen)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/auto"
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "empty.sqlite"))
    _state(maps_world, fake, META)
    r = client.put(url, headers=H, json={"auto": True, "model": "cloud"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.cloud_no_key" and seen == []
    mid = _byok(monkeypatch, tmp_path, budget=1.0)
    r = client.put(url, headers=H, json={"auto": True, "model": "cloud"})
    assert r.status_code == 200, r.text
    assert seen[-1]["auto_model"] == "cloud" and seen[-1]["auto_cloud"] == {"model": mid, "context_window": 200000}
    assert "clear_auto_cloud" not in seen[-1] and r.json()["auto"]["model"] == "cloud"
    paid_models.record("alice", mid, "chat", "x", 1_000_000, 0)
    r = client.put(url, headers=H, json={"auto": True, "model": "cloud"})
    assert r.status_code == 402 and len(seen) == 1


def test_the_tab_shows_auto_without_private_settings(client, fake, maps_world):
    def state(r):
        return httpx.Response(200, json={"status": None, "meta": META, "history": [], "enabled": True,
                                         "settings": {"initial_model": "auto", "auto": True, "auto_model": "cloud",
                                                      "auto_repo": "acme-care", "auto_by": "alice",
                                                      "auto_cloud": {"model": "p3f/x", "context_window": 1}},
                                         "auto_state": {"due_at": 5.0, "head_seen": "c" * 40, "recorded": "j"},
                                         "local_model": "local-maps"})
    fake.routes[f"GET {RUNNER_MAPS}"] = state
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["can_auto"] is True
    assert d["auto"] == {"enabled": True, "model": "cloud", "by": "alice", "state": {"due_at": 5.0}}
    assert "auto_repo" not in d["settings"] and "auto_cloud" not in d["settings"]
    assert "acme-care" not in json.dumps({k: v for k, v in d.items() if k != "project_id"})
    _set_code(maps_world, False)
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()["can_auto"] is False


def test_the_internal_check_and_record_are_the_runners_only(client, fake, maps_world, monkeypatch, tmp_path):
    from assist import paid_models
    mid = _byok(monkeypatch, tmp_path, budget=1.0)
    RT = {"Authorization": "Bearer rt"}
    body = {"op": "check", "space_id": WS, "project_id": PID, "model": mid}
    assert client.post("/v1/code/internal/maps", json=body).status_code == 401
    assert client.post("/v1/code/internal/maps", headers=H, json=body).status_code == 401
    r = client.post("/v1/code/internal/maps", headers=RT, json=body)
    assert r.status_code == 200 and r.json() == {"ok": True}
    r = client.post("/v1/code/internal/maps", headers=RT, json={**body, "model": "p3f/nope"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "models.unavailable"
    rec = {"op": "record", "space_id": WS, "project_id": PID,
           "meta": {"job_id": "ja", "model": mid, "cloud": True, "requested_by": "alice",
                    "input_tokens": 1_000_000, "output_tokens": 0}}
    for _ in range(2):
        assert client.post("/v1/code/internal/maps", headers=RT, json=rec).status_code == 200
    rows = paid_models._q("SELECT * FROM paid_usage WHERE source='maps'")
    assert len(rows) == 1 and rows[0]["ref"] == "ja" and rows[0]["user_id"] == "alice"
    r = client.post("/v1/code/internal/maps", headers=RT, json=body)
    assert r.status_code == 402
    assert client.post("/v1/code/internal/maps", headers=RT, json={**body, "op": "x"}).status_code == 422
    assert client.post("/v1/code/internal/maps", headers=RT, json={**body, "space_id": "../x"}).status_code == 404


# ── SPEC §181.16: the project's budget ──────────────────────────────────────

def _over_budget(tokens=1000, used=5000):
    from assist import work_budget
    c = work_budget._db()
    with c:
        c.execute("INSERT INTO project_budget (space_id, project_id, monthly_tokens, alert_pct, hard_stop, updated)"
                  " VALUES (?,?,?,?,?,?)", (WS, PID, tokens, 80, 0, 0))
    c.close()
    work_budget.record(WS, PID, "code", "s1", "local-maps", used, 0)


def test_every_finished_run_is_charged_to_the_project_once(client, fake, maps_world):
    from assist import work_budget
    local = {**META, "job_id": "j5", "requested_by": "alice", "input_tokens": 200_000, "output_tokens": 20_000,
             "cache_read_tokens": 7_000_000, "duration_s": 600}
    older = {**local, "job_id": "j4", "input_tokens": 1000, "output_tokens": 100, "duration_s": 30}

    def state(r):
        return httpx.Response(200, json={"status": None, "meta": local, "history": [local, older],
                                         "enabled": True, "settings": {"initial_model": "auto"},
                                         "local_model": "local-maps", "head": {"commit": "b" * 40}})
    fake.routes[f"GET {RUNNER_MAPS}"] = state
    for _ in range(2):
        d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    c = work_budget._db()
    rows = c.execute("SELECT * FROM project_usage WHERE source='maps' ORDER BY ref").fetchall()
    c.close()
    assert [r["ref"] for r in rows] == ["j4", "j5"]
    # input + output, never the prompt-cache reads; the run's wall time; the person who asked
    assert rows[1]["input"] == 200_000 and rows[1]["output"] == 20_000 and rows[1]["seconds"] == 600
    assert rows[1]["person"] == "alice" and rows[1]["paid"] == 0 and rows[1]["amount"] == 0
    b = d["budget"]
    assert b["runs"] == 2 and b["tokens"] == 221_100 and b["seconds"] == 630 and b["cloud_blocked"] is None
    v = work_budget.summary(WS, PID)
    assert v["by_source"]["maps"] == 221_100 and "maps" in v["attribution"]["sources"]


def test_a_project_over_its_budget_runs_cloud_requests_locally(client, fake, maps_world, monkeypatch, tmp_path):
    _byok(monkeypatch, tmp_path)
    _state(maps_world, fake, META)
    _over_budget()
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["budget"]["cloud_blocked"] == "budget.project_over"
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={"model": "cloud"})
    assert r.status_code == 200, r.text
    job = maps_world["jobs"][-1]
    assert "model" not in job and "cloud" not in job and job["cloud_fallback"] == "budget.project_over"
    assert r.json()["run"] == {"kind": "refresh", "model": "local-maps", "cloud": False,
                               "cloud_fallback": "budget.project_over"}
    # a local run is never held back by the project's budget
    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={"model": "local"})
    assert r.status_code == 200 and "cloud_fallback" not in maps_world["jobs"][-1]


def test_the_runners_cloud_check_refuses_a_project_over_its_budget(client, fake, maps_world, monkeypatch,
                                                                    tmp_path):
    mid = _byok(monkeypatch, tmp_path)
    RT = {"Authorization": "Bearer rt"}
    body = {"op": "check", "space_id": WS, "project_id": PID, "model": mid}
    assert client.post("/v1/code/internal/maps", headers=RT, json=body).status_code == 200
    _over_budget()
    r = client.post("/v1/code/internal/maps", headers=RT, json=body)
    assert r.status_code == 402 and r.json()["error"]["code"] == "budget.project_over"
    # a local run's record: on the project, not on the space's key
    from assist import paid_models, work_budget
    rec = {"op": "record", "space_id": WS, "project_id": PID,
           "meta": {"job_id": "jl", "model": "local-maps", "cloud": False, "input_tokens": 10, "output_tokens": 5,
                    "duration_s": 12}}
    assert client.post("/v1/code/internal/maps", headers=RT, json=rec).status_code == 200
    assert not paid_models._q("SELECT * FROM paid_usage WHERE source='maps'")
    assert work_budget.recorded("maps", "jl")


# ── P4, SPEC §181.17: Archify diagrams on demand ────────────────────────────

DMETA = {"tool": "archify", "slug": "flusso-di-login", "title": "Flusso di login", "type": "sequence",
         "question": "il flusso di login", "commit": "c" * 40, "generated_at": "2026-11-09T01:00:00Z",
         "model": "local-maps", "cloud": False, "language": "it", "duration_s": 420, "input_tokens": 50_000,
         "output_tokens": 8_000, "requested_by": "alice", "job_id": "jd1", "summary": "Report", "browser_check": "not_run"}
IR = {"schema_version": 1, "diagram_type": "sequence", "meta": {"title": "Flusso di login", "output": "x"},
      "participants": [{"id": "web", "label": "Web", "x": 10}], "messages": [{"from": "web", "to": "api"}]}


def _draw_world(maps_world, fake, settings=None, meta=None):
    maps_world["puts"] = []

    def state(r):
        return httpx.Response(200, json={"status": None, "meta": meta, "history": [], "enabled": True,
                                         "settings": settings or {"initial_model": "auto"},
                                         "local_model": "local-maps", "head": {"commit": "b" * 40},
                                         "diagrams": [DMETA], "archify_status": {"state": "done", "slug": "x"},
                                         "archify_max": 50})
    fake.routes[f"GET {RUNNER_MAPS}"] = state
    fake.routes[f"PUT {RUNNER_MAPS}/settings"] = lambda r: (maps_world["puts"].append(json.loads(r.content)),
                                                            httpx.Response(200, json={"settings": {}}))[1]

    def file_(r):
        path = r.url.params.get("path")
        maps_world["file"] = path
        body = {"meta.json": json.dumps(DMETA), "receipt.json": json.dumps({"gates": {"browser_check": {
            "status": "not_run"}}}), "candidate.json": json.dumps(IR),
            "diagram.html": "<!doctype html><svg></svg>"}.get(path.rsplit("/", 1)[-1], "")
        return httpx.Response(200, content=body.encode())
    fake.routes[f"GET {RUNNER_MAPS}/file"] = file_


def test_the_tab_lists_the_diagrams_and_charges_them(client, fake, maps_world):
    from assist import work_budget
    _draw_world(maps_world, fake)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()
    assert d["can_draw"] is True and d["diagram_model"] == "local" and "sequence" in d["diagram_types"]
    assert d["diagrams"][0]["slug"] == "flusso-di-login" and d["diagrams_max"] == 50
    assert "summary" not in d["diagrams"][0] and "job_id" not in d["diagrams"][0]
    assert d["diagram_status"]["state"] == "done"
    assert work_budget.recorded("maps", "jd1")


def test_a_new_diagram_is_queued_for_the_projects_folder(client, fake, maps_world):
    _draw_world(maps_world, fake)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify"
    r = client.post(url, headers=H, json={"question": "  il flusso\n di login ", "type": "sequence"})
    assert r.status_code == 200, r.text
    assert maps_world["jobs"][-1] == {"space_id": WS, "project_id": PID, "repo": "acme-care", "tool": "archify",
                                      "requested_by": "alice", "reason": "manual", "question": "il flusso di login",
                                      "diagram": "sequence"}
    assert r.json()["run"] == {"kind": "diagram", "model": "local-maps", "cloud": False}
    assert maps_world["puts"] == []                      # no choice made: nothing remembered
    for bad in ({"question": "x"}, {"question": "il flusso", "type": "pie"}, {"question": "il flusso", "model": "x"},
                {"question": "il flusso", "language": "xx"}):
        assert client.post(url, headers=H, json=bad).status_code == 422, bad
    _set_code(maps_world, False)
    n = len(maps_world["jobs"])
    r = client.post(url, headers=H, json={"question": "il flusso di login"})
    assert r.status_code == 403 and len(maps_world["jobs"]) == n


def test_a_diagram_on_the_spaces_haiku_and_the_projects_remembered_choice(client, fake, maps_world, monkeypatch,
                                                                         tmp_path):
    mid = _byok(monkeypatch, tmp_path)
    _draw_world(maps_world, fake)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify"
    r = client.post(url, headers=H, json={"question": "il flusso di login", "model": "cloud"})
    assert r.status_code == 200, r.text
    job = maps_world["jobs"][-1]
    assert job["model"] == mid and job["cloud"] is True and maps_world["puts"] == [{"diagram_model": "cloud"}]
    # the chat sends no model: the project's last choice
    _draw_world(maps_world, fake, {"initial_model": "auto", "diagram_model": "cloud"})
    client.post(url, headers=H, json={"question": "il flusso di login"})
    assert maps_world["jobs"][-1]["cloud"] is True
    # the project now keeps everything local: the remembered choice falls back, an explicit one is refused
    _draw_world(maps_world, fake, {"initial_model": "local", "diagram_model": "cloud"})
    r = client.post(url, headers=H, json={"question": "il flusso di login"})
    assert r.status_code == 200 and maps_world["jobs"][-1]["cloud_fallback"] == "policy"
    assert "cloud" not in maps_world["jobs"][-1]
    r = client.post(url, headers=H, json={"question": "il flusso di login", "model": "cloud"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "maps.cloud_policy"
    # over the project's budget: local, and why
    _draw_world(maps_world, fake)
    _over_budget()
    r = client.post(url, headers=H, json={"question": "il flusso di login", "model": "cloud"})
    assert maps_world["jobs"][-1]["cloud_fallback"] == "budget.project_over" and "cloud" not in maps_world["jobs"][-1]


def test_a_diagram_its_ir_and_its_sandboxed_page(client, fake, maps_world):
    _draw_world(maps_world, fake)
    base = f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify/flusso-di-login"
    d = client.get(base, headers=H).json()
    assert d["meta"]["title"] == "Flusso di login" and "summary" not in d["meta"]
    assert d["ir"]["diagram_type"] == "sequence" and d["receipt"]["gates"]["browser_check"]["status"] == "not_run"
    r = client.get(f"{base}/view", headers={"Authorization": "Bearer sbmcp_alice"})     # an iframe: no space header
    assert r.status_code == 200 and "<svg>" in r.text
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "connect-src 'none'" in csp
    assert maps_world["file"] == "archify/flusso-di-login/diagram.html"
    _set_code(maps_world, False)                         # readers of the project see diagrams
    assert client.get(f"{base}/view", headers=H).status_code == 200
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify/..x/view", headers=H).status_code == 404
    assert client.get(f"{base}/view", headers={"Authorization": "Bearer sbmcp_bob"}).status_code == 404


def test_deleting_a_diagram_needs_the_code_permission(client, fake, maps_world):
    _draw_world(maps_world, fake)
    seen = []
    fake.routes[f"DELETE {RUNNER_MAPS}/archify/flusso-di-login"] = lambda r: (
        seen.append(1), httpx.Response(200, json={"deleted": "flusso-di-login"}))[1]
    url = f"/v1/app/spaces/{WS}/projects/{PID}/maps/archify/flusso-di-login"
    _set_code(maps_world, False)
    assert client.delete(url, headers=H).status_code == 403 and seen == []
    _set_code(maps_world, True)
    assert client.delete(url, headers=H).json()["deleted"] == "flusso-di-login" and seen == [1]


# ── F4: the model of the first map is a Setting (Settings > Models), default = the local model ──────────────────────────

def _first_run(client):
    return client.get(f"/v1/app/spaces/{WS}/projects/{PID}/maps", headers=H).json()["next_run"]


@pytest.fixture
def maps_setting(monkeypatch):
    from assist import instance as inst
    monkeypatch.delenv("CODE_MAPS_INITIAL_MODEL", raising=False)
    inst.reset()
    yield inst
    inst.reset()


def test_the_default_first_map_is_local_even_with_a_byok_model(client, fake, maps_world, monkeypatch, tmp_path,
                                                               maps_setting):
    _byok(monkeypatch, tmp_path)
    monkeypatch.delenv("CODE_MAPS_INITIAL_MODEL")        # nothing chosen anywhere
    _state(maps_world, fake, None)
    run = _first_run(client)
    assert run == {"kind": "initial", "model": "local-maps", "cloud": False}      # the runner's model, from the fake state


def test_a_model_saved_in_settings_is_the_first_map_model(client, fake, maps_world, monkeypatch, tmp_path, maps_setting):
    mid = _byok(monkeypatch, tmp_path)
    monkeypatch.delenv("CODE_MAPS_INITIAL_MODEL")
    maps_setting._apply({"stored": {"code_maps_model": "claude-haiku-4-5"}})
    _state(maps_world, fake, None)
    run = _first_run(client)
    assert run["cloud"] is True and run["model"] == mid
    maps_setting._apply({"stored": {"code_maps_model": mid}})              # the registry picker stores the model id
    assert _first_run(client)["model"] == mid
    maps_setting._apply({"stored": {"code_maps_model": "local"}})          # and the owner can go back to local
    assert _first_run(client)["cloud"] is False


def test_the_environment_overrides_the_saved_model(client, fake, maps_world, monkeypatch, tmp_path, maps_setting):
    _byok(monkeypatch, tmp_path)
    maps_setting._apply({"stored": {"code_maps_model": "claude-haiku-4-5"}})
    monkeypatch.setenv("CODE_MAPS_INITIAL_MODEL", "local")
    _state(maps_world, fake, None)
    assert _first_run(client)["cloud"] is False


def test_a_local_model_picked_in_settings_runs_the_first_map_only(client, fake, maps_world, monkeypatch, tmp_path,
                                                                   maps_setting):
    from assist import model_registry
    monkeypatch.setenv("CODE_MODEL", "local-pick")               # a local model the registry knows
    model_registry.reset()
    maps_setting._apply({"stored": {"code_maps_model": "local-pick"}})
    _state(maps_world, fake, None)
    assert _first_run(client) == {"kind": "initial", "model": "local-pick", "cloud": False}
    client.post(f"/v1/app/spaces/{WS}/projects/{PID}/maps/generate", headers=H, json={})
    assert maps_world["jobs"][-1]["model"] == "local-pick" and "cloud" not in maps_world["jobs"][-1]
    _state(maps_world, fake, META)                               # a refresh stays on the runner's model
    assert _first_run(client) == {"kind": "refresh", "model": "local-maps", "cloud": False}


def test_a_name_that_is_no_local_model_never_reaches_the_runner(client, fake, maps_world, monkeypatch, tmp_path,
                                                                 maps_setting):
    for bad in ("eri-brain", "claude-haiku-4-5", "not-in-the-registry"):
        maps_setting._apply({"stored": {"code_maps_model": bad}})
        _state(maps_world, fake, None)
        assert _first_run(client) == {"kind": "initial", "model": "local-maps", "cloud": False}, bad
