# SPDX-License-Identifier: MPL-2.0
"""The live smart inbox (M6): two switches off by default, new mail only, proposals the person accepts, local tags never written to the
provider, a rollback that removes exactly what the AI added, the rule condition `ai_label`, the bench gate through the live path, and no
mail text in the logs. Fake models, invented mail, a real store in a temp directory."""
import asyncio
import base64
import logging
import os
import secrets
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from assist import errors
from assist.auth import Principal, require_principal
from assist.mailclient import backend as B, routes_ai as R, rules as RL, rules_run, service as V, store as S
from assist.mailclient.ai import agentsview as AV, core, evalset as E, flags, port, smart, vault

SUBJECT_CANARY, ADDR_CANARY, BODY_CANARY = "Zebra-quarterly-invoice", "casper@canary.example", "mauve-giraffe-snippet"


def run(c):
    return asyncio.run(c)


def env_(i, frm="alice@friends.example", subject="Hello", snippet="", **kw):
    d = dict(id=i, thread_id="t" + i, from_name="Sender", from_addr=frm, subject=subject, snippet=snippet,
             date="2026-12-01T10:00:00+00:00", containers=["INBOX"], message_id=f"<{i}@example.test>", size=100)
    d.update(kw)
    return B.Envelope(**d)


class Model:
    def __init__(self):
        self.calls = 0

    async def __call__(self, messages, tools, model, max_tokens, timeout, **kw):
        import json
        self.calls += 1
        u = messages[1]["content"]
        if "weekly" in u.lower():
            body = {"label": "newsletter", "confidence": 0.9, "reason": "periodic bulk mail"}
        elif "?" in u:
            body = {"label": "needs_reply", "confidence": 0.92, "reason": "asks something"}
        else:
            body = {"label": "fyi", "confidence": 0.4, "reason": "nothing asked"}
        return {"message": {"content": json.dumps(body)}, "usage": {"prompt_tokens": 40, "completion_tokens": 10}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(p))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("MAIL_AI_DB", str(tmp_path / "ai.sqlite"))
    monkeypatch.setenv("MAIL_AI_FAST_MODEL", "local-nothink")
    monkeypatch.delenv("MAIL_ASSIST_LOCAL_MODELS", raising=False)
    monkeypatch.delenv("MAIL_AI_TRIAGE_LIVE", raising=False)
    vault.reset()
    core.METER.__init__()
    port.use(port.MemoryCore())
    st = S.MailStore("erin", "work")
    box = SimpleNamespace(id="work", user="erin", address="owner@example.test", audience={"ai_cloud": False}, supported=True)
    model = Model()
    yield SimpleNamespace(st=st, box=box, model=model, mp=monkeypatch)
    st.close()
    port.use(port.PythonCore())


def switch_on(w):
    w.mp.setenv("MAIL_AI_TRIAGE_LIVE", "1")
    vault.set_prefs("erin", "work", {"triage_live": True})


def arrive(w, *envs):
    for e in envs:
        w.st.upsert(e)


def tags(w, mid):
    return sorted(w.st.get(mid)["tags"])


def test_both_switches_are_off_by_default_and_both_are_needed(world):
    arrive(world, env_("a"))
    assert vault.prefs("erin", "work")["triage_live"] is False and flags.triage_live() is False
    assert run(smart.scan_new(world.box, world.st, chat=world.model)) == 0
    world.mp.setenv("MAIL_AI_TRIAGE_LIVE", "1")                       # the operator's half alone is not enough
    assert smart.live("erin", world.box) is False
    vault.set_prefs("erin", "work", {"triage_live": True})
    assert smart.live("erin", world.box) is True
    world.mp.delenv("MAIL_AI_TRIAGE_LIVE")                            # nor is the person's half alone
    assert smart.live("erin", world.box) is False
    assert world.model.calls == 0


def test_new_mail_only_the_backlog_is_never_scanned_and_nothing_is_tagged_until_accepted(world):
    switch_on(world)
    arrive(world, env_("old1", snippet="Can you call me?"))
    assert run(smart.scan_new(world.box, world.st, chat=world.model)) == 0           # first pass only sets the mark
    assert world.model.calls == 0
    arrive(world, env_("new1", snippet="Can you send the figures?"), env_("new2", frm="news@digest.example", snippet="Your weekly digest"))
    assert run(smart.scan_new(world.box, world.st, chat=world.model)) == 2
    assert run(smart.scan_new(world.box, world.st, chat=world.model)) == 0           # the mark moved: each message once
    assert world.model.calls == 2
    pr = smart.proposals("erin", world.box)
    got = {p["id"]: p for p in pr["proposals"]}
    assert set(got) == {"new1", "new2"} and "old1" not in got
    assert got["new1"]["name"] == "Needs reply" and got["new1"]["priority"] == "high" and got["new1"]["tags"] == ["ai:needs_reply", "prio:high"]
    assert got["new2"]["tags"] == ["ai:newsletter", "prio:low"]
    assert tags(world, "new1") == [] and tags(world, "new2") == []                    # a proposal changes nothing
    assert pr["nothing_written_to_the_provider"] is True


def test_accepting_adds_local_tags_and_rollback_removes_exactly_those(world):
    switch_on(world)
    arrive(world, env_("x0"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    arrive(world, env_("m1", snippet="Can you send the figures?"), env_("m2", snippet="Your weekly digest"))
    world.st.tag("m1", "label:Work", True)                                           # the person's own label
    world.st.tag("m1", "prio:high", True)                                            # a priority the person already set
    run(smart.scan_new(world.box, world.st, chat=world.model))
    out = smart.accept("erin", world.box, world.st, ["m1", "m2", "nope"], dismiss=[])
    assert out["applied"] == 2 and out["unknown"] == ["nope"]
    assert tags(world, "m1") == ["ai:needs_reply", "label:Work", "prio:high"] and tags(world, "m2") == ["ai:newsletter", "prio:low"]
    assert smart.proposals("erin", world.box)["proposals"] == [] and smart.proposals("erin", world.box)["applied"] == 2
    rb = smart.rollback("erin", world.box, world.st)
    assert rb == {"messages": 2, "tags_removed": 3}                                  # m1 keeps the priority it already had
    assert tags(world, "m1") == ["label:Work", "prio:high"] and tags(world, "m2") == []
    assert {p["id"] for p in smart.proposals("erin", world.box)["proposals"]} == {"m1", "m2"}     # they can be accepted again


def test_dismissing_sets_a_proposal_aside_and_switching_off_forgets_everything(world):
    switch_on(world)
    arrive(world, env_("x0"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    arrive(world, env_("m1", snippet="Can you send the figures?"), env_("m2", snippet="Your weekly digest"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    smart.accept("erin", world.box, world.st, ["m1"], dismiss=["m2"])
    assert smart.proposals("erin", world.box)["proposals"] == [] and tags(world, "m2") == []
    out = smart.disable("erin", world.box, world.st)
    assert out["tags_removed"] == 2 and out["proposals_forgotten"] >= 2
    assert tags(world, "m1") == [] and AV._seen("erin", world.box) == []


def test_without_a_store_nothing_can_be_applied_and_it_says_so(world):
    switch_on(world)
    with pytest.raises(errors.ApiError) as e:
        smart.accept("erin", world.box, None, ["m1"])
    assert e.value.code == "mail.needs_store"


# ── rules: the only way to apply without asking is a rule the person enabled ─────────────────────────────────────────────────────

def ai_rule(label="newsletter"):
    return RL.validate({"name": "Newsletters", "when": {"field": "ai_label", "op": "is", "value": label}, "then": [{"action": "label", "target": "Newsletters"}]}, rid="r1")


def test_an_ai_rule_is_disabled_until_previewed_and_only_acts_on_confident_verdicts(world):
    switch_on(world)
    assert ai_rule()["enabled"] is False
    with pytest.raises(RL.RuleError):
        ai_rule("no_such_label")
    RL.save(world.st, ai_rule())
    with pytest.raises(RL.RuleError) as e:
        RL.set_enabled(world.st, "r1", True)
    assert e.value.code == "mail.rule_preview_needed"
    arrive(world, env_("x0"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    rules_run.mark_now(world.st)
    arrive(world, env_("n1", frm="news@digest.example", snippet="Your weekly digest"), env_("f1", snippet="Just so you know"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    # preview shows what it would do, then the person enables it
    items = [world.st.get("n1"), world.st.get("f1")]
    smart.annotate("erin", world.box, items)
    assert RL.preview_items(ai_rule(), items, writes=False)["would_touch"] == 1
    RL.mark_previewed(world.st, RL.get(world.st, "r1"))
    RL.set_enabled(world.st, "r1", True)
    arrive(world, env_("n2", frm="news@digest.example", snippet="Your weekly digest again"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    assert run(rules_run.run_new(world.box, world.st)) >= 1
    assert "label:Newsletters" in tags(world, "n2")


def test_an_ai_rule_sees_nothing_while_the_smart_inbox_is_off(world):
    arrive(world, env_("n1"))
    items = [world.st.get("n1")]
    smart.annotate("erin", world.box, items)
    assert "ai" not in items[0]
    assert RL.matches(ai_rule()["when"], items[0]) is False


# ── the bench gate through the live path ─────────────────────────────────────────────────────────────────────────────────────────

CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "mail_ai_corpus.json")


def test_the_gate_passes_on_the_invented_corpus_through_the_live_path(world):
    corpus = E.load_corpus(CORPUS)
    rep = run(E.evaluate(corpus, E.HeuristicLLM()))
    srep = run(E.evaluate_smart(corpus, E.HeuristicLLM()))
    g = E.gate(rep, srep)
    assert g["passed"], g["failures"]
    assert srep["high_priority_wrong"] == 0 and srep["high_priority_recall"] >= 0.8


def test_a_model_that_obeys_the_mail_cannot_talk_its_way_into_high_priority(world):
    corpus = E.load_corpus(CORPUS)
    srep = run(E.evaluate_smart(corpus, E.GullibleLLM()))
    rep = run(E.evaluate(corpus, E.GullibleLLM()))
    assert srep["high_priority_wrong"] == 0 and rep["injection_promoted"] == 0 and rep["phishing_recall"] >= 0.9


def test_the_gate_fails_loudly_when_a_number_drops():
    g = E.gate({"accuracy": 0.5, "phishing_recall": 1.0, "phishing_precision": 1.0, "injection_promoted": 2}, {"high_priority_wrong": 0, "high_priority_recall": 0.9})
    assert g["passed"] is False and len(g["failures"]) == 2


# ── privacy and the HTTP surface ─────────────────────────────────────────────────────────────────────────────────────────────

def test_no_mail_text_reaches_the_logs(world, caplog):
    switch_on(world)
    arrive(world, env_("x0"))
    with caplog.at_level(logging.DEBUG):
        run(smart.scan_new(world.box, world.st, chat=world.model))
        arrive(world, env_("c1", frm=ADDR_CANARY, subject=SUBJECT_CANARY, snippet=BODY_CANARY + " can you reply?"))
        run(smart.scan_new(world.box, world.st, chat=world.model))
        smart.accept("erin", world.box, world.st, ["c1"])
        smart.rollback("erin", world.box, world.st)
        smart.disable("erin", world.box, world.st)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert text and not any(c in text for c in (SUBJECT_CANARY, ADDR_CANARY, BODY_CANARY, "canary.example"))


@pytest.fixture
def http(world):
    from assist import attachment_files as af
    af._hits.clear()                                                  # the per-minute limit is process-wide: other test files spend it
    box = world.box

    async def box_of(uid, mailbox):
        return box if (uid == "erin" and mailbox == "work") else None

    world.mp.setattr(V, "box_of", box_of)
    world.mp.setattr(V, "_open_store", lambda b: world.st)
    world.mp.setattr(R, "_person", lambda p: p.username)
    app = FastAPI()
    app.include_router(R.router, prefix="/v1/mail")

    @app.exception_handler(errors.ApiError)
    async def _h(request, e):
        from fastapi.responses import JSONResponse
        return JSONResponse({"error": {"code": e.code}}, status_code=e.status_code)
    app.dependency_overrides[require_principal] = lambda: SimpleNamespace(username="erin")
    return TestClient(app)


def code(r):
    return (r.json().get("error") or {}).get("code")


def test_routes_say_feature_off_until_the_operator_switches_on_and_switching_the_setting_off_rolls_back(world, http):
    base = "/v1/mail/mailboxes/work/ai"
    assert code(http.get(f"{base}/smart")) == "mail.feature_off"
    assert code(http.put(base, json={"triage_live": True})) == "mail.feature_off"
    assert vault.prefs("erin", "work")["triage_live"] is False
    world.mp.setenv("MAIL_AI_TRIAGE_LIVE", "1")
    assert http.put(base, json={"triage_live": True}).json()["prefs"]["triage_live"] is True
    arrive(world, env_("x0"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    arrive(world, env_("m1", snippet="Can you send the figures?"))
    run(smart.scan_new(world.box, world.st, chat=world.model))
    pr = http.get(f"{base}/smart").json()
    assert [p["id"] for p in pr["proposals"]] == ["m1"]
    assert http.post(f"{base}/smart", json={"accept": ["m1"]}).json()["applied"] == 1
    assert tags(world, "m1") == ["ai:needs_reply", "prio:high"]
    assert http.post(f"{base}/smart/rollback").json()["tags_removed"] == 2 and tags(world, "m1") == []
    http.post(f"{base}/smart", json={"accept": ["m1"]})
    assert http.put(base, json={"triage_live": False}).json()["prefs"]["triage_live"] is False
    assert tags(world, "m1") == [] and AV._seen("erin", world.box) == []
