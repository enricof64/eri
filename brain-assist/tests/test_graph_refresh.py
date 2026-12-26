# SPDX-License-Identifier: MPL-2.0
"""SPEC §854.14: a graph refresh asked by a person, approved on a card, queued for the host as ONE repository slug."""
import json
import os
import subprocess

import pytest

from conftest import bearer
from assist import approvals, graph_refresh

A = bearer("sbmcp_alice")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps([{"id": "eri", "has_graph": True}, {"id": "docs-site", "has_graph": False}, {"id": "../etc", "x": 1}]))
    monkeypatch.setenv("GRAPH_REFRESH_INDEX", str(idx))
    monkeypatch.setenv("GRAPH_REFRESH_QUEUE", str(tmp_path / "queue"))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    graph_refresh._ASKED.clear()
    cards.clear()

    async def create_custom(p, channel, session_id, kind, verb, arg, label, payload, title, body, source, **kw):
        cards.append({"kind": kind, "verb": verb, "arg": arg, "label": label, "payload": json.dumps(payload, sort_keys=True),
                      "owner": p.user_id, "title": title, "body": body, "id": f"ap{len(cards)}"})
        return {"status": "created", "row": {"id": f"ap{len(cards) - 1}"}}
    monkeypatch.setattr(approvals, "create_custom", create_custom)      # what the person would see on the card
    return tmp_path


cards = []


def test_off_without_a_queue(client, world, monkeypatch):
    monkeypatch.delenv("GRAPH_REFRESH_QUEUE")
    assert client.get("/v1/graphs/refresh", headers=A).json() == {"enabled": False, "repos": []}
    r = client.post("/v1/graphs/refresh", json={"repo": "eri"}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "graphs.refresh_off"


def test_only_known_repos_and_nothing_else_in_the_request(client, world):
    assert client.get("/v1/graphs/refresh", headers=A).json() == {"enabled": True, "repos": ["docs-site", "eri"]}   # the bad index row is dropped
    for bad in ("nope", "../etc", "eri/../x", "eri;rm", "", "ERI"):
        assert client.post("/v1/graphs/refresh", json={"repo": bad}, headers=A).status_code == 404, bad
    assert client.post("/v1/graphs/refresh", json={"repo": "eri", "cmd": "x"}, headers=A).status_code == 422
    assert not (world / "queue").exists()                                  # nothing is written before an approval


def test_the_card_comes_first_and_only_approval_queues_one_slug(client, world):
    r = client.post("/v1/graphs/refresh", json={"repo": "eri"}, headers=A)
    assert r.status_code == 202 and r.json()["status"] == "approval_pending"
    assert not (world / "queue").exists()
    row = cards[0]
    assert "spends LLM calls" in row["body"] and row["title"].startswith("Refresh the code graph")
    assert row["kind"] == "graph_refresh" and json.loads(row["payload"]) == {"op": "graph_refresh", "owner": "alice", "repo": "eri"}
    import asyncio
    ok, title, text = asyncio.run(graph_refresh.execute_approved(row))
    assert ok and "eri" in text
    req = json.loads((world / "queue" / "eri.req").read_text())
    assert set(req) == {"repo", "requested_by", "approval", "at"} and req["repo"] == "eri" and req["requested_by"] == "alice"
    # a payload altered after the card, another owner's card, or a repo that left the index: nothing is written
    for pl in ({"op": "graph_refresh", "owner": "bob", "repo": "docs-site"}, {"op": "graph_refresh", "owner": "alice", "repo": "../x"},
               {"op": "other", "owner": "alice", "repo": "docs-site"}):
        ok, _t, _x = asyncio.run(graph_refresh.execute_approved({**row, "payload": json.dumps(pl)}))
        assert not ok
    assert sorted(p.name for p in (world / "queue").iterdir()) == ["eri.req"]


def test_rate_limit(client, world, monkeypatch):
    monkeypatch.setenv("GRAPH_REFRESH_PER_HOUR", "1")
    assert client.post("/v1/graphs/refresh", json={"repo": "eri"}, headers=A).status_code == 202
    assert client.post("/v1/graphs/refresh", json={"repo": "docs-site"}, headers=A).status_code == 429


def run_consumer(world, update_body):
    upd = world / "update.sh"
    upd.write_text("#!/bin/bash\n" + update_body)
    upd.chmod(0o755)
    env = {**os.environ, "GRAPH_REFRESH_QUEUE": str(world / "queue"), "GRAPH_REFRESH_INDEX": str(world / "index.json"), "GRAPHIFY_UPDATE": str(upd)}
    return subprocess.run(["bash", os.path.join(ROOT, "scripts", "graphify", "graphify-refresh-queue.sh")], env=env, capture_output=True, text=True, timeout=60)


def test_the_host_consumer_runs_one_repo_per_request_and_rejects_the_rest(world):
    q = world / "queue"
    q.mkdir()
    (q / "eri.req").write_text(json.dumps({"repo": "eri", "cmd": "touch /tmp/never"}))      # extra fields are never read
    (q / "ghost.req").write_text("{}")                                                      # valid name, not in the index
    (q / "bad name.req").write_text("{}")                                                   # invalid name
    r = run_consumer(world, 'echo "$GRAPHIFY_ONLY" >> "$(dirname "$0")/ran"\n')
    assert r.returncode == 0, r.stderr
    assert (world / "ran").read_text().split() == ["eri"]                                   # only the known repository ran
    assert not (q / "eri.req").exists() and (q / "ghost.req.rejected").exists() and (q / "bad name.req.rejected").exists()
    # a failed or partial update keeps the request for the next run
    (q / "docs-site.req").write_text("{}")
    r = run_consumer(world, "exit 76\n")
    assert (q / "docs-site.req").exists() and "76" in r.stderr


def test_the_config_route_is_the_persons_own_session_too(client, world):
    from assist import spaces
    assert client.get("/v1/graphs/refresh", headers=A).status_code == 200
    # a work space's principal gets the same refusal as the POST
    import asyncio
    from assist.auth import Principal
    p = Principal("alice", ("alice",), "app-alice", "alice", unrestricted=True)
    with pytest.raises(Exception) as e:
        asyncio.run(graph_refresh.refresh_config(p))
    assert getattr(e.value, "code", "") == "graphs.personal_only"


def test_a_failing_request_waits_between_tries_and_is_set_aside_and_a_newer_request_is_not_lost(world):
    q = world / "queue"
    q.mkdir()
    (q / "eri.req").write_text("{}")
    env = {"GRAPH_REFRESH_MAX_TRIES": "2", "GRAPH_REFRESH_COOLDOWN_S": "3600"}

    def run(body, **extra):
        upd = world / "update.sh"
        upd.write_text("#!/bin/bash\n" + body)
        upd.chmod(0o755)
        e = {**os.environ, "GRAPH_REFRESH_QUEUE": str(q), "GRAPH_REFRESH_INDEX": str(world / "index.json"), "GRAPHIFY_UPDATE": str(upd), **env, **extra}
        return subprocess.run(["bash", os.path.join(ROOT, "scripts", "graphify", "graphify-refresh-queue.sh")], env=e, capture_output=True, text=True, timeout=60)
    r = run('echo run >> "$(dirname "$0")/ran"\nexit 1\n')
    assert (world / "ran").read_text().split() == ["run"] and (q / "eri.req").exists() and "try 1 of 2" in r.stderr
    run('echo run >> "$(dirname "$0")/ran"\nexit 1\n')                  # inside the cooldown: not tried again
    assert (world / "ran").read_text().split() == ["run"]
    run('echo run >> "$(dirname "$0")/ran"\nexit 1\n', GRAPH_REFRESH_COOLDOWN_S="0")
    assert len((world / "ran").read_text().split()) == 2
    r = run('echo run >> "$(dirname "$0")/ran"\nexit 1\n', GRAPH_REFRESH_COOLDOWN_S="0")   # two failures: set aside, not run
    assert len((world / "ran").read_text().split()) == 2 and (q / "eri.req.rejected").exists() and not (q / "eri.req").exists()
    # a request replaced while the update ran stays for the next round
    (q / "docs-site.req").write_text("{}")
    r = run('printf "{\\\"again\\\":1}" > "' + str(q) + '/docs-site.req.new"; mv "' + str(q) + '/docs-site.req.new" "' + str(q) + '/docs-site.req"\n')
    assert (q / "docs-site.req").exists() and "requested again meanwhile" in r.stderr
