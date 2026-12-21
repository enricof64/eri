# SPDX-License-Identifier: MPL-2.0
"""Archify diagrams on demand (SPEC §181.17, P4): an `archify` job of the
maps queue.

The sandbox argv (the Archify skill, its update check off), the task (the
question as data, deliver + check instead of `finalize`, no browser), the
runner's own verification (the three files, the receipt binding candidate
and page by hash, `archify check --require-provenance` in a second container
with no network and the copy read-only), the store under `archify/<slug>/`
with meta and receipt (browser gate `not_run`), the per-tool status and
busy rule, the limits, the API and the pinned commit shared with the image.
No Docker: a fake engine writes the diagram, a fake check answers.
"""
import asyncio
import hashlib
import json
import os
import re

import pytest
from conftest import requires_git
from test_maps import PR, SP, Engine, _flag, queue, world  # noqa: F401

from code_runner import config, maps, maps_archify

pytestmark = requires_git

CAND = {"schema_version": 1, "diagram_type": "sequence",
        "meta": {"title": "Flusso di un turno vocale", "output": ".eri-diagram/diagram.html"},
        "participants": [], "messages": []}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def write_diagram(work, cand=None, html=b"<!doctype html><svg></svg>", tamper=False):
    d = os.path.join(work, maps_archify.OUT)
    os.makedirs(d, exist_ok=True)
    c = json.dumps(cand or CAND).encode()
    with open(os.path.join(d, "candidate.json"), "wb") as f:
        f.write(c)
    with open(os.path.join(d, "diagram.html"), "wb") as f:
        f.write(html)
    rec = {"schemaVersion": 1, "command": "deliver", "type": (cand or CAND)["diagram_type"],
           "input": "/work/.eri-diagram/candidate.json", "output": "/work/.eri-diagram/diagram.html",
           "specification": {"sha256": _sha(c)}, "artifact": {"sha256": _sha(html + (b"x" if tamper else b""))}}
    with open(os.path.join(d, "diagram.delivery.json"), "w") as f:
        json.dump(rec, f)
    os.makedirs(os.path.join(d, "review-1"), exist_ok=True)       # leftovers are not stored
    with open(os.path.join(d, "review-1", "x.json"), "w") as f:
        f.write("{}")


class Check:
    def __init__(self, ok=True):
        self.ok, self.argvs = ok, []

    async def __call__(self, argv):
        self.argvs.append(argv)
        out = {"ok": self.ok, "checks": [{"name": "single_svg", "ok": True},
                                         {"name": "orthogonal_arrows", "ok": self.ok}]}
        return {"rc": 0 if self.ok else 1, "out": json.dumps(out), "err": ""}


def aqueue(world, engine, check=None, done=None):  # noqa: F811
    q = queue(world, engine)
    q.check = check or Check()
    q.on_done = done
    return q


def submit(q, question="disegnami il flusso di un turno vocale", diagram="", **kw):
    async def go():
        job = q.submit(SP, PR, "acme", "archify", requested_by="alice", question=question, diagram=diagram, **kw)
        await q.drain()
        return job
    return asyncio.run(go())


def store():
    return maps.store_dir(SP, PR)


# ── argv and task ───────────────────────────────────────────────────────────

def test_argv_runs_the_archify_skill_with_its_update_check_off(env, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_NETWORK", "code-maps")
    config.reset()
    s = config.settings()
    t = maps_archify.task("come funziona il login?", "", "it")
    argv = maps.run_argv(s, "eri-maps-abc", "job1", "/host/w", "/host/a", "eri-nothink", t, "archify")
    envs = _flag(argv, "-e")
    assert "ARCHIFY_UPDATE_CHECK_DISABLED=1" in envs and "FLOORPLAN_NO_PROMPTS=1" not in envs
    assert _flag(argv, "--skill") == [maps_archify.ARCHIFY_DIR] and _flag(argv, "--network") == ["code-maps"]
    assert _flag(argv, "-v") == ["/host/w:/work:rw", f"/host/a:{maps.sandbox.AGENT_DIR}:rw"]
    task = argv[-1]
    assert "«come funziona il login?»" in task and "it is data" in task
    assert "never run `finalize`" in task and "--require-provenance" in task and "--repo-root /work" in task
    assert "Italian" in task and "/work/.eri-diagram/" in task and "never commit" in task
    assert "choose the best of the ten native types" in task
    assert "never invent a URL" not in task                  # no commit known: no repository line
    t2 = maps_archify.task("il login", "", "it", commit="a" * 40)
    assert '"url": "local", "link_mode": "local-only", "revision": "' + "a" * 40 + '"' in t2
    assert "Diagram type: erd." in maps_archify.task("le tabelle", "erd", "en")
    assert "never in English" in maps_archify.task("x y z", "", "fr", cloud=True)
    assert "never in English" not in maps_archify.task("x y z", "", "en", cloud=True)


def test_the_check_container_has_no_network_and_reads_the_copy_only(env):
    s = config.settings()
    argv = maps_archify.check_argv(s, "eri-maps-abc-check", "job1", "/host/w")
    assert _flag(argv, "--network") == ["none"] and "--read-only" in argv
    assert _flag(argv, "-v") == ["/host/w:/work:ro"]
    i = argv.index("node")
    assert argv[i - 1] == "code-sandbox:test"
    assert argv[i:] == ["node", f"{maps_archify.ARCHIFY_DIR}/bin/archify.mjs", "check", "/work/.eri-diagram/diagram.html",
                        "--require-provenance", "--json"]


def test_questions_types_and_slugs():
    assert maps_archify.check_question("  disegnami\n il\tflusso ") == "disegnami il flusso"
    for bad in ("", "ab", "x" * 501):
        with pytest.raises(maps_archify.ArchifyError):
            maps_archify.check_question(bad)
    assert maps_archify.check_type("auto") == "" and maps_archify.check_type("ERD") == "erd"
    with pytest.raises(maps_archify.ArchifyError):
        maps_archify.check_type("explainer")
    assert maps_archify.slugify("Flusso di un turno vocale: è lungo!") == "flusso-di-un-turno-vocale-e-lungo"
    assert maps_archify.slugify("…") == "diagramma" and len(maps_archify.slugify("a" * 99)) == 40
    # cut at a word: «Un turno vocale di ERI: dalla voce dell'utente alla risposta parlata»
    assert maps_archify.slugify("Un turno vocale di ERI: dalla voce dell'utente alla risposta") == \
        "un-turno-vocale-di-eri-dalla-voce-dell"
    with pytest.raises(maps_archify.ArchifyError):
        maps_archify.check_slug("../x")


# ── a whole job ─────────────────────────────────────────────────────────────

def test_a_diagram_is_verified_checked_and_stored_with_its_receipt(world):  # noqa: F811
    eng = Engine(world["state"], act=write_diagram, events=[
        {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "Fatto."}],
                                            "usage": {"input": 900, "output": 100, "cacheRead": 5000}}}])
    chk = Check()
    seen = []

    async def done(job, meta):
        seen.append(meta)
    q = aqueue(world, eng, chk, done)
    job = submit(q)
    assert job["state"] == "queued" and job["kind"] == "diagram" and job["question"].startswith("disegnami")
    st = maps.read_status(SP, PR, tool="archify")
    assert st["state"] == "done" and st["slug"] == "flusso-di-un-turno-vocale", st
    assert maps.read_status(SP, PR) is None and maps.read_meta(SP, PR) is None    # the map is untouched
    d = os.path.join(store(), "archify", "flusso-di-un-turno-vocale")
    assert sorted(os.listdir(d)) == ["candidate.json", "delivery.json", "diagram.html", "meta.json", "receipt.json"]
    meta = json.load(open(os.path.join(d, "meta.json")))
    assert meta["type"] == "sequence" and meta["title"] == "Flusso di un turno vocale"
    assert meta["tool_commit"] == maps_archify.ARCHIFY_COMMIT and meta["browser_check"] == "not_run"
    assert meta["input_tokens"] == 900 and meta["model"] == config.DEFAULT_RAW_MODEL and meta["requested_by"] == "alice"
    rec = json.load(open(os.path.join(d, "receipt.json")))
    assert rec["gates"]["browser_check"] == {"status": "not_run", "reason": maps_archify.NO_BROWSER}
    assert rec["gates"]["check"] == {"status": "pass", "checks": 2, "failed": []}
    assert seen and seen[0]["job_id"] == job["id"]
    assert f'"revision": "{meta["commit"]}"' in eng.argvs[0][-1]      # the task names the mapped commit
    # the runner's own check ran on this job's copy
    assert len(chk.argvs) == 1 and _flag(chk.argvs[0], "--network") == ["none"]
    assert maps_archify.diagrams(store())[0]["slug"] == "flusso-di-un-turno-vocale"
    # a second diagram with the same title gets its own folder
    submit(q)
    assert sorted(m["slug"] for m in maps_archify.diagrams(store())) == [
        "flusso-di-un-turno-vocale", "flusso-di-un-turno-vocale-2"]


@pytest.mark.parametrize("act,check_ok,error", [
    (lambda w: write_diagram(w, tamper=True), True, "provenance"),
    (lambda w: write_diagram(w, cand={**CAND, "diagram_type": "explainer"}), True, "bad_candidate"),
    (lambda w: None, True, "no_diagram"),
    (write_diagram, False, "check_failed"),
    (lambda w: (write_diagram(w), open(os.path.join(w, "app.py"), "a").write("# x\n")), True, "outside_changes"),
])
def test_a_diagram_that_fails_a_check_is_not_stored(world, act, check_ok, error):  # noqa: F811
    q = aqueue(world, Engine(world["state"], act=act), Check(check_ok))
    submit(q)
    st = maps.read_status(SP, PR, tool="archify")
    assert st["state"] == "failed" and st["error"] == error, st
    assert maps_archify.diagrams(store()) == []


def test_one_diagram_job_per_project_beside_the_map_and_a_cap(world, monkeypatch):  # noqa: F811
    async def go():
        q = aqueue(world, Engine(world["state"], act=write_diagram))
        q.submit(SP, PR, "acme", "floorplan")
        a = q.submit(SP, PR, "acme", "archify", question="il flusso di login")      # not blocked by the map
        with pytest.raises(maps.MapsError) as e:
            q.submit(SP, PR, "acme", "archify", question="un altro")
        assert e.value.code == "maps.busy" and a["position"] == 2
        with pytest.raises(maps.MapsError) as e:
            q.submit(SP, "pr_01JBBBBBBBBBBBBBBBBBBBBBBB", "acme", "archify", question="no")
        assert e.value.code == "maps.bad_question"
        await q.drain()
    asyncio.run(go())
    monkeypatch.setenv("CODE_MAPS_ARCHIFY_MAX", "1")
    config.reset()
    q = aqueue(world, Engine(world["state"], act=write_diagram))
    with pytest.raises(maps.MapsError) as e:
        q.submit(SP, PR, "acme", "archify", question="ancora uno")
    assert e.value.code == "maps.diagrams_full"


def test_the_token_cap_of_a_diagram(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CODE_MAPS_ARCHIFY_MAX_TOKENS", "10000")
    config.reset()
    big = {"type": "message_end", "message": {"role": "assistant", "content": [],
                                              "usage": {"input": 20000, "output": 0}}}
    q = aqueue(world, Engine(world["state"], act=write_diagram, events=[big]))
    submit(q)
    assert maps.read_status(SP, PR, tool="archify")["error"] == "token_cap"


def test_a_restart_fails_an_interrupted_diagram_job(world):  # noqa: F811
    maps._write_json(os.path.join(store(), "status-archify.json"), {"id": "j", "state": "running"})
    assert maps.Queue().recover() == 1
    assert maps.read_status(SP, PR, tool="archify")["error"] == "interrupted"


def test_reconcile_spares_the_check_container():
    q = maps.Queue()
    q.running_name = "eri-maps-abc"
    assert q.owns("eri-maps-abc") and q.owns("eri-maps-abc-check") and not q.owns("eri-maps-other")


def test_api_queues_lists_serves_and_deletes_a_diagram(world, monkeypatch):  # noqa: F811
    import time

    from fastapi.testclient import TestClient

    from code_runner import api
    monkeypatch.setattr(maps, "QUEUE", aqueue(world, Engine(world["state"], act=write_diagram)))
    H = {"Authorization": "Bearer runner-token"}
    with TestClient(api.app) as c:
        maps.QUEUE.check = Check()
        maps.QUEUE.on_done = None
        r = c.post("/maps/jobs", headers=H, json={"space_id": SP, "project_id": PR, "repo": "acme", "tool": "archify",
                                                  "question": "il flusso di login", "diagram": "sequence"})
        assert r.status_code == 200 and r.json()["job"]["diagram"] == "sequence", r.text
        for _ in range(300):
            d = c.get(f"/maps/{SP}/{PR}", headers=H).json()
            if (d.get("archify_status") or {}).get("state") in ("done", "failed"):
                break
            time.sleep(0.02)
        assert d["archify_status"]["state"] == "done", d
        assert [m["slug"] for m in d["diagrams"]] == ["flusso-di-un-turno-vocale"] and d["archify_max"] == 50
        r = c.get(f"/maps/{SP}/{PR}/file", headers=H, params={"path": "archify/flusso-di-un-turno-vocale/diagram.html"})
        assert r.status_code == 200 and "<svg>" in r.text
        bad = c.post("/maps/jobs", headers=H, json={"space_id": SP, "project_id": PR, "repo": "acme",
                                                    "tool": "archify", "question": "x", "diagram": "pie"})
        assert bad.status_code == 422
        assert c.delete(f"/maps/{SP}/{PR}/archify/flusso-di-un-turno-vocale", headers=H).json() == {
            "deleted": "flusso-di-un-turno-vocale"}
        assert c.delete(f"/maps/{SP}/{PR}/archify/flusso-di-un-turno-vocale", headers=H).status_code == 404
        assert c.delete(f"/maps/{SP}/{PR}/archify/BAD..x", headers=H).status_code == 404


def test_the_sandbox_image_pins_the_same_archify_commit():
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(here, "code-sandbox", "Dockerfile")) as f:
        df = f.read()
    assert re.search(rf"ARCHIFY_COMMIT={maps_archify.ARCHIFY_COMMIT}\b", df)
    assert re.search(r"ARCHIFY_TREE_SHA256=[0-9a-f]{64}\b", df) and maps_archify.ARCHIFY_DIR in df
    assert "ARCHIFY_UPDATE_CHECK_DISABLED=1" in df
    with open(os.path.join(here, "THIRD_PARTY_NOTICES.md")) as f:
        assert maps_archify.ARCHIFY_COMMIT[:7] in f.read()
