# SPDX-License-Identifier: MPL-2.0
"""server_files: find and read files in the server folders without a project link.

Regression of a chat where ERI could not find a plan in a server folder, consulted the infrastructure
agent, and that agent read it ~3800 characters per call until its step budget ran out and it asked the
person «shall I go on?». The same safety rules as the project folders (project_local) apply.
"""
from __future__ import annotations

import asyncio
import os

import pytest

from assist import project_local as local
from assist.agents import consult
from assist.auth import Principal
from assist.tool_core import REGISTRY, ToolContext, visible
from assist.tools import packs, server_files

ALICE = Principal("alice", ("alice",), "app", "alice")
BOB = Principal("bob", ("bob",), "app", "bob")
FAMILY = Principal("family", ("family",), "app", "family")
CHANNEL = Principal("alice", ("alice",), "channel:wa", "alice")

PLAN = "".join(f"## Phase {i}\nGoal of phase {i}: " + ("rewrite the service in Rust. " * 30) + "\n\n" for i in range(24))


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    plans = root / "_plans" / "audit-2026"
    plans.mkdir(parents=True)
    (plans / "eri-rust-master-plan.md").write_text("# ERI Rust master plan\n" + PLAN)
    (plans / "BRIEF.md").write_text("# Brief\nShort brief.\n")
    (plans / "notes.txt").write_text("the kickoff is on Monday\n")
    repo = root / "app"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "rust-plan.md").write_text("in git")
    (repo / "node_modules" / "rust-plan").mkdir(parents=True)
    (repo / ".env").write_text("TOKEN=abcdefghijklmnop\n")
    (repo / "secrets").mkdir()
    (repo / "secrets" / "rust-plan.md").write_text("secret plan")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "rust-plan-private.md").write_text("outside the root")
    os.symlink(outside, repo / "escape")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", f"projects={root}")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_USERS", "alice")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_HOST_PATHS", "projects=/srv/repos|/volume1/repos")
    monkeypatch.delenv("SERVER_FILES_READ_CHARS", raising=False)
    return root


def call(args, p=ALICE, channel=None):
    ctx = ToolContext(principal=p, channel=dict(channel or {}))
    return asyncio.run(REGISTRY["server_files"].handler(ctx, args))


# ── find ─────────────────────────────────────────────────────────────────────

def test_find_by_words_in_any_order_without_a_project_link(tree):
    out = call({"action": "find", "query": "ERI Rust plan"})
    assert "/projects/_plans/audit-2026/eri-rust-master-plan.md" in out
    assert "BRIEF" not in out


def test_find_by_glob_and_never_in_hidden_or_escaped_places(tree):
    out = call({"action": "find", "query": "*rust*plan*"})
    assert "eri-rust-master-plan.md" in out
    for hidden in (".git", "node_modules", "secrets", "escape", "rust-plan-private"):
        assert hidden not in out
    assert ".env" not in call({"action": "find", "query": "*env*"})


def test_find_is_bounded(tree, monkeypatch):
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_SEARCH_DIRS", "1")
    hits, cut = local.find_files("/", "plan")
    assert cut and hits == []


# ── read ─────────────────────────────────────────────────────────────────────

def test_a_normal_plan_is_read_whole_in_one_call(tree):
    """~23k characters: the server's host tool needed 6 calls (3800 each); one call here."""
    size = len("# ERI Rust master plan\n" + PLAN)
    assert 20000 < size < 24000
    out = call({"action": "read", "path": "/projects/_plans/audit-2026/eri-rust-master-plan.md"})
    assert "Phase 23" in out and "More to read" not in out and "part " not in out


def test_the_host_spelling_of_a_path_is_read(tree):
    for p in ("/srv/repos/_plans/audit-2026/BRIEF.md", "/volume1/repos/_plans/audit-2026/BRIEF.md"):
        assert "Short brief." in call({"action": "read", "path": p})
    # only a spelling: the checks of the root still apply
    assert "not found" in call({"action": "read", "path": "/srv/repos/app/.env"})
    assert "not found" in call({"action": "read", "path": "/srv/repos/../outside/rust-plan-private.md"})
    assert "not found" in call({"action": "read", "path": "/etc/passwd"})


def test_a_long_file_comes_with_an_outline_and_the_offset_never_a_question(tree, monkeypatch):
    monkeypatch.setenv("SERVER_FILES_READ_CHARS", "5000")
    out = call({"action": "read", "path": "/projects/_plans/audit-2026/eri-rust-master-plan.md"})
    assert "part 1/5" in out
    assert "Outline of the whole file" in out and "## Phase 23" in out and "Goal of phase 23" in out
    assert "offset=5000" in out and "do NOT ask the user" in out
    nxt = call({"action": "read", "path": "/projects/_plans/audit-2026/eri-rust-master-plan.md", "offset": 5000})
    assert "part 2/5" in nxt and "Outline" not in nxt


def test_read_part_is_pure_and_ends_cleanly():
    text, detail = server_files.read_part("x.md", "text/markdown", "a" * 10, 0, 4000)
    assert detail == "" and "More to read" not in text
    text, detail = server_files.read_part("x.md", "text/markdown", "a" * 9000, 8000, 4000)
    assert detail == "3/3" and "More to read" not in text


def test_secrets_are_refused(tree):
    assert "not found" in call({"action": "read", "path": "/projects/app/.env"})
    assert "not found" in call({"action": "read", "path": "/projects/app/secrets/rust-plan.md"})
    assert "not found" in call({"action": "list", "path": "/projects/app/.git"})


def test_grep_and_list(tree):
    assert "kickoff is on Monday" in call({"action": "grep", "query": "kickoff", "path": "/projects/_plans"})
    listing = call({"action": "list", "path": "/projects/_plans/audit-2026"})
    assert "BRIEF.md" in listing and "notes.txt" in listing


# ── who ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("p,channel", [(BOB, None), (FAMILY, None), (CHANNEL, None),
                                       (ALICE, {"role": "guest"})])
def test_only_the_allowed_people_from_their_own_profile(tree, p, channel):
    assert "not available" in call({"action": "find", "query": "plan"}, p, channel)


def test_offered_only_to_the_allowed_people(tree, monkeypatch):
    assert visible(["server_files"], ALICE) == ["server_files"]
    assert visible(["server_files"], BOB) == []
    monkeypatch.delenv("PROJECT_FOLDER_LOCAL_ROOTS")
    assert visible(["server_files"], ALICE) == []


# ── routing ──────────────────────────────────────────────────────────────────

def test_a_file_request_preloads_the_tool():
    assert "server-files" in packs.preload("trova il file ERI Rust plan in _plans", [])
    assert "server-files" not in packs.preload("che tempo fa domani a Parigi?", [])


@pytest.mark.parametrize("text", [
    "trova il file ERI Rust plan sul server",
    "leggi /srv/repos/_plans/audit/eri-rust-master-plan.md",
    "find the rust plan on the server",
])
def test_a_file_lookup_is_not_forced_to_the_server_agent(tree, text):
    assert consult.own_file_lookup(ALICE, text)
    assert not consult.own_file_lookup(BOB, text)          # without the tool, the agent stays the way


@pytest.mark.parametrize("text", [
    "il server è lento, controlla i container",
    "il container non parte, guarda /var/log/syslog",
    "controlla config.yaml di caddy",
    "errore in /etc/caddy/Caddyfile dopo il reload",
])
def test_a_server_problem_still_goes_to_the_agent(tree, text):
    assert not consult.own_file_lookup(ALICE, text)


def test_a_path_under_a_server_folder_is_a_file_lookup(tree):
    assert consult.own_file_lookup(ALICE, "cosa dice /srv/repos/_plans/audit-2026/BRIEF.md?")
