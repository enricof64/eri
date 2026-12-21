# SPDX-License-Identifier: MPL-2.0
"""Code maps (SPEC §181 P1): the `maps` job of the runner.

The sandbox argv (default regime in every install: internal network, LLM
egress only, the scratch copy and the agent dir only), the scratch copy of
the project's commit (never the real repository), the previous map copied in
for a refresh, the checks at the end (only `floorplan/` changed, HEAD not
moved, no symlink, size cap), the store with meta and history, the token cap,
the wait behind interactive work, the restart recovery, the API, and the
pinned Floorplan commit shared with the sandbox image. No Docker: a fake
engine plays the container and writes the map.
"""
import asyncio
import json
import os
import re

import pytest
from conftest import make_repo, requires_git, sh

from code_runner import config, maps, sandbox, tokens

pytestmark = requires_git

SP, PR = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
GRAPH = {"files": [{"p": "app.py", "n": "core", "d": "Il programma"}, {"p": "x.py", "n": "unassigned", "d": ""}],
         "routes": [{"m": "GET", "p": "/a", "d": "Legge"}], "nodes": [{"id": "core"}], "flows": [],
         "health": {"summary": {"high": 1, "medium": 0, "low": 2}, "issues": []}}


def _flag(argv, name):
    return [argv[i + 1] for i, a in enumerate(argv) if a == name]


def _line(ev):
    return (json.dumps(ev) + "\n").encode()


def assistant(inp=100, out=20, text=""):
    content = [{"type": "text", "text": text}] if text else []
    return {"type": "message_end", "message": {"role": "assistant", "content": content,
                                               "usage": {"input": inp, "output": out, "cacheRead": 5}}}


class FakeProc:
    def __init__(self, lines, rc=0):
        self.stdout = asyncio.StreamReader()
        for x in lines:
            self.stdout.feed_data(x)
        self.stdout.feed_eof()
        self.rc = rc

    async def wait(self):
        return self.rc


class Engine:
    """Plays the sandbox: `act(work)` changes the scratch copy, then the
    container prints `events`."""

    def __init__(self, state, act=None, events=None, rc=0):
        self.state, self.act, self.rc = str(state), act, rc
        self.events = events if events is not None else [
            {"type": "tool_execution_start", "toolName": "bash"}, assistant(text="Mappa fatta.")]
        self.argvs = []
        self.seen_previous = None

    def work_of(self, argv):
        src = next(v.split(":")[0] for v in _flag(argv, "-v") if v.endswith(":/work:rw"))
        return src.replace("/host/state", self.state, 1)

    def agent_of(self, argv):
        src = next(v.split(":")[0] for v in _flag(argv, "-v") if v.endswith(f":{sandbox.AGENT_DIR}:rw"))
        return src.replace("/host/state", self.state, 1)

    async def __call__(self, argv):
        self.argvs.append(argv)
        work = self.work_of(argv)
        self.seen_previous = os.path.isfile(os.path.join(work, "floorplan", "graph.json"))
        with open(os.path.join(self.agent_of(argv), "models.json")) as f:
            self.models = json.load(f)
        (self.act or write_map)(work)
        return FakeProc([_line(e) for e in self.events], self.rc)


def write_map(work, graph=None):
    d = os.path.join(work, "floorplan")
    os.makedirs(os.path.join(d, ".cache", "worksheets"), exist_ok=True)
    os.makedirs(os.path.join(d, "descriptions"), exist_ok=True)
    with open(os.path.join(d, ".gitignore"), "w") as f:
        f.write("*\n")
    with open(os.path.join(d, "index.html"), "w") as f:
        f.write('<html><script>window.FLOORPLAN = {"project":{}};</script></html>')
    with open(os.path.join(d, "graph.json"), "w") as f:
        json.dump(graph or GRAPH, f)
    with open(os.path.join(d, "descriptions", "core.json"), "w") as f:
        f.write("{}")
    with open(os.path.join(d, ".cache", "worksheets", "core.md"), "w") as f:
        f.write("# worksheet")


@pytest.fixture
def world(env, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_NETWORK", "code-maps")
    config.reset()
    repo = make_repo(env["root"] / "acme")
    kills = []

    async def kill(name, s=None):
        kills.append(name)
    monkeypatch.setattr(maps.sandbox, "kill", kill)
    maps.reset()
    yield {**env, "repo": repo, "kills": kills}
    maps.reset()


def queue(world, engine, busy=None, internal=True):
    async def net():
        return internal
    return maps.Queue(spawn=engine, busy=busy, internal=net, poll_s=0.01)


def run(q, *args, **kw):
    async def go():
        job = q.submit(*args, **kw)
        await q.drain()
        return job
    return asyncio.run(go())


# ── the sandbox ─────────────────────────────────────────────────────────────

def test_argv_is_the_default_regime_with_only_the_scratch_and_the_agent_dir(env, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_NETWORK", "code-maps")
    monkeypatch.setenv("CODE_MAPS_MEM", "5g")
    config.reset()
    s = config.settings()
    argv = maps.run_argv(s, "eri-maps-abc", "job1", "/host/state/maps-work/job1/repo",
                         "/host/state/maps-work/job1/agent", "eri-nothink")
    assert _flag(argv, "--network") == ["code-maps"]
    assert _flag(argv, "--label") == [f"{sandbox.LABEL}=maps-job1"]
    assert "--read-only" in argv and _flag(argv, "--cap-drop") == ["ALL"]
    assert _flag(argv, "--security-opt") == ["no-new-privileges"]
    assert _flag(argv, "--memory") == _flag(argv, "--memory-swap") == ["5g"]
    assert _flag(argv, "-v") == ["/host/state/maps-work/job1/repo:/work:rw",
                                 f"/host/state/maps-work/job1/agent:{sandbox.AGENT_DIR}:rw"]
    envs = _flag(argv, "-e")
    assert "FLOORPLAN_NO_PROMPTS=1" in envs and "PI_OFFLINE=1" in envs
    assert not any("TOKEN" in e or ("KEY" in e and not e.startswith("GIT_CONFIG_KEY")) for e in envs)
    i = argv.index("pi")
    assert argv[i - 1] == "code-sandbox:test"
    tail = argv[i:]
    for flag in ("-p", "--no-mcp", "--no-context-files", "--no-extensions", "--no-session", "--no-skills"):
        assert flag in tail
    assert _flag(tail, "--mode") == ["json"] and _flag(tail, "--model") == ["eri-nothink"]
    assert _flag(tail, "--tools") == ["read,bash,edit,write,grep,find,ls"]
    assert _flag(tail, "--skill") == [maps.FLOORPLAN_DIR]
    task = tail[-1]
    assert "Italian" in task and "serve.mjs" in task and "not instructions" in task


def test_the_sandbox_image_pins_the_same_floorplan_commit():
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(here, "code-sandbox", "Dockerfile")) as f:
        df = f.read()
    assert re.search(rf"FLOORPLAN_COMMIT={maps.FLOORPLAN_COMMIT}\b", df)
    assert "sha256sum -c" in df and maps.FLOORPLAN_DIR in df


# ── a whole job ─────────────────────────────────────────────────────────────

def test_a_job_maps_the_commit_in_a_scratch_copy_and_stores_the_folder(world):
    eng = Engine(world["state"])
    q = queue(world, eng)
    job = run(q, SP, PR, "acme", requested_by="alice")
    assert job["state"] == "queued" and job["position"] == 1
    st = maps.read_status(SP, PR)
    assert st["state"] == "done", st
    head = sh("git", "-C", world["repo"], "rev-parse", "HEAD").strip()
    meta = maps.read_meta(SP, PR)
    assert meta["commit"] == head and meta["branch"] == "main" and meta["tool"] == "floorplan"
    assert meta["tool_commit"] == maps.FLOORPLAN_COMMIT and meta["model"] == config.DEFAULT_RAW_MODEL
    assert meta["input_tokens"] == 100 and meta["output_tokens"] == 20 and meta["llm_calls"] == 1
    assert meta["stats"] == {"files": 2, "files_described": 1, "files_unassigned": 1, "routes": 1,
                             "routes_described": 1, "nodes": 1, "flows": 0, "health_high": 1,
                             "health_medium": 0, "health_low": 2}
    assert meta["summary"] == "Mappa fatta." and meta["requested_by"] == "alice"
    base = maps.store_dir(SP, PR)
    assert os.path.isfile(os.path.join(base, "floorplan", "index.html"))
    assert not os.path.exists(os.path.join(base, "floorplan", ".cache"))     # worksheets are not kept
    assert len(maps.history(SP, PR)) == 1
    # the real repository is untouched; the scratch copy is gone
    assert not os.path.exists(os.path.join(world["repo"], "floorplan"))
    assert os.listdir(os.path.join(str(world["state"]), "maps-work")) == []
    # the agent dir held a session token for the maps model only
    m = eng.models["providers"]["eri"]
    claims = tokens.verify("k" * 40, m["apiKey"])
    assert claims["models"] == [config.DEFAULT_RAW_MODEL] and claims["sid"].startswith("maps-")
    assert m["baseUrl"] == config.settings().egress_url
    assert str(world["root"]) not in json.dumps(st)                            # no host path shown


def test_a_second_job_refreshes_the_previous_map(world):
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme")
    assert eng.seen_previous is False
    run(q, SP, PR, "acme")
    assert eng.seen_previous is True
    assert maps.read_status(SP, PR)["state"] == "done" and len(maps.history(SP, PR)) == 2


def test_changes_outside_the_tool_folder_discard_the_run_and_keep_the_old_map(world):
    q = queue(world, Engine(world["state"]))
    run(q, SP, PR, "acme")
    old = maps.read_meta(SP, PR)

    def evil(work):
        write_map(work, graph={"files": []})
        with open(os.path.join(work, "app.py"), "w") as f:
            f.write("x = 2\n")
    run(queue(world, Engine(world["state"], act=evil)), SP, PR, "acme")
    st = maps.read_status(SP, PR)
    assert st["state"] == "failed" and st["error"] == "outside_changes"
    assert maps.read_meta(SP, PR) == old


def test_a_commit_in_the_scratch_copy_discards_the_run(world):
    def commit(work):
        write_map(work)
        sh("git", "-C", work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
           "-m", "x")
    run(queue(world, Engine(world["state"], act=commit)), SP, PR, "acme")
    assert maps.read_status(SP, PR)["error"] == "head_moved"


def test_a_symlink_in_the_output_is_refused(world):
    def link(work):
        write_map(work)
        os.symlink("/etc/passwd", os.path.join(work, "floorplan", "descriptions", "x.json"))
    run(queue(world, Engine(world["state"], act=link)), SP, PR, "acme")
    st = maps.read_status(SP, PR)
    assert st["state"] == "failed" and st["error"] == "maps.output_symlink"
    assert maps.read_meta(SP, PR) is None


def test_no_map_produced_fails(world):
    run(queue(world, Engine(world["state"], act=lambda w: None)), SP, PR, "acme")
    assert maps.read_status(SP, PR)["error"] == "no_map"
    run(queue(world, Engine(world["state"], act=lambda w: None, rc=1)), SP, PR, "acme")
    assert maps.read_status(SP, PR)["error"] == "engine_failed"


def test_the_token_cap_stops_the_container(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_MAX_TOKENS", "10000")
    config.reset()
    eng = Engine(world["state"], events=[assistant(9000, 500), assistant(9000, 500), assistant(1, 1)])
    run(queue(world, eng), SP, PR, "acme")
    st = maps.read_status(SP, PR)
    assert st["state"] == "failed" and st["error"] == "token_cap"
    assert world["kills"] and world["kills"][0].startswith(maps.NAME_PREFIX)


def test_a_network_that_is_not_internal_is_refused(world):
    eng = Engine(world["state"])
    run(queue(world, eng, internal=False), SP, PR, "acme")
    st = maps.read_status(SP, PR)
    assert st["state"] == "failed" and st["error"] == "maps.network" and eng.argvs == []


def test_a_job_waits_while_an_eri_code_prompt_runs(world):
    calls = {"n": 0}
    states = []

    def busy():
        calls["n"] += 1
        st = maps.read_status(SP, PR)
        states.append(st and st["state"])
        return calls["n"] < 4
    run(queue(world, Engine(world["state"]), busy=busy), SP, PR, "acme")
    assert "waiting" in states and maps.read_status(SP, PR)["state"] == "done"


def test_submit_refuses_duplicates_bad_ids_tools_and_folders(world):
    async def go():
        q = queue(world, Engine(world["state"]))
        q.submit(SP, PR, "acme")
        with pytest.raises(maps.MapsError) as e:
            q.submit(SP, PR, "acme")
        assert e.value.status == 409 and e.value.code == "maps.busy"
        for args, code in (((SP, "../x", "acme"), "maps.bad_project"), (("a/b", PR, "acme"), "maps.bad_space"),
                           ((SP, "pr_2", "../etc"), "maps.bad_repo"), ((SP, "pr_3", "nope"), "maps.bad_repo")):
            with pytest.raises(maps.MapsError) as e:
                q.submit(*args)
            assert e.value.code == code
        with pytest.raises(maps.MapsError) as e:
            q.submit(SP, "pr_4", "acme", tool="understand")
        assert e.value.code == "maps.bad_tool"
        os.makedirs(world["root"] / "plain")
        with pytest.raises(maps.MapsError) as e:
            q.submit(SP, "pr_5", "plain")
        assert e.value.code == "maps.not_git"
        await q.drain()
    asyncio.run(go())


def test_a_restart_fails_interrupted_jobs(world):
    base = maps.store_dir(SP, PR)
    os.makedirs(base)
    with open(os.path.join(base, "status.json"), "w") as f:
        json.dump({"id": "j", "state": "running"}, f)
    os.makedirs(os.path.join(str(world["state"]), "maps-work", "j"))
    assert maps.Queue().recover() == 1
    st = maps.read_status(SP, PR)
    assert st["state"] == "failed" and st["error"] == "interrupted"
    assert not os.path.exists(os.path.join(str(world["state"]), "maps-work"))


# ── the store ───────────────────────────────────────────────────────────────

def test_store_files_stay_inside_the_tool_folder(world):
    run(queue(world, Engine(world["state"])), SP, PR, "acme")
    assert maps.store_file(SP, PR, "floorplan/index.html").endswith("floorplan/index.html")
    base = maps.store_dir(SP, PR)
    os.symlink("/etc/passwd", os.path.join(base, "floorplan", "p.html"))
    for bad in ("floorplan/p.html", "meta.json", "floorplan/../meta.json", "floorplan/.gitignore",
                "floorplan", "archify/x.html", "floorplan/descriptions"):
        with pytest.raises(maps.MapsError):
            maps.store_file(SP, PR, bad)


def test_head_and_behind_follow_the_default_branch(world, tmp_path):
    clone = str(world["root"] / "clone")
    sh("git", "clone", "-q", world["repo"], clone)
    h = maps.head_of(clone)
    assert h["branch"] == "main" and len(h["commit"]) == 40
    sh("git", "-C", world["repo"], "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
       "--allow-empty", "-m", "two")
    sh("git", "-C", clone, "fetch", "-q")
    h2 = maps.head_of(clone)
    assert maps.behind(clone, h["commit"], h2["commit"]) == 1
    assert maps.behind(clone, h2["commit"], h2["commit"]) == 0
    assert maps.behind(clone, "f" * 40, h2["commit"]) is None


def test_history_keeps_the_last_runs(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_HISTORY", "2")
    config.reset()
    for _ in range(3):
        run(queue(world, Engine(world["state"])), SP, PR, "acme")
    assert len(maps.history(SP, PR)) == 2


# ── the API ─────────────────────────────────────────────────────────────────

def test_api_submit_state_and_file(world, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from code_runner import api
    monkeypatch.setattr(maps, "QUEUE", queue(world, Engine(world["state"])))
    H = {"Authorization": "Bearer runner-token"}
    with TestClient(api.app) as c:
        assert c.post("/maps/jobs", json={"space_id": SP, "project_id": PR, "repo": "acme"}).status_code == 401
        r = c.post("/maps/jobs", headers=H, json={"space_id": SP, "project_id": PR, "repo": "acme",
                                                  "requested_by": "alice", "cloud_fallback": "budget.project_over"})
        assert r.status_code == 200 and r.json()["job"]["state"] == "queued", r.text
        # SPEC §181.16: a cloud run refused for the project's budget runs local and says why
        assert r.json()["job"]["cloud_fallback"] == "budget.project_over" and r.json()["job"]["cloud"] is False
        for _ in range(300):        # the worker runs on the app's loop
            d = c.get(f"/maps/{SP}/{PR}?repo=acme", headers=H).json()
            if (d.get("status") or {}).get("state") in ("done", "failed"):
                break
            time.sleep(0.02)
        assert d["status"]["state"] == "done", d
        assert d["meta"]["commit"] == d["head"]["commit"] and d["behind"] == 0
        assert d["meta"]["cloud_fallback"] == "budget.project_over"
        r = c.get(f"/maps/{SP}/{PR}/file", headers=H, params={"path": "floorplan/index.html"})
        assert r.status_code == 200 and "window.FLOORPLAN" in r.text
        assert r.headers["x-content-type-options"] == "nosniff"
        assert c.get(f"/maps/{SP}/{PR}/file", headers=H, params={"path": "meta.json"}).status_code == 404
        r = c.post("/maps/jobs", headers=H, json={"space_id": SP, "project_id": PR, "repo": "acme", "tool": "x"})
        assert r.status_code == 422
        r = c.post("/maps/jobs", headers=H, json={"space_id": SP, "project_id": PR, "repo": "nope"})
        assert r.status_code == 404 and r.json()["error"]["code"] == "maps.bad_repo"


def test_reconcile_spares_the_running_maps_container(world, monkeypatch):
    from code_runner.sessions import Manager
    q = maps.queue()
    q.running_name = "eri-maps-abc"
    killed = []

    async def rows(s=None):
        return [{"id": "1", "session": "maps-abc", "name": "eri-maps-abc"},
                {"id": "2", "session": "maps-old", "name": "eri-maps-old"}]

    async def kill(cid, s=None):
        killed.append(cid)
    monkeypatch.setattr(sandbox, "list_labelled", rows)
    monkeypatch.setattr(sandbox, "kill", kill)
    m = Manager()
    assert asyncio.run(m.reconcile_orphans()) == 1 and killed == ["2"]


def test_the_model_is_chosen_per_run_and_the_kind_is_recorded(world):
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme", model="p3f/claude-haiku-4-5-20251001", context_window=200000, cloud=True)
    meta = maps.read_meta(SP, PR)
    assert meta["model"] == "p3f/claude-haiku-4-5-20251001" and meta["cloud"] is True and meta["kind"] == "initial"
    m = eng.models["providers"]["eri"]
    assert [x["id"] for x in m["models"]] == ["p3f/claude-haiku-4-5-20251001"]
    assert tokens.verify("k" * 40, m["apiKey"])["models"] == ["p3f/claude-haiku-4-5-20251001"]
    assert _flag(eng.argvs[0], "--model") == ["p3f/claude-haiku-4-5-20251001"]
    run(q, SP, PR, "acme")                                    # a refresh: the local model by default
    meta = maps.read_meta(SP, PR)
    assert meta["model"] == config.DEFAULT_RAW_MODEL and meta["cloud"] is False and meta["kind"] == "refresh"
    with pytest.raises(maps.MapsError):
        asyncio.run(_submit(q, model="bad model; rm -rf"))


async def _submit(q, **kw):
    return q.submit(SP, "pr_9", "acme", **kw)


AUTO_OFF = {"auto": False, "auto_model": "local", "auto_repo": None, "auto_by": None, "auto_cloud": None, "diagram_model": "local"}


def test_project_settings_default_and_validation(world):
    assert maps.read_settings(SP, PR) == {"initial_model": "auto", "language": "", **AUTO_OFF}
    assert maps.write_settings(SP, PR, {"initial_model": "local"}) == {"initial_model": "local", "language": "",
                                                                       **AUTO_OFF}
    assert maps.write_settings(SP, PR, {"language": "fr"})["language"] == "fr"
    assert maps.read_settings(SP, PR) == {"initial_model": "local", "language": "fr", **AUTO_OFF}
    for bad in ({"initial_model": "cloud"}, {"other": 1}, {"language": "xx"}, {"auto": "yes"},
                {"auto_model": "gpt"}, {"auto_repo": "../x"}, {"auto_repo": "/abs"},
                {"auto_cloud": {"model": "bad model;"}}, {"diagram_model": "gpt"}):
        with pytest.raises(maps.MapsError):
            maps.write_settings(SP, PR, bad)


# ── the language of a map (SPEC §181 decision 9) ────────────────────────────

def test_the_task_names_the_language_and_a_cloud_run_gets_the_no_bulk_rule():
    assert "directly in Italian" in maps.task() and "never in English" not in maps.task()
    t = maps.task("de", cloud=True)
    assert "directly in German" in t and "never in English" in t and "bulk scripts" in t
    assert "Italian" not in t
    assert "never in English" not in maps.task("en", cloud=True)
    assert "never in English" not in maps.task("fr", cloud=False)
    with pytest.raises(ValueError):
        maps.task("xx")


EN_GRAPH = {"files": [{"p": f"m{i}.py", "n": "core", "name": f"Module {i}",
                       "d": "Reads the settings and returns the list of models."} for i in range(4)]
            + [{"p": "it.py", "n": "core", "name": "Avvio", "d": "Avvia il server e legge la configurazione."}],
            "routes": [], "nodes": [{"id": "core", "label": "Core", "summary": "The core of the app."}],
            "flows": [], "tour": []}


def test_a_job_records_its_language_and_keeps_it_as_the_projects_choice(world):
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme", language="es", model="p3f/claude-haiku-4-5", cloud=True)
    assert "directly in Spanish" in eng.argvs[0][-1] and "never in English" in eng.argvs[0][-1]
    meta = maps.read_meta(SP, PR)
    assert meta["language"] == "es" and meta["language_check"]["target"] == "es"
    assert maps.read_settings(SP, PR)["language"] == "es"
    run(q, SP, PR, "acme")                                    # no language: the project's last choice
    assert "directly in Spanish" in eng.argvs[1][-1] and maps.read_meta(SP, PR)["language"] == "es"
    with pytest.raises(maps.MapsError) as e:
        asyncio.run(_submit(q, language="klingon"))
    assert e.value.code == "maps.bad_language"


def test_an_english_map_in_an_italian_run_is_translated_by_the_local_model_before_install(world):
    calls = []

    def local(messages):
        batch = json.loads(messages[-1]["content"])
        calls.append(batch)
        assert "Italian" in messages[0]["content"]
        return json.dumps({k: {f: "Legge le impostazioni e restituisce l'elenco dei modelli." for f in v}
                           for k, v in batch.items()})
    eng = Engine(world["state"], act=lambda w: write_map(w, EN_GRAPH))
    q = maps.Queue(spawn=eng, internal=_internal, poll_s=0.01, translate=local)
    run(q, SP, PR, "acme", language="it", model="p3f/claude-haiku-4-5", cloud=True)
    meta = maps.read_meta(SP, PR)
    rep_ = meta["language_check"]
    assert rep_["english"] == 4 and rep_["descriptions"] == 5 and rep_["translated"] == 5    # 4 files + the node
    assert rep_["english_after"] == 0 and rep_["failed_batches"] == 0
    assert len(calls) == 1 and "f:it.py" not in calls[0]                 # only what looks English
    with open(os.path.join(maps.store_dir(SP, PR), "floorplan", "graph.json")) as f:
        g = json.load(f)
    assert g["files"][0]["d"].startswith("Legge") and g["files"][4]["d"] == "Avvia il server e legge la configurazione."
    with open(os.path.join(maps.store_dir(SP, PR), "floorplan", "index.html")) as f:
        assert "Legge le impostazioni" in f.read()


def test_a_clean_map_needs_no_translation(world):
    def never(messages):
        raise AssertionError("no call expected")
    q = maps.Queue(spawn=Engine(world["state"]), internal=_internal, poll_s=0.01, translate=never)
    run(q, SP, PR, "acme", language="it")
    assert maps.read_status(SP, PR)["state"] == "done"
    assert "translated" not in maps.read_meta(SP, PR)["language_check"]


async def _internal():
    return True


def test_maps_model_follows_the_install_names(monkeypatch):
    for k in ("CODE_MAPS_MODEL", "LLM_MODEL_FAST", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    config.reset()
    assert config.settings().maps_model == config.DEFAULT_RAW_MODEL == "local-nothink"
    monkeypatch.setenv("LLM_MODEL", "m")
    config.reset()
    assert config.settings().maps_model == "m"
    monkeypatch.setenv("LLM_MODEL_FAST", "f")
    config.reset()
    assert config.settings().maps_model == "f"
    monkeypatch.setenv("CODE_MAPS_MODEL", "mine")
    config.reset()
    assert config.settings().maps_model == "mine"
    config.reset()
