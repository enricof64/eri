# SPDX-License-Identifier: AGPL-3.0-only
"""Procedural memory (SPEC §159): ERI writes its own skills — the `save_skill`
tool and its gate, the prompt (listed from the next day, at the end), usage
and stale flags, versions and undo, export, candidates from another agent,
the end-of-conversation review and «Non va». Fictional people only."""
import asyncio
import io
import json
import time
import zipfile

import pytest

from assist import memory_end, skills
from assist.feedback import diagnose
from assist.skills import learn
from conftest import bearer

HA, HB = bearer("sbmcp_alice"), bearer("sbmcp_bob")
BODY = ("## When to use\nThe user asks for the monthly expense report.\n\n## Steps\n1. task_list the "
        "receipts.\n2. Sum by category.\n\n## Checks\n- Totals match the bank export.\n\n## Pitfalls\n- "
        "Refunds are negative.")


@pytest.fixture
def people(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    learn.STATS.update({k: 0 for k in learn.STATS})
    skills.reset_day_scores()
    yield fake


def _save(**kw):
    args = {"name": "Monthly expense report", "description": "Use when the user asks for the monthly "
            "expense report. Sums receipts by category.", "body": BODY, "why": "task"}
    args.update(kw)
    return learn.save("alice", **args)


def _system(client, fake, h=HA, text="ciao"):
    fake.llm_reply("ok")
    assert client.post("/v1/assist", headers=h, json={"text": text}).status_code == 200
    return fake.llm_requests[-1]["messages"][0]["content"]


def _age(sid, days):
    skills.store().exec("UPDATE skills SET created_at = created_at - ? WHERE id=?", (days * 86400, sid))


# ── the tool and the gate ───────────────────────────────────────────────────

def test_save_skill_tool_creates_a_learned_procedure(client, people):
    people.llm_reply("", tool_calls=[("save_skill", {
        "name": "Monthly expense report", "description": "Use when the user asks for the monthly report.",
        "body": BODY, "why": "explicit"})])
    people.llm_reply("Fatto.")
    r = client.post("/v1/assist", headers=HA, json={"text": "ricordati come si fa il report spese"})
    assert r.status_code == 200, r.text
    tool_msg = next(m for m in people.llm_requests[-1]["messages"] if m.get("role") == "tool")
    assert "Saved the new procedure «Monthly expense report»" in tool_msg["content"]
    assert "Studio → Skill" in tool_msg["content"]
    mine = client.get("/v1/skills", headers=HA).json()
    s = next(x for x in mine["skills"] if x["name"] == "Monthly expense report")
    assert s["origin"] == "personal" and s["mode"] == "on_request" and s["target"] == "chat"
    assert s["scope"] == "personal" and s["enabled"] and s["editable"]
    assert s["learned"]["why"] == "explicit" and s["learned"]["new"] is True
    assert s["learned"]["conversation_id"] and s["in_prompt"] == "tomorrow"
    assert s["usage"] == {"uses": 0, "bad": 0, "corrections": 0, "last_used_at": None}
    assert mine["learning"]["enabled"] is True
    v = skills.versions(s["id"])
    assert [(x["n"], x["by"], x["reason"]) for x in v] == [(1, "eri", "explicit")]
    # opened in Studio: no longer «nuova»
    assert client.get(f"/v1/skills/{s['id']}", headers=HA).json()["learned"]["new"] is False
    assert next(x for x in client.get("/v1/skills", headers=HA).json()["skills"]
                if x["id"] == s["id"])["learned"]["new"] is False
    # bob never sees it
    assert s["id"] not in {x["id"] for x in client.get("/v1/skills", headers=HB).json()["skills"]}


def test_gate_refuses_secrets_off_daily_max_and_the_persons_own(client, people, monkeypatch):
    with pytest.raises(learn.Refused) as e:
        _save(body=BODY + "\nUse token=EXAMPLE for the API.")
    assert e.value.code == "skills.learn_secret"
    with pytest.raises(learn.Refused) as e:
        _save(body="x" * (skills.learned_limits()["max_chars"] + 1))
    assert e.value.code == "skills.learn_too_long"
    with pytest.raises(learn.Refused) as e:
        _save(description="")
    assert e.value.code == "skills.learn_incomplete"
    # a skill the person wrote is never changed by ERI
    own = skills.create("alice", "Cene", "Piano cene", "Tre cene.", "on_request", "alice")
    with pytest.raises(learn.Refused) as e:
        _save(sid=own.id)
    assert e.value.code == "skills.learn_not_mine" and skills.stored(own.id).body == "Tre cene."
    # the person turns learning off (Studio → Skill)
    r = client.put("/v1/skills/settings", headers=HA, json={"learn": False}).json()
    assert r["learning"]["enabled"] is False and r["learning"]["custom"] is True
    with pytest.raises(learn.Refused) as e:
        _save()
    assert e.value.code == "skills.learn_off"
    assert client.put("/v1/skills/settings", headers=HA, json={"learn_reset": True}).json()[
        "learning"]["enabled"] is True
    monkeypatch.setenv("SKILLS_LEARN_DAILY_MAX", "2")
    _save()
    _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    with pytest.raises(learn.Refused) as e:
        _save(name="Third one", description="Use when a third thing.", force_new=True)
    assert e.value.code == "skills.learn_daily_max"


def test_similar_is_refused_then_improved_by_id(client, people):
    _a, s = _save()
    with pytest.raises(learn.Refused) as e:
        _save(name="Monthly expenses report", body=BODY + "\n- Skip transfers.")
    assert e.value.code == "skills.learn_similar" and s.id in e.value.text
    action, s2 = _save(sid=s.id, body=BODY + "\n- Skip transfers.", why="correction")
    assert action == "updated" and s2.id == s.id and "Skip transfers" in skills.stored(s.id).body
    assert [(v["n"], v["reason"]) for v in skills.versions(s.id)] == [(2, "correction"), (1, "task")]
    assert skills.usage("alice")[s.id]["corrections"] == 1
    # the same text again: nothing new
    _save(sid=s.id, body=BODY + "\n- Skip transfers.", why="correction")
    assert len(skills.versions(s.id)) == 2


# ── the prompt and its cache ────────────────────────────────────────────────

def test_listed_from_tomorrow_at_the_end_and_stable(client, people):
    before = _system(client, people)
    _a, s = _save()
    # written today: the cached prompt does not move in the middle of a conversation
    assert _system(client, people) == before
    _age(s.id, 1)
    after = _system(client, people)
    assert after.startswith(before) and after.endswith(
        f"- {s.id} — Monthly expense report: Use when the user asks for the monthly expense report. "
        "Sums receipts by category.")
    assert skills.HEAD_LEARNED in after and _system(client, people) == after
    # bob's prompt is untouched
    assert s.id not in _system(client, people, HB)
    # load_skill reads it as data and counts the use
    people.llm_reply("", tool_calls=[("load_skill", {"id": s.id})])
    people.llm_reply("ecco")
    client.post("/v1/assist", headers=HA, json={"text": "report spese"})
    tool_msg = next(m for m in people.llm_requests[-1]["messages"] if m.get("role") == "tool")
    assert "Refunds are negative" in tool_msg["content"] and 'fonte="procedure «Monthly expense report»"' \
        in tool_msg["content"]
    assert skills.usage("alice")[s.id]["uses"] == 1


def test_archived_and_over_the_cap_leave_the_prompt(client, people, monkeypatch):
    monkeypatch.setenv("SKILLS_LEARNED_LISTED", "1")
    _a, old = _save()
    _a, new = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    _age(old.id, 3)
    _age(new.id, 2)
    sys_a = _system(client, people)
    assert new.id in sys_a and old.id not in sys_a and skills.HEAD_CATALOG in sys_a
    # the catalog search still finds it
    people.llm_reply("", tool_calls=[("load_skill", {"query": "monthly expense report"})])
    people.llm_reply("ok")
    client.post("/v1/assist", headers=HA, json={"text": "usa la procedura del report"})
    tool_msg = next(m for m in people.llm_requests[-1]["messages"] if m.get("role") == "tool")
    assert "Refunds are negative" in tool_msg["content"]
    monkeypatch.setenv("SKILLS_LEARNED_LISTED", "20")
    _age(new.id, 200)                        # unused for longer than archive_days
    assert new.id not in _system(client, people)


def test_stale_flags(client, people):
    _a, s = _save()
    assert skills.stale_state(skills.stored(s.id), {}) is None
    _age(s.id, 60)
    assert skills.stale_state(skills.stored(s.id), {}) == "unused"
    skills.note_used("alice", s.id)
    skills.note_bad("alice", s.id)
    assert skills.stale_state(skills.stored(s.id), skills.usage("alice")[s.id]) is None
    skills.note_bad("alice", s.id)
    v = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["id"] == s.id)
    assert v["stale"] == "contested" and v["usage"]["bad"] == 2


# ── versions, undo, export ──────────────────────────────────────────────────

def test_undo_versions_revert(client, people):
    _a, s = _save()
    # ERI changed it: undo goes back to the text before
    _save(sid=s.id, body=BODY + "\n- New pitfall.", why="correction")
    r = client.post(f"/v1/skills/{s.id}/undo", headers=HA)
    assert r.status_code == 200 and r.json()["deleted"] is False and "New pitfall" not in r.json()["body"]
    # the undo is the person's: nothing more to undo
    assert client.post(f"/v1/skills/{s.id}/undo", headers=HA).status_code == 409
    vs = client.get(f"/v1/skills/{s.id}/versions", headers=HA).json()["versions"]
    assert [(v["n"], v["by"], v["reason"]) for v in vs] == [(3, "alice", "undo"), (2, "eri", "correction"),
                                                             (1, "eri", "task")]
    assert "New pitfall" in client.get(f"/v1/skills/{s.id}/versions/2", headers=HA).json()["body"]
    r = client.post(f"/v1/skills/{s.id}/revert", headers=HA, json={"n": 2})
    assert r.status_code == 200 and "New pitfall" in r.json()["body"]
    # a person's edit of a learned procedure is a version too, and keeps it learned
    client.patch(f"/v1/skills/{s.id}", headers=HA, json={"body": "## Steps\n1. Mine."})
    assert skills.versions(s.id)[0]["by"] == "alice" and skills.stored(s.id).learned == "task"
    # others cannot read the history
    assert client.get(f"/v1/skills/{s.id}/versions", headers=HB).status_code == 404
    # a procedure ERI just created: undo deletes it
    _a, t = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    r = client.post(f"/v1/skills/{t.id}/undo", headers=HA)
    assert r.json() == {"deleted": True, "id": t.id} and skills.stored(t.id) is None
    assert skills.versions(t.id) == []


def test_old_skill_gets_its_first_version_on_edit(client, people):
    s = skills.create("alice", "Cene", "Piano cene", "Tre cene.", "on_request", "alice")
    skills.store().exec("DELETE FROM skill_versions WHERE skill_id=?", (s.id,))   # as before §159
    client.patch(f"/v1/skills/{s.id}", headers=HA, json={"body": "Quattro cene."})
    assert [(v["n"], v["reason"]) for v in skills.versions(s.id)] == [(2, "edit"), (1, "created")]
    assert skills.version(s.id, 1)["body"] == "Tre cene."


def test_export_zip(client, people):
    _save()
    skills.create("alice", "Cene", "Piano cene", "Tre cene.", "on_request", "alice")
    skills.create("bob", "Di Bob", "x", "x", "on_request", "bob")
    for which, n in (("mine", 2), ("learned", 1)):
        r = client.get(f"/v1/skills/export?which={which}", headers=HA)
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert len(z.namelist()) == n and all(x.endswith("/SKILL.md") for x in z.namelist())
    md = z.read(z.namelist()[0]).decode()
    meta, body = skills.parse_skill_md(md)
    assert meta["name"] == "Monthly expense report" and meta["learned"] == "task" and body == BODY
    assert client.get("/v1/skills/export?which=all", headers=HA).status_code == 422


def test_candidates_from_another_agent_start_off(client, people):
    skills.create("alice", "Cene", "Piano cene", "Tre cene.", "on_request", "alice")
    r = client.post("/v1/skills/learned/candidates", headers=HA, json={"items": [
        {"name": "Backup check", "description": "Use when checking backups.", "body": "## Steps\n1. Look.",
         "source": "hermes:homelab/backup", "notes": ["hermes_tools"]},
        {"name": "Cene", "body": "x"},
        {"name": "Leaky", "body": "password: example"}]})
    assert r.status_code == 201, r.text
    got = r.json()
    assert [x["name"] for x in got["imported"]] == ["Backup check"]
    assert {x["name"]: x["reason"] for x in got["skipped"]} == {"Cene": "skills.exists",
                                                                "Leaky": "skills.learn_secret"}
    v = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["name"] == "Backup check")
    assert v["enabled"] is False and v["learned"]["why"] == "import"
    assert v["learned"]["source"] == "hermes:homelab/backup" and v["learned"]["notes"] == ["hermes_tools"]


# ── the end-of-conversation review ──────────────────────────────────────────

def _turns(n_tools=5, correction=False):
    t = [{"user": "fammi il report spese di ottobre", "answer": "Totale 812 €.",
          "tools": ["task_list", "ask_brain", "elenca_documenti", "estrai_da_documenti", "read_url"][:n_tools]}]
    if correction:
        t.append({"user": "no, si fa così: prima escludi i bonifici", "answer": "Giusto, 640 €.", "tools": []})
    return t


def test_worth_review():
    assert learn.worth_review(_turns()) == "task"
    assert learn.worth_review(_turns(2)) is None
    assert learn.worth_review(_turns(2, correction=True)) == "correction"
    assert learn.worth_review([{"user": "accendi", "tools": ["home_control"] * 6}]) is None
    assert learn.worth_review(_turns() + [{"user": "ok", "tools": ["save_skill"]}]) is None


def test_review_creates_then_improves(people):
    people.llm_reply(json.dumps({"action": "create", "id": "", "name": "Monthly expense report",
                                 "description": "Use when the user asks for the monthly expense report.",
                                 "body": BODY, "reason": "task"}))
    got = asyncio.run(learn.review_episode("alice", _turns(), who="Alice", ctx={"conversation_id": "c1"}))
    assert got["action"] == "created"
    req = people.llm_requests[-1]
    assert req["response_format"]["json_schema"]["name"] == "procedure"
    prompt = req["messages"][0]["content"]
    assert "(tools: task_list, ask_brain" in prompt and "<dati_esterni" in prompt and "(none)" in prompt
    s = skills.stored(got["id"])
    assert s.learned == "task" and s.owner == "alice"
    # next conversation used it and was corrected: the reviewer sees its text and fixes it
    turns = _turns(2, correction=True)
    turns[0]["skills"] = [s.id]
    people.llm_reply(json.dumps({"action": "update", "id": s.id, "name": s.name, "description": s.description,
                                 "body": BODY + "\n- Exclude transfers.", "reason": "correction"}))
    got = asyncio.run(learn.review_episode("alice", turns, who="Alice"))
    assert got == {"action": "updated", "id": s.id, "name": s.name, "why": "correction"}
    assert f"Used in this conversation — {s.id}" in people.llm_requests[-1]["messages"][0]["content"]
    # «none» is the usual answer; a broken answer writes nothing
    people.llm_reply(json.dumps({"action": "none", "id": "", "name": "", "description": "", "body": "",
                                 "reason": "task"}))
    assert asyncio.run(learn.review_episode("alice", _turns()))["action"] == "none"
    people.llm_reply("boh")
    assert asyncio.run(learn.review_episode("alice", _turns()))["action"] == "none"
    assert asyncio.run(learn.review_episode("alice", _turns(1))) is None       # nothing to review


def test_review_never_duplicates_nor_overwrites_unread(people):
    _a, s = _save()
    people.llm_reply(json.dumps({"action": "create", "id": "", "name": "Monthly expense report",
                                 "description": "Use when …", "body": "## Steps\n1. Other.", "reason": "task"}))
    got = asyncio.run(learn.review_episode("alice", _turns()))
    assert got["action"] == "refused" and got["code"] == "skills.learn_similar"
    assert skills.stored(s.id).body == BODY and len([e for e in skills.entries("alice") if e.skill.learned]) == 1


def test_memory_end_runs_the_review_for_the_person(client, people, monkeypatch):
    monkeypatch.setenv("MEMORY_END_SESSION_MODE", "live")
    seen = []

    async def fake_review(person, turns, **kw):
        seen.append((person, kw["scope"], len(turns)))
        return {"action": "created", "id": "x", "name": "y", "why": "task"}
    monkeypatch.setattr(learn, "review_episode", fake_review)
    monkeypatch.setattr(memory_end, "episode_turns", lambda row: _turns())
    monkeypatch.setattr(memory_end, "sensitive_episode", lambda row, turns: False)
    row = {"id": "e1", "user_id": "alice", "channel": "app", "role": None, "conversation_id": "nope",
           "last": time.time()}
    res = asyncio.run(memory_end.process(row))
    # one turn, no fact-worthy tool: the facts are skipped, the procedure is reviewed
    assert res["status"] == "skipped" and res["reason"] == "trivial" and res["skill"]["action"] == "created"
    assert seen == [("alice", "personal", 1)]
    monkeypatch.setenv("MEMORY_END_SESSION_MODE", "dry_run")
    assert "skill" not in asyncio.run(memory_end.process(row))


# ── «Non va» ────────────────────────────────────────────────────────────────

def test_diagnosis_procedure_and_bad_marks(people):
    v = diagnose.parse(json.dumps({"what_went_wrong": "x", "cause": "y", "evidence": [], "category": "retrieval",
                                   "severity": "low", "fix": "z", "confidence": "high",
                                   "procedure": {"name": "Expense report", "when": "the user asks for expenses",
                                                 "steps": "1. Exclude transfers.\n2. Sum."}}))
    assert v["procedure"]["name"] == "Expense report"
    empty = diagnose.parse(json.dumps({"what_went_wrong": "x", "cause": "y", "fix": "z",
                                       "procedure": {"name": "", "when": "", "steps": ""}}))
    assert "procedure" not in empty
    assert "procedure" in diagnose.schema()["json_schema"]["schema"]["required"]
    _a, s = _save()
    got = learn.after_feedback("alice", {"meta": {"skills": [s.id, "adhd-focus"]}}, v,
                               ctx={"report_id": "f1"})
    # the answer used a learned procedure: it is the one improved, and it counts one «Non va»
    assert got["action"] == "updated" and got["id"] == s.id
    assert "Exclude transfers" in skills.stored(s.id).body and skills.usage("alice")[s.id]["bad"] == 1
    assert "adhd-focus" not in skills.usage("alice")
    note = diagnose.notification({**v, "skill": got})
    assert "Procedura aggiornata: «Monthly expense report»" in note["body"]
    # no procedure in the verdict: only the mark
    assert learn.after_feedback("alice", {"meta": {"skills": [s.id]}}, empty) is None
    assert skills.usage("alice")[s.id]["bad"] == 2
    # a new one, in a work space
    got = learn.after_feedback("bob", {"meta": {}}, v, space_id="ws_x")
    s2 = next(e for e in skills.entries("bob") if e.skill.id == got["id"])
    assert got["action"] == "created" and s2.skill.learned == "diagnosis" and s2.scope == "work"
    assert s2.skill.description.startswith("Use when the user asks for expenses")


def test_agents_and_consults():
    from assist.agents import service as agents
    assert "save_skill" in agents.ALWAYS and "save_skill" in agents.CONSULT_BLOCKED
    from assist import spaces
    assert "save_skill" in spaces.SPACE_TOOLS


def test_hermes_import_script_picks_what_was_learned_here(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "import_hermes_skills", Path(__file__).parents[1] / "scripts" / "import_hermes_skills.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root = tmp_path / "skills"

    def put(rel, name, body="## Steps\n1. Do it."):
        d = root / rel
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 'Use when {name}.'\n---\n{body}\n")
    put("smart-home/batching", "batching", "Use skill_view first.\n" + "x" * 5000)
    put("homelab/backup-check", "backup-check")
    put("productivity/docx", "docx")                       # bundled
    put("research/arxiv", "arxiv")                         # from a hub
    put("misc/never-used", "never-used")                   # local, never used
    put(".archive/old", "old")
    put("smart-home/batching/smart-home/batching", "batching")    # Hermes' nested copy
    (root / ".bundled_manifest").write_text("docx:abc\n")
    (root / ".hub").mkdir()
    (root / ".hub" / "lock.json").write_text(json.dumps({"installed": {"arxiv": {}}}))
    (root / ".usage.json").write_text(json.dumps({
        "batching": {"created_by": "agent", "use_count": 22}, "backup-check": {"use_count": 2},
        "never-used": {}, "old": {"state": "archived", "created_by": "agent"}}))
    items, skipped = mod.collect(root, False, False, 40000)
    assert [(i["name"], i["source"], i["notes"]) for i in items] == [
        ("backup-check", "hermes:homelab/backup-check", []),
        ("batching", "hermes:smart-home/batching", ["hermes_tools", "long"])]
    assert dict(skipped) == {".archive/old/SKILL.md": "archived", "misc/never-used/SKILL.md": "local, never used",
                             "productivity/docx/SKILL.md": "bundled", "research/arxiv/SKILL.md": "bundled"}
    assert len(mod.collect(root, False, False, 40000, all_local=True)[0]) == 3


def test_description_must_name_the_trigger(people):
    with pytest.raises(learn.Refused) as e:
        _save(description="Sums receipts by category.")
    assert e.value.code == "skills.learn_trigger"
    assert not learn.has_trigger("Helps with reports when needed")
    assert learn.has_trigger("Use when the user asks for a report. Sums it.")
    assert learn.has_trigger("  use this skill when a deploy fails")
    _save()                                   # the usual «Use when …» description still passes


def test_work_space_procedures_hold_no_private_details(people):
    for leak in ("Send it to alice@example.com.", "Open http://192.168.1.50/admin.",
                 "Call +33 6 12 34 56 78 first.", "Log in to nas.home.arpa."):
        assert learn.looks_private(leak), leak
        with pytest.raises(learn.Refused) as e:
            _save(name=f"Report {abs(hash(leak))}", body=BODY + "\n- " + leak, scope=skills.SCOPE_WORK)
        assert e.value.code == "skills.learn_private"
    assert not learn.looks_private("Use 192.0.2.1 or the example.com docs; version 1.2.3.4 of the tool")
    # a personal procedure is the person's own: not refused for it
    _save(name="Personal note", body=BODY + "\n- Ask alice@example.com.", scope=skills.SCOPE_PERSONAL)


def test_review_keeps_the_evidence_and_shows_it(people):
    raw = json.dumps({"action": "create", "id": "", "name": "Monthly expense report",
                      "description": "Use when the user asks for the monthly expense report. Sums receipts.",
                      "body": BODY, "reason": "task",
                      "evidence": "The user asked for the report and the steps in turns 2-3 worked."})
    d = learn.parse(raw)
    assert d and d["evidence"].startswith("The user asked")
    props = learn.schema()["json_schema"]["schema"]
    assert "evidence" in props["required"] and "evidence" in props["properties"]
    assert "evidence" in learn.REVIEW and "CLAUDE.md" in learn.REVIEW
    # a legacy reply with no evidence still parses
    assert learn.parse(json.dumps({"action": "none"}))["evidence"] == ""
    action, s = _save(ctx={"conversation_id": "c1", "evidence": "turns 2-3"})
    assert action == "created"
    e = next(x for x in skills.entries("alice") if x.skill.id == s.id)
    assert skills.view(e, "alice", False)["learned"]["evidence"] == "turns 2-3"


# ── confidence and promotion (SPEC §159.8) ──────────────────────────────────

def _use(sid, n=1, bad=0):
    for _ in range(n):
        skills.note_used("alice", sid)
    for _ in range(bad):
        skills.note_bad("alice", sid)


def _conf(sid):
    return skills.confidence(skills.stored(sid), skills.usage("alice").get(sid))


def test_confidence_rises_with_confirmed_uses_and_falls_when_contested(people):
    _a, s = _save()
    assert _conf(s.id) == 0.3                                   # written from a task: not vouched for yet
    _use(s.id, 3)
    assert _conf(s.id) == 0.57 and skills.is_proven(skills.usage("alice")[s.id])
    assert skills.learned_state(skills.stored(s.id), skills.usage("alice")[s.id]) in ("proven", "new")
    skills.note_bad("alice", s.id)
    assert _conf(s.id) < 0.4 and not skills.is_proven(skills.usage("alice")[s.id])
    _a, c = _save(name="Quarterly plan", description="Use when planning the quarter.", why="correction",
                  force_new=True)
    assert _conf(c.id) == 0.5                                   # a correction by the person starts higher


def test_unused_fades_but_a_proven_procedure_does_not(people):
    _a, s = _save()
    _a, p = _save(name="Quarterly plan", description="Use when planning the quarter.", force_new=True)
    _use(p.id, 3)
    base_s, base_p = _conf(s.id), _conf(p.id)
    _age(s.id, 200)
    _age(p.id, 200)
    assert _conf(s.id) < base_s / 2 and _conf(p.id) == base_p


def test_over_the_cap_the_proven_one_stays_and_the_newer_unproven_leaves(client, people, monkeypatch):
    monkeypatch.setenv("SKILLS_LEARNED_LISTED", "1")
    _a, old = _save()
    _a, new = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    _age(old.id, 5)
    _age(new.id, 1)
    _use(old.id, 3)
    sys_a = _system(client, people)
    assert old.id in sys_a and new.id not in sys_a and skills.HEAD_CATALOG in sys_a
    # off: the old rule, the newest stays
    monkeypatch.setenv("SKILLS_LEARNED_CONFIDENCE", "0")
    sys_b = _system(client, people)
    assert new.id in sys_b and old.id not in sys_b


def test_a_proven_procedure_does_not_age_out_but_an_unproven_one_does(client, people):
    _a, a = _save()
    _a, b = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    _age(a.id, 300)
    _age(b.id, 300)
    skills.store().exec("UPDATE skill_usage SET last_used_at=? WHERE skill_id=?", (time.time() - 250 * 86400, a.id))
    _use(a.id, 3)
    skills.store().exec("UPDATE skill_usage SET last_used_at=? WHERE skill_id=?", (time.time() - 250 * 86400, a.id))
    sys_a = _system(client, people)
    assert a.id in sys_a and b.id not in sys_a                  # a: proven, long idle, still listed


def test_the_learned_block_does_not_move_during_the_day(client, people):
    _a, a = _save()
    _a, b = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    _age(a.id, 3)
    _age(b.id, 2)
    skills_cap = pytest.MonkeyPatch()
    skills_cap.setenv("SKILLS_LEARNED_LISTED", "1")
    try:
        first = _system(client, people)
        assert b.id in first and a.id not in first               # equal confidence: the newest stays
        _use(a.id, 4)                                            # a proves itself at noon
        assert _system(client, people) == first                  # the cached prompt does not move
        skills.reset_day_scores()                                # tomorrow
        again = _system(client, people)
        assert a.id in again and b.id not in again
    finally:
        skills_cap.undo()


def test_the_view_shows_confidence_and_state(client, people):
    _a, s = _save()
    _use(s.id, 3)
    v = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["id"] == s.id)
    assert v["learned"]["confidence"] == 0.57 and v["learned"]["state"] == "proven"
    _a, c = _save(name="Weekly plan", description="Use when planning the week.", force_new=True)
    skills.note_bad("alice", c.id)
    skills.note_bad("alice", c.id)
    v = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["id"] == c.id)
    assert v["learned"]["state"] == "contested"
