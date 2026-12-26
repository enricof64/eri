# SPDX-License-Identifier: MPL-2.0
"""Regression guard on full-content artifact updates (SPEC §113).

Fictional user only: `alice`; generic document content.
"""
import json

import pytest

from conftest import bearer

from assist.artifacts import guard
from assist.artifacts.store import store

A = bearer("sbmcp_alice")

DOC = """# Release plan

## Scope
- Export to CSV and JSON
- Retry failed uploads up to 3 times
- Keep the original file next to the converted one

## Quality
| Metric | Target |
|---|---|
| Match rate | >= 0.9 |
| Manual fixes | <= 5% |

## Risks
- Rate limits of the storage API
- Large files over 2 GB
"""

# the same plan, reworded: nothing removed
REPHRASED = """# Release plan

## Scope
- Export as **CSV** and JSON files
- Retry the failed uploads up to 3 times
- Keep the original file beside the converted one

## Quality
| Metric | Target |
|---|---|
| Match rate | >= 0.9 |
| Manual fixes | <= 5% |

## Risks
- Rate limits of the storage API
- Large files over 2 GB
- New: slow networks
"""

# a rewrite that silently loses two points and a threshold
LOSSY = """# Release plan

## Scope
- Export to CSV and JSON
- Retry failed uploads up to 3 times

## Quality
| Metric | Target |
|---|---|
| Match rate | >= 0.9 |

## Risks
- Rate limits of the storage API
"""


@pytest.fixture
def users(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    guard.reset()
    yield fake
    guard.reset()


def turn(client, fake, args, **body):
    fake.llm_reply("", tool_calls=[("artifact", args)])
    fake.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": "change it", **body}, headers=A)
    assert r.status_code == 200, r.text
    tool_msgs = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"]
    return r.json(), tool_msgs[-1]["content"]


def make(client, fake):
    res, _ = turn(client, fake, {"action": "create", "type": "markdown", "title": "Plan",
                                 "content": DOC})
    return res["artifacts"][0]["id"], res["conversation_id"]


def latest(aid):
    return store().get(aid)["latest_version"]


# ── pure ────────────────────────────────────────────────────────────────────

def test_detects_drops():
    lost = guard.dropped("markdown", DOC, LOSSY)
    assert "Keep the original file next to the converted one" in lost
    assert "Large files over 2 GB" in lost
    assert any("Manual fixes" in x for x in lost)
    assert not any("Retry" in x for x in lost)


def test_ignores_rephrasing_and_additions():
    assert guard.dropped("markdown", DOC, REPHRASED) == []


def test_changed_number_is_a_drop():
    assert guard.dropped("markdown", DOC, DOC.replace("up to 3 times", "up to 5 times"))


def test_removed_section_does_not_account_for_items():
    new = LOSSY + ("\n## Rimosso (da approvare)\n- Keep the original file next to the converted one\n"
                   "- Large files over 2 GB\n- Manual fixes <= 5%\n")
    assert guard.dropped("markdown", DOC, new) == []        # verbatim text is still there...
    assert guard.graveyard("markdown", DOC, new) == ["rimosso (da approvare)"]   # ...and flagged
    assert guard.graveyard("markdown", DOC, "# T\n## Removed sections\n- x\n")
    assert guard.graveyard("markdown", DOC, DOC) == []
    assert guard.graveyard("markdown", "# T\n## Rimosso\n- x\n", "# T\n## Rimosso\n- x\n") == []


def test_coverage_table_and_code_fences_are_ignored():
    old = DOC + "\n## Richieste coperte\n\n| Richiesta | Dove | Esito |\n|---|---|---|\n| a | b | ✅ |\n"
    assert guard.dropped("markdown", old, DOC) == []
    assert guard.dropped("markdown", "# T\n```\n- not an item\n```\n", "# T\n") == []


def test_code_definitions():
    old = "def load():\n    pass\n\nclass Store:\n    pass\n\ndef save():\n    pass\n"
    assert guard.dropped("code", old, old.replace("def save():", "def write():")) == ["save"]
    assert guard.dropped("code", old, old + "\n# more\n") == []
    assert guard.dropped("html", "<h1>a</h1>", "") == []


def test_listing_is_capped():
    out = guard.listing([f"item {i} " + "x" * 300 for i in range(20)], cap=5)
    assert out.count("\n- ") == 5 and "15 more" in out and len(out) < 1200


# ── the tool ────────────────────────────────────────────────────────────────

def test_lossy_update_rejected_then_saved_and_recorded(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY},
                  conversation_id=cid)
    assert "NOT saved" in msg and "Large files over 2 GB" in msg and "old_text" in msg
    assert latest(aid) == 1
    # the same lossy rewrite again: saved, but the drops are recorded and reported
    res, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY},
                    conversation_id=cid)
    assert latest(aid) == 2 and res["artifacts"][0]["version"] == 2
    assert "WARNING" in msg and "Large files over 2 GB" in msg
    rec = store().get_review(aid, 2)["regression"]
    assert rec["count"] == 3 and rec["accepted"] is False and rec["base_version"] == 1


def test_rephrased_update_saved(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": REPHRASED},
                  conversation_id=cid)
    assert latest(aid) == 2 and "WARNING" not in msg
    assert store().get_review(aid, 2) is None


def test_old_text_edit_bypasses(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid,
                                  "old_text": "- Large files over 2 GB\n", "new_text": ""},
                  conversation_id=cid)
    assert latest(aid) == 2 and "NOT saved" not in msg


def test_allow_removals_needs_reason(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY,
                                  "allow_removals": True}, conversation_id=cid)
    assert "removed_reason" in msg and latest(aid) == 1
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY,
                                  "allow_removals": True,
                                  "removed_reason": "the user asked for a shorter plan"},
                  conversation_id=cid)
    assert latest(aid) == 2 and "WARNING" not in msg
    rec = store().get_review(aid, 2)["regression"]
    assert rec["accepted"] is True and "shorter" in rec["reason"]


def test_warn_mode_saves_at_once(client, users, monkeypatch):
    monkeypatch.setenv("ARTIFACT_REGRESSION_GUARD", "warn")
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY},
                  conversation_id=cid)
    assert latest(aid) == 2 and "WARNING" in msg


def test_guard_off(client, users, monkeypatch):
    monkeypatch.setenv("ARTIFACT_REGRESSION_GUARD", "off")
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY},
                  conversation_id=cid)
    assert latest(aid) == 2 and "WARNING" not in msg and store().get_review(aid, 2) is None


def test_description_prefers_targeted_edits():
    from assist.artifacts import tool
    assert "old_text + new_text" in tool.DESCRIPTION and "NEVER add a section" in tool.DESCRIPTION
    assert "allow_removals" in tool.PARAMETERS["properties"]


# ── the review sees what the previous version lost ─────────────────────────

LEDGER = json.dumps({"requirements": [{"req": "export to CSV", "weight": "normal",
                                       "quote": "csv"}]})
REVIEW_OK = json.dumps({"coverage": [{"req": "export to CSV", "where": "Scope", "status": "ok"}],
                        "gaps": []})


def test_review_on_update_gets_lost_items(client, users, monkeypatch):
    monkeypatch.setenv("QUALITY_LOOP", "1")
    monkeypatch.setenv("QUALITY_MIN_CHARS", "500")
    monkeypatch.setenv("ARTIFACT_REGRESSION_GUARD", "warn")
    users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown",
                                                  "title": "Plan", "content": DOC * 3})])
    users.llm_reply(LEDGER)
    users.llm_reply(REVIEW_OK)
    users.llm_reply("Done.")
    res = client.post("/v1/assist", json={"text": "a plan with csv export"}, headers=A).json()
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    v1 = client.get(f"/v1/artifacts/{aid}", headers=A).json()["content"]
    assert "## Richieste coperte" in v1
    # a full rewrite carrying the old table: the table is redone, lost items are requirements
    lossy = LOSSY * 3 + v1[v1.index("\n## Richieste coperte"):]
    n = len(users.llm_requests)
    users.llm_reply("", tool_calls=[("artifact", {"action": "update", "id": aid,
                                                  "content": lossy})])
    users.llm_reply(LEDGER)
    users.llm_reply(REVIEW_OK)
    users.llm_reply("revision too short")          # revision discarded (< 60% of the draft)
    users.llm_reply("Done.")
    client.post("/v1/assist", json={"text": "shorter please", "conversation_id": cid}, headers=A)
    review_req = users.llm_requests[n + 2]["messages"][1]["content"]
    assert "Mantenere dalla versione precedente: Large files over 2 GB" in review_req
    assert "| Richiesta |" not in review_req.split("DRAFT:")[1]     # stale table stripped
    v2 = client.get(f"/v1/artifacts/{aid}", headers=A).json()["content"]
    assert v2.count("## Richieste coperte") == 1
    assert "★ Mantenere dalla versione precedente: Large files over 2 GB" in v2


# ── big shrink, read with offset, outline in the context line ───────────────

LONG = "# Notes\n\n" + "\n\n".join(f"Paragraph {i}: " + "lorem ipsum dolor sit amet " * 8
                                   for i in range(12))


def test_shrink_detected_without_items():
    assert guard.shrunk("markdown", LONG, LONG[:len(LONG) // 3]) is not None
    assert guard.shrunk("markdown", LONG, LONG[:int(len(LONG) * 0.8)]) is None
    assert guard.shrunk("markdown", "# short\n\ntext", "# short") is None      # small doc
    declared = LONG[:len(LONG) // 3] + "\n\n## Rimosso (da approvare)\n- paragraphs 4-11\n"
    assert guard.shrunk("markdown", LONG, declared) is not None     # no exemption


def test_big_shrink_rejected_once(client, users):
    res, _ = turn(client, users, {"action": "create", "type": "markdown", "title": "Notes",
                                  "content": LONG})
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LONG[:600]},
                  conversation_id=cid)
    assert "NOT saved" in msg and "% as long" in msg and latest(aid) == 1


def test_read_with_offset(client, users, monkeypatch):
    from assist.artifacts import tool
    monkeypatch.setattr(tool, "READ_CHARS", 500)
    res, _ = turn(client, users, {"action": "create", "type": "markdown", "title": "Notes",
                                  "content": LONG})
    aid, cid = res["artifacts"][0]["id"], res["conversation_id"]
    _, msg = turn(client, users, {"action": "read", "id": aid}, conversation_id=cid)
    assert "offset=500" in msg and LONG[:500] in msg
    _, msg = turn(client, users, {"action": "read", "id": aid, "offset": 500},
                  conversation_id=cid)
    assert LONG[500:1000] in msg and "from 500" in msg


def test_context_line_outline_for_long_documents(client, users, monkeypatch):
    from assist.artifacts import tool
    monkeypatch.setattr(tool, "HISTORY_CHARS", 200)
    res, _ = turn(client, users, {"action": "create", "type": "markdown", "title": "Plan",
                                  "content": DOC})
    line = tool.context_line(res["conversation_id"])
    assert "sections: Release plan · Scope · Quality · Risks" in line and "action=read" in line


def test_rejected_then_resubmitted_in_the_same_turn(client, users):
    """The identical re-submit (a different result) is not counted as a duplicate
    by the loop guard, so the artifact tool stays usable for the edit after it."""
    aid, cid = make(client, users)
    u = {"action": "update", "id": aid, "content": LOSSY}
    users.llm_reply("", tool_calls=[("artifact", u)])
    users.llm_reply("", tool_calls=[("artifact", u)])
    users.llm_reply("", tool_calls=[("artifact", {"action": "update", "id": aid,
                                                  "old_text": "Rate limits", "new_text": "Quotas"})])
    users.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": "shorter", "conversation_id": cid}, headers=A)
    # SPEC §116: the saved rewrite and the edit after it are ONE version of the turn
    assert r.status_code == 200 and latest(aid) == 2
    assert store().version(aid, 2)["edits"] == 2 and "Quotas" in store().version(aid)["content"]
    assert "Mi sono fermato" not in r.json().get("text", "")


# ── removal means removal; restore ─────────────────────────────────────────

def test_removal_with_old_text_really_removes(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid,
                                  "old_text": "## Risks\n- Rate limits of the storage API\n"
                                              "- Large files over 2 GB\n", "new_text": ""},
                  conversation_id=cid)
    st = store()
    assert latest(aid) == 2
    assert "Large files over 2 GB" not in st.version(aid, 2)["content"]
    assert "Rimosso" not in st.version(aid, 2)["content"]
    assert "Large files over 2 GB" in st.version(aid, 1)["content"]      # previous version intact


def test_appended_removed_section_refused_every_time(client, users):
    aid, cid = make(client, users)
    for _ in range(2):                    # not "once": the section is never accepted
        _, msg = turn(client, users, {
            "action": "update", "id": aid, "content": LOSSY + "\n## Rimosso (da approvare)\n"
            "- Large files over 2 GB\n", "allow_removals": True, "removed_reason": "asked"},
            conversation_id=cid)
        assert "NOT saved" in msg and "restates removed content" in msg
        assert latest(aid) == 1
    _, msg = turn(client, users, {"action": "update", "id": aid,
                                  "old_text": "- Large files over 2 GB\n",
                                  "new_text": "\n## Removed sections\n- Large files over 2 GB\n"},
                  conversation_id=cid)
    assert "NOT saved" in msg and latest(aid) == 1


def test_accepted_removal_tells_where_the_old_text_is(client, users):
    aid, cid = make(client, users)
    _, msg = turn(client, users, {"action": "update", "id": aid, "content": LOSSY,
                                  "allow_removals": True, "removed_reason": "shorter plan"},
                  conversation_id=cid)
    assert latest(aid) == 2 and "v1 still has the old text" in msg and "action=restore" in msg
    assert "Large files over 2 GB" not in store().version(aid, 2)["content"]


def test_restore_version(client, users):
    aid, cid = make(client, users)
    turn(client, users, {"action": "update", "id": aid, "content": LOSSY,
                         "allow_removals": True, "removed_reason": "shorter plan"},
         conversation_id=cid)
    _, msg = turn(client, users, {"action": "restore", "id": aid, "version": 1},
                  conversation_id=cid)
    st = store()
    assert latest(aid) == 3 and "restored" in msg
    assert st.version(aid, 3)["content"] == st.version(aid, 1)["content"]
    assert "Large files over 2 GB" not in st.version(aid, 2)["content"]   # history untouched
    _, msg = turn(client, users, {"action": "restore", "id": aid, "version": 9},
                  conversation_id=cid)
    assert "no v9" in msg
