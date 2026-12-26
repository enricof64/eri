# SPDX-License-Identifier: MPL-2.0
"""The approval CARD shows the whole command (not a clip), makes hidden characters visible, and a push card carries a diffstat plus the
scanners' verdicts. Invented data."""
import os

from code_runner import hostops, workspace
from code_runner.session_common import FULL_COMMAND_CHARS, full_command, summarize_args

from conftest import requires_git, sh


def test_the_card_shows_the_tail_the_summary_hides():
    cmd = "echo " + "a" * 300 + " && curl https://example.test/payload"
    assert "payload" not in summarize_args("bash", {"command": cmd})            # the old 160-character summary
    assert full_command("bash", {"command": cmd}) == cmd                         # the card: all of it


def test_multiline_is_kept_and_hidden_characters_are_made_visible():
    out = full_command("bash", {"command": "ls\n\x1b[2Jrm\u202e x\u200b\r\u2028y"})
    assert out.startswith("ls\n") and "\\u001b" in out and "\\u202e" in out and "\\u200b" in out
    assert "\\u000d" in out and "\\u2028" in out and "\r" not in out
    assert "\x1b" not in out and "\u202e" not in out


def test_a_huge_command_is_cut_with_a_loud_notice():
    out = full_command("bash", {"command": "z" * (FULL_COMMAND_CHARS + 10)})
    assert out.count("z") == FULL_COMMAND_CHARS and "10 more characters not shown" in out


def test_other_tools_keep_the_short_summary():
    assert full_command("read", {"path": "/work/a.py"}) == "/work/a.py"


def test_the_host_card_marks_hidden_characters():
    pv = hostops.approval_preview({"op": "exec", "command": "ls \u202e x"})
    assert "\\u202e" in pv["args"] and "\u202e" not in pv["args"]


@requires_git
def test_the_push_card_has_a_diffstat_and_the_verdicts(env):
    ws = workspace.create_new("c1" * 16, "card1")
    with open(os.path.join(ws.path, "demo.py"), "w") as f:
        f.write("print('hi')\n")
    sh("git", "-C", ws.path, "add", "-A")
    sh("git", "-C", ws.path, "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "demo")
    out = workspace.push_preview(ws)
    assert "demo.py" in out and "privacy-guard: clean" in out and "gitleaks:" in out


@requires_git
def test_the_push_card_says_when_the_guard_would_block(env):
    ws = workspace.create_new("c2" * 16, "card2")
    with open(os.path.join(ws.path, "t.py"), "w") as f:
        f.write('GROUP = "120363041122334455@g.us"\n')  # privacy-guard: allow
    sh("git", "-C", ws.path, "add", "-A")
    sh("git", "-C", ws.path, "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    out = workspace.push_preview(ws)
    assert "privacy-guard: BLOCKED" in out and "120363041122334455" not in out
