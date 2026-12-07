# SPDX-License-Identifier: AGPL-3.0-only
"""Mail profiles, phase (d): triage actions behind interfaces (task with a sanitised summary, owner notification, archive, ask-owner)."""
import json

from test_mail_profile_run import AUTH, VERDICT, go, run, setup_profile, w  # noqa: F401  (fixtures)

from assist import mail_profile_actions as pa, mail_profile_attach as att, mail_profile_run as mr


class Tasks:
    def __init__(self):
        self.made = []

    async def create(self, owner, profile, title, body, labels, priority):
        self.made.append({"owner": owner, "title": title, "body": body, "labels": labels, "priority": priority})
        return "EX-1"


class Archive:
    def __init__(self):
        self.stored = []

    async def archive(self, owner, outcome, provenance):
        self.stored.append((outcome.name, provenance))
        return "doc-1"


class Src:
    async def fetch(self, acc, mid, name):
        return b"%PDF"


class Gate:
    av_only_supported = False

    def scan(self, owner, name, data, sender, open_in_sandbox):
        return att.Outcome(name, "delivered", sha256="ab" * 32, scanned=True, sandboxed=True, text="<extract>")


BUG = dict(VERDICT, kind="bug_report", reply="Thanks for the report; I could reproduce it.", summary="Crash on start, mail me at victim@evil.example or +33 1 23 45 67 89 http://evil.example/x",
           triage={"is_bug": True, "severity": "high", "bug_confirmed": True, "clear": False, "questions": []})
TICKET = {"space_id": "s1", "project_id": "p1"}


def bug_profile(**kw):
    setup_profile(triage={"create_task": True, "request_code_plan": True, "ack_bug": True}, ticket=TICKET, **kw)


def test_plan_only_includes_switched_on_actions():
    prof = {"preset": "repo_support", "triage": {"ack_bug": True, "create_task": False, "notify_owner": True, "answer_technical": True,
                                                   "request_code_plan": False}}
    v = dict(VERDICT, kind="bug_report", unsure=False, is_bug=True)
    assert pa.plan(prof, v) == ["ack_bug", "notify_owner"]
    assert pa.plan(prof, dict(v, unsure=True)) == ["ask_owner"]            # in doubt: ask, do nothing else


def test_bug_creates_sanitised_task_acks_reporter_and_notifies(w):  # noqa: F811
    bug_profile()
    go(w)
    w.add(1, body="Crash! RAW-BODY-MARKER")
    w.script = [{"content": json.dumps(BUG)}]
    tasks = Tasks()
    r = run(mr.job({}, backend=w.backend, sinks=pa.Sinks(tasks=tasks)))
    assert r["replied"] == 1 and "I could reproduce" in w.sent[0].get_body(("plain",)).get_content()
    t = tasks.made[0]
    blob = t["title"] + t["body"]
    assert "RAW-BODY-MARKER" not in blob and "evil.example/x" not in blob and "victim@" not in blob and "123 45" not in blob
    assert "[address]" in blob and "severity-high" in t["labels"] and "eri-plan-requested" in t["labels"]
    assert "sender.example" in blob and "a@sender.example" not in blob            # domain only
    assert len(w.notes) == 1 and "Task created: EX-1" in w.notes[0]["body"] and "Prepare a plan" in w.notes[0]["body"]
    assert "evil.example" not in w.notes[0]["body"]


def test_task_failure_is_reported_not_swallowed(w):  # noqa: F811
    bug_profile()
    go(w)
    w.add(1)
    w.script = [{"content": json.dumps(BUG)}]

    class Boom:
        async def create(self, *a):
            raise RuntimeError("down")
    run(mr.job({}, backend=w.backend, sinks=pa.Sinks(tasks=Boom())))
    assert "could NOT be created" in w.notes[0]["body"]


def test_unsure_only_asks_the_owner(w):  # noqa: F811
    bug_profile()
    go(w)
    w.add(1)
    w.script = [{"content": json.dumps(dict(BUG, unsure=True, owner_question="Is this a real bug or a joke?"))}]
    tasks = Tasks()
    r = run(mr.job({}, backend=w.backend, sinks=pa.Sinks(tasks=tasks)))
    assert not tasks.made and not w.sent and r["replied"] == 0
    assert "not sure" in w.notes[0]["body"] and "real bug or a joke" in w.notes[0]["body"]


def test_action_off_does_nothing(w):  # noqa: F811
    setup_profile(triage={"create_task": False, "ack_bug": False, "notify_owner": False})
    go(w)
    w.add(1)
    w.script = [{"content": json.dumps(BUG)}]
    tasks = Tasks()
    run(mr.job({}, backend=w.backend, sinks=pa.Sinks(tasks=tasks)))
    assert not tasks.made and not w.notes and not w.sent


def test_collaboration_notifies_at_once_when_clear(w):  # noqa: F811
    setup_profile("c", preset="collaboration", address="c@example.org", tools=[], triage={"qualify": True, "notify_now": True, "notify_owner": False})
    go(w)
    w.add(1)
    w.script = [{"content": json.dumps(dict(VERDICT, kind="collaboration", reply="Could you tell us more?",
                                              triage={"is_bug": False, "severity": "none", "bug_confirmed": False, "clear": True,
                                                      "questions": ["What have you built?", "Which module?"]}))}]
    run(mr.job({}, backend=w.backend))
    assert w.notes and "What have you built?" in w.notes[0]["body"] and w.sent


def _archive_profile():
    setup_profile("inbox", preset="inbox_archive", address="inbox@example.org", tools=[], reply_mode="notify_only",
                  triage={"archive_attachments": True, "notify_owner": True})


def test_archive_trusted_sender_at_once_untrusted_waits_for_owner(w):  # noqa: F811
    _archive_profile()
    go(w)
    doc = mr.mp.load()
    doc["lists"]["trusted"] = ["trusted.example"]
    mr.mp._save(doc)
    w.add(1, frm="me@trusted.example", ar=AUTH.replace("sender.example", "trusted.example"), atts=["a.pdf"])
    w.add(2, frm="x@stranger.example", ar=AUTH.replace("sender.example", "stranger.example"), atts=["b.pdf"])
    doc_v = json.dumps(dict(VERDICT, kind="document", reply=""))
    w.script = [{"content": doc_v}, {"content": doc_v}]
    arch = Archive()
    run(mr.job({}, backend=w.backend, source=Src(), scanner=Gate(), sinks=pa.Sinks(archive=arch)))
    assert [n for n, _ in arch.stored] == ["a.pdf"] and arch.stored[0][1]["sender_domain"] == "trusted.example"
    pend = mr.list_pending_archive()
    assert len(pend) == 1 and pend[0]["name"] == "b.pdf"
    run(mr.confirm_archive("enrico", pend[0]["id"], pa.Sinks(archive=arch), Src(), Gate()))
    assert [n for n, _ in arch.stored] == ["a.pdf", "b.pdf"] and not mr.list_pending_archive()


def test_archive_without_attachment_bytes_archives_nothing(w):  # noqa: F811
    _archive_profile()
    go(w)
    w.add(1, atts=["a.pdf"])
    w.script = [{"content": json.dumps(dict(VERDICT, kind="document", reply=""))}]
    arch = Archive()
    run(mr.job({}, backend=w.backend, sinks=pa.Sinks(archive=arch)))          # default source has no bytes: not_opened
    assert not arch.stored and not mr.list_pending_archive()


def _collab_profile(**tri):
    return {"preset": "repo_support", "reply_mode": "draft", "triage": dict({"qualify": True, "notify_now": True, "notify_owner": False}, **tri)}


def _verdict(clear):
    return {"unsure": False, "kind": "collaboration", "is_bug": False, "clear": clear}


def test_repo_support_clear_collaboration_notifies_at_once_without_questions():
    assert mr.pa.plan(_collab_profile(), _verdict(True)) == ["notify_owner"]
    prof = _collab_profile()
    assert mr.reply_allowed(prof, dict(_verdict(True), reply="The owner will read it."), ["notify_owner"])


def test_repo_support_incomplete_collaboration_is_qualified_first():
    assert mr.pa.plan(_collab_profile(), _verdict(False)) == ["qualify"]
    assert mr.reply_allowed(_collab_profile(), dict(_verdict(False), reply="Who are you?"), ["qualify"])
