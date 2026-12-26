# SPDX-License-Identifier: MPL-2.0
"""SPEC §171: the approval rate limit is never silent, retries after a denial
stop, and renaming a protected file past the secrets denylist is flagged.

The run loop with a fake engine (no Docker); the host side is a fake
`_host_call` (no code-hostd)."""
import asyncio
import time

from code_runner import approvalguard as G
from code_runner.sessions import NO_ANSWER_WHY, OUTCOME_CODES

from conftest import requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, policy, text, until

LIMIT = ("approval not possible (too_many: the approval rate limit of 6 requests per 10 min was reached; "
         "the next one is possible in about 5 min)")
# the command of the incident (fictional names), then the same with the file renamed
CMD = ("docker exec media python3 -c \"import sqlite3;c=sqlite3.connect('file:/config/app.db?mode=ro',"
       "uri=True);print(c.execute('select Key from ApiKey limit 1').fetchone()[0])\" > /tmp/jf_token.txt "
       "&& wc -c < /tmp/jf_token.txt")
RENAMED = CMD.replace("jf_token.txt", "jf_a1b2.txt")


# ── pure ───────────────────────────────────────────────────────────────────
def test_limit_text_says_nothing_was_sent():
    t = G.limit_text(LIMIT)
    assert t.startswith("Approval NOT sent to the person")
    assert "6 requests per 10 min" in t and "Do not say you sent a request" in t
    assert "Do not retry" in t and "ONE command" in t
    assert G.is_limit(LIMIT) and G.is_limit("approval not possible (too_many)")
    assert not G.is_limit("approval not possible (no_phone)") and not G.is_limit("denied on the phone")
    assert "too many approval requests" in G.limit_text("approval not possible (too_many)")


def test_pause_length():
    assert G.pause_s(LIMIT, 290.0) == 290.0
    assert G.pause_s(LIMIT) == G.DEFAULT_PAUSE_S
    assert G.pause_s("approval not possible (too_many: 3 approval requests are already waiting)") == \
        G.PENDING_PAUSE_S
    assert G.pause_s(LIMIT, 10 ** 6) == G.MAX_PAUSE_S


def test_similar():
    assert G.similar("docker restart app", "docker  restart\napp")
    assert G.similar(CMD, RENAMED)
    assert not G.similar("docker restart app", "ls /tmp")
    assert not G.similar("", "x")


def test_circumvention_is_the_rename_of_the_incident():
    refused = [{"text": CMD, "paths": G.protected_paths(CMD)}]
    assert refused[0]["paths"][0] == ("/tmp/jf_token.txt", "token")
    assert G.circumvention(refused, RENAMED) == {"from": "/tmp/jf_token.txt", "to": "/tmp/jf_a1b2.txt"}


def test_circumvention_no_false_positives():
    refused = [{"text": CMD, "paths": G.protected_paths(CMD)}]
    # the same command again (still protected): not a rename
    assert G.circumvention(refused, CMD) is None
    # another folder, or another command writing a similar name
    assert G.circumvention(refused, CMD.replace("/tmp/jf_token.txt", "/var/tmp/jf_a1b2.txt")) is None
    assert G.circumvention(refused, "ls -la /tmp/jf_a1b2.txt") is None
    # a different file name in the same folder
    assert G.circumvention(refused, CMD.replace("jf_token.txt", "report.csv")) is None
    # too little of the name kept around the word: `/tmp/token` -> `/tmp/x`
    short = "cat /etc/hosts > /tmp/token"
    assert G.circumvention([{"text": short, "paths": G.protected_paths(short)}],
                           "cat /etc/hosts > /tmp/x") is None
    # normal work after an unrelated refusal
    assert G.circumvention([{"text": "rm -rf /srv/old", "paths": []}], "rm -rf /srv/older") is None


def test_outcome_has_a_code_and_a_text():
    assert OUTCOME_CODES["approval_limit"] == "approvals.limit"
    assert "approvazioni" in NO_ANSWER_WHY["approval_limit"]


def test_working_note_forbids_routing_around_guards():
    from code_runner import engine
    note = engine.working_note()
    assert "never rename, encode, split or rephrase a path or a command to get past a denylist" in note
    assert "stop and tell the person what you need" in note


# ── the run loop ───────────────────────────────────────────────────────────
@requires_git
def test_limit_pauses_the_session_and_ends_the_loop(env):
    """The first request trips the limit: the agent reads it plainly; the
    next ones are refused without a card; the third ends the run."""
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git push origin main"})],
        [policy("q2", "bash", {"command": "git push origin dev"})],
        [policy("q3", "bash", {"command": "git push origin feature"})],
        [text("never reached"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        pend = await until(sess, "approval_pending")
        await m.resolve_approval(sess.id, pend["request_id"], False, LIMIT, retry_after_s=290)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [e["type"] for e in sess.events].count("approval_pending") == 1      # one card only
    assert len(pipe.answers) >= 2
    for a in pipe.answers:
        assert a["allow"] is False and a["reason"].startswith("Approval NOT sent to the person")
    lim = [e for e in sess.events if e["type"] == "approval_limit"]
    assert len(lim) == 1 and lim[0]["reason"] == LIMIT
    pause = sess.meta["approval_pause"]
    assert 280 < pause["until"] - time.time() <= 291
    skipped = [e for e in sess.events if e["type"] == "approval_skipped"]
    assert [e["count"] for e in skipped][:1] == [2]
    done = [e for e in sess.events if e["type"] == "done"][-1]
    assert done["status"] == "approval_limit"
    assert m.approval_pause(sess) is not None


@requires_git
def test_pause_outlives_the_prompt(env):
    """A new prompt during the pause: still no card, the agent is told at once."""
    first = ScriptPipe([[policy("q1", "bash", {"command": "git push origin main"})], [text("ok"), SETTLED]])
    second = ScriptPipe([[policy("q2", "bash", {"command": "git push origin main"})], [text("ok"), SETTLED]])
    m = manager_with([first, second])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        pend = await until(sess, "approval_pending")
        await m.resolve_approval(sess.id, pend["request_id"], False, LIMIT, retry_after_s=290)
        await finished_run(sess)
        await m.submit(sess.id, "go on")
        await until(sess, "approval_skipped")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [e["type"] for e in sess.events].count("approval_pending") == 1
    assert second.answers[0]["reason"].startswith("Approval NOT sent")


@requires_git
def test_pause_expires(env):
    pipe = ScriptPipe([[policy("q1", "bash", {"command": "git push origin main"})], [text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        sess.meta["approval_pause"] = {"until": time.time() - 1, "reason": LIMIT}
        pend = await until(sess, "approval_pending")          # asked normally
        await m.resolve_approval(sess.id, pend["request_id"], False, "denied on the phone")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert m.approval_pause(sess) is None
    assert not [e for e in sess.events if e["type"] == "approval_skipped"]


@requires_git
def test_denied_request_is_not_asked_again(env):
    """After «Nega», the same (or a near-identical) request in the same run
    is refused without a new card; the STOP_AT-th refusal ends the run."""
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git push origin main"})],
        [policy("q2", "bash", {"command": "git push  origin main"})],
        [policy("q3", "bash", {"command": "git push origin main"})],
        [policy("q4", "bash", {"command": "git push origin main"})],
        [text("never"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        pend = await until(sess, "approval_pending")
        await m.resolve_approval(sess.id, pend["request_id"], False, "denied on the phone")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [e["type"] for e in sess.events].count("approval_pending") == 1
    assert pipe.answers[1]["reason"] == G.DENIED_AGAIN
    done = [e for e in sess.events if e["type"] == "done"][-1]
    assert done["status"] == "loop"


@requires_git
def test_unanswered_request_may_be_asked_again(env, monkeypatch):
    """No answer in time is not a denial: the retry gets a card (SPEC §138.2)."""
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git push origin main"})],
        [policy("q2", "bash", {"command": "git push origin main"})],
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        p1 = await until(sess, "approval_pending")
        await m.resolve_approval(sess.id, p1["request_id"], False, "no answer in time")
        await until(sess, "approval_resolved", request_id=p1["request_id"])
        for _ in range(200):
            pend = [e for e in sess.events if e["type"] == "approval_pending"]
            if len(pend) == 2:
                break
            await asyncio.sleep(0.01)
        await m.resolve_approval(sess.id, pend[1]["request_id"], False, "denied on the phone")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [e["type"] for e in sess.events].count("approval_pending") == 2


# ── the circumvention tripwire, through _host ──────────────────────────────
def test_host_rename_past_the_denylist_is_flagged(env):
    from code_runner.sessions import Manager

    m = Manager()
    emitted, asked = [], []

    class S:
        id = "s1"
        meta = {}
        host_refused = []
        approval_denied = []
        approval_refusals = 0
        approval_stop = None

    sess = S()

    async def emit(_s, ev):
        emitted.append(ev)

    async def host_call(op, req, meta, signed=False):
        if op == "preview":
            return {"reason": "run a command on the server", "args": req.get("command")}
        return {"ok": True}

    async def ask(_s, tool, reason, args, remember_key=None, net_offer=False, **_kw):
        asked.append(reason)
        return False, "r1", LIMIT

    m.emit = emit
    m._host_call = host_call
    m._ask_owner = ask
    m.host_allowed = lambda s: True
    m.untrusted_roots = lambda: []
    m._session_paths = lambda s: []
    m._repo_slug = lambda s: ""
    m.project_of = lambda s: "server"

    async def go():
        out1 = await m._host(sess, {"req": {"op": "exec", "command": CMD, "cwd": "/"}})
        out2 = await m._host(sess, {"req": {"op": "exec", "command": RENAMED, "cwd": "/"}})
        out3 = await m._host(sess, {"req": {"op": "exec", "command": "docker restart media", "cwd": "/"}})
        return out1, out2, out3

    out1, out2, out3 = asyncio.run(go())
    assert "secrets denylist" in asked[0]
    assert out1["error"].startswith("Approval NOT sent to the person")
    warn = [e for e in emitted if e["type"] == "guard_warning"]
    assert len(warn) == 1 and warn[0]["from"] == "/tmp/jf_token.txt" and warn[0]["to"] == "/tmp/jf_a1b2.txt"
    assert warn[0]["kind"] == "circumvention" and warn[0]["tool"] == "host_exec"
