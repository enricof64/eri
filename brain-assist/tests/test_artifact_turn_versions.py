# SPDX-License-Identifier: AGPL-3.0-only
"""One artifact version per turn (SPEC §116).

Fictional user only: `alice`; generic document content.
"""
import pytest

from conftest import bearer

from assist import config, steps
from assist.artifacts import guard, tool
from assist.artifacts.store import store
from test_artifact_guard import DOC, LOSSY, make

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    guard.reset()
    yield fake
    guard.reset()


@pytest.fixture(autouse=True)
def long_turns(monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "30")
    config.reset()
    yield
    config.reset()


def many(client, fake, calls, cid, text="revise it"):
    """One turn running the given artifact calls in order; the tool results."""
    for args in calls:
        fake.llm_reply("", tool_calls=[("artifact", args)])
    fake.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": text, "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    msgs = [m["content"] for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"]
    return r.json(), msgs[-len(calls):]


def versions(aid):
    return [v["version"] for v in store().versions(aid)]


def edit(aid, old, new):
    return {"action": "update", "id": aid, "old_text": old, "new_text": new}


EDITS = [("CSV", "CSV files"), ("3 times", "4 times"), ("original file", "source file"),
         ("Match rate", "Match ratio"), ("Manual fixes", "Hand fixes"), ("Rate limits", "Quotas"),
         ("2 GB", "4 GB"), ("Release plan", "Rollout plan"), ("## Risks", "## Known risks")]


def test_edits_in_one_turn_make_one_version(client, users):
    aid, cid = make(client, users)
    res, msgs = many(client, users, [edit(aid, o, n) for o, n in EDITS], cid)
    assert versions(aid) == [1, 2]
    v2 = store().version(aid, 2)
    assert v2["edits"] == len(EDITS)
    for _, n in EDITS:
        assert n in v2["content"]
    assert store().version(aid, 1)["content"] == DOC          # the earlier turn's version is untouched
    # every edit got its own result: progress for the loop guard (§113.6)
    assert len(set(msgs)) == len(msgs) and "Mi sono fermato" not in res.get("text", "")
    assert "edit 2 in this turn" in msgs[1] and f"edit {len(EDITS)} in this turn" in msgs[-1]
    # one card per version under the answer
    assert [(a["id"], a["version"]) for a in res["artifacts"]] == [(aid, 2)]
    # the next turn: a new version
    many(client, users, [edit(aid, "Quotas", "API quotas")], cid)
    assert versions(aid) == [1, 2, 3] and store().version(aid, 3)["edits"] in (None, 1)


def test_create_then_edit_in_the_same_turn_is_v1(client, users):
    _, cid = make(client, users)
    res, msgs = many(client, users, [
        {"action": "create", "type": "markdown", "title": "Notes", "content": "# Notes\n\n- one\n"},
        {"action": "update", "title": "Notes", "old_text": "one", "new_text": "two"}], cid)
    notes = [a for a in res["artifacts"] if a["title"] == "Notes"]
    assert len(notes) == 1 and notes[0]["version"] == 1 and "edit 2" in msgs[1]
    assert versions(notes[0]["id"]) == [1]
    assert store().version(notes[0]["id"])["content"].endswith("- two\n")


def test_lossy_rewrite_after_an_edit_is_checked_against_the_start_of_the_turn(client, users):
    aid, cid = make(client, users)
    lossy = LOSSY.replace("Rate limits", "Quotas")
    _, msgs = many(client, users, [edit(aid, "Rate limits", "Quotas"),
                                   {"action": "update", "id": aid, "content": lossy}], cid)
    assert "NOT saved" in msgs[1] and "Large files over 2 GB" in msgs[1]
    assert versions(aid) == [1, 2] and "Large files over 2 GB" in store().version(aid)["content"]


def test_in_turn_rewrites_cannot_launder_drops(client, users):
    """Rewrite A drops items (rejected, then saved on the re-submit); rewrite B
    compared with A alone would look clean, but the baseline is v1."""
    aid, cid = make(client, users)
    a = {"action": "update", "id": aid, "content": LOSSY}
    b = {"action": "update", "id": aid, "content": LOSSY + "- Slow networks\n"}
    res, msgs = many(client, users, [a, a, b, b], cid)
    assert "NOT saved" in msgs[0] and "WARNING" in msgs[1]
    assert "NOT saved" in msgs[2] and "Large files over 2 GB" in msgs[2]
    assert "WARNING" in msgs[3] and "Large files over 2 GB" in msgs[3]
    assert versions(aid) == [1, 2] and store().version(aid)["content"].endswith("Slow networks\n")
    rec = store().get_review(aid, 2)["regression"]
    assert rec["base_version"] == 1 and rec["count"] == 3
    assert "Mi sono fermato" not in res.get("text", "")


def test_reject_resubmit_then_edit_and_restore_in_one_turn(client, users):
    aid, cid = make(client, users)
    a = {"action": "update", "id": aid, "content": LOSSY}
    _, msgs = many(client, users, [a, a, edit(aid, "Rate limits", "Quotas"),
                                   {"action": "update", "id": aid,
                                    "content": DOC.replace("Rate limits", "Quotas")}], cid)
    assert "NOT saved" in msgs[0] and "WARNING" in msgs[1] and "edit 2" in msgs[2]
    assert "NOT saved" not in msgs[3] and "WARNING" not in msgs[3]
    assert versions(aid) == [1, 2] and store().version(aid, 2)["edits"] == 3
    # the restoring rewrite measured against v1 lost nothing: the regression entry is gone
    assert (store().get_review(aid, 2) or {}).get("regression") is None


def test_version_per_turn_can_be_turned_off(client, users, monkeypatch):
    monkeypatch.setenv("ARTIFACT_VERSION_PER_TURN", "0")
    aid, cid = make(client, users)
    many(client, users, [edit(aid, "CSV", "TSV"), edit(aid, "JSON", "XML")], cid)
    assert versions(aid) == [1, 2, 3]


def test_cap_prunes_the_oldest_but_v1(client, users, monkeypatch):
    monkeypatch.setenv("ARTIFACT_MAX_VERSIONS", "3")
    aid, cid = make(client, users)
    for o, n in EDITS[:5]:
        _, msgs = many(client, users, [edit(aid, o, n)], cid)
        assert "NOT saved" not in msgs[0], msgs[0]
    assert versions(aid) == [1, 5, 6]
    assert store().version(aid, 1)["content"] == DOC and "Hand fixes" in store().version(aid)["content"]


def test_latest_number_is_not_cached_while_amendable(client, users):
    aid, cid = make(client, users)
    r = client.get(f"/v1/artifacts/{aid}/render?version=1", headers=A)
    assert r.headers["cache-control"] == "no-store"
    meta = client.get(f"/v1/artifacts/{aid}", headers=A).json()["versions"][0]
    assert meta["edits"] == 1 and meta["updated_at"] == meta["created_at"]


def test_description_says_keep_the_same_artifact():
    d = tool.DESCRIPTION
    assert "folded into ONE version" in d and "Never create a new artifact" in d


def test_loop_guard_sees_amends_as_progress():
    g = steps.LoopGuard()
    for k in range(2, 12):
        args = {"action": "update", "id": "art_x", "old_text": f"a{k}", "new_text": f"b{k}"}
        res = f"Artifact art_x v2 updated (edit {k} in this turn, folded into the same version)."
        assert g.observe("artifact", args, res) is None
    assert not g.blocked("artifact")
    # the same result text for every edit would have looked like a loop
    g = steps.LoopGuard()
    flagged = [g.observe("artifact", {"action": "update", "old_text": f"a{k}"}, "updated v2.")
               for k in range(6)]
    assert any(flagged)
