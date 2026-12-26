# SPDX-License-Identifier: MPL-2.0
"""scripts/changelog.py: tag families and the section layout (on a throwaway git repo)."""
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "changelog.py"
spec = importlib.util.spec_from_file_location("changelog_script", SCRIPT)
cl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cl)


@pytest.mark.parametrize("tag,expected", [
    ("v1.2.0", ("stable", "", (1, 2, 0))),
    ("chat-v1.1.24", ("app", "chat", (1, 1, 24))),
    ("brain-v1.1.9", ("app", "brain", (1, 1, 9))),
    ("messaggi-v1.1.22", ("app", "messaggi", (1, 1, 22))),
    ("finance-v0.1.0", ("app", "finance", (0, 1, 0))),
    ("mail-v0.1.0", ("app", "mail", (0, 1, 0))),
    ("desktop-v0.3.2", ("desktop", "", (0, 3, 2))),
    ("ios-chat-v1.0.3", ("ios", "chat", (1, 0, 3))),
    ("install-v1.2.0", ("install", "", (1, 2, 0))),
])
def test_release_families(tag, expected):
    assert cl.classify(tag) == expected


@pytest.mark.parametrize("tag", ["install-dev", "desktop-latest", "pr/12", "v1.2", "v1.2.0-rc1", "foo-v1.0.0", "chat-latest"])
def test_not_release_tags(tag):
    assert cl.classify(tag) is None


@pytest.fixture
def repo(tmp_path, monkeypatch):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

    def run(*a):
        subprocess.run(["git", *a], cwd=tmp_path, env=env, check=True, capture_output=True)

    def commit(path, msg):
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(msg)
        run("add", "-A")
        run("commit", "-m", msg)

    run("init", "-q")
    commit("README", "chore: init")
    run("tag", "v1.1.0")
    commit("apps/brain-android/app-chat/a.kt", "feat(chat): first")
    run("tag", "chat-v1.1.1")
    commit("server/x.py", "fix(server): second")
    commit("apps/brain-android/app-chat/b.kt", "feat(chat): third")
    run("tag", "chat-v1.1.2")
    run("tag", "desktop-latest")
    run("tag", "install-dev")
    run("tag", "v1.1.3")
    commit("apps/brain-android/app-chat/c.kt", "fix(chat): after")
    run("tag", "chat-v1.1.3")
    run("tag", "ios-chat-v1.0.0")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cl, "app_paths", lambda: {"eri-chat": ["apps/brain-android/app-chat"]})
    return tmp_path


def test_layout(repo):
    text = "\n".join(cl.build("v1.1.0")[1:])
    assert text.index("## Unreleased") < text.index("## v1.1.3")
    unreleased, stable = text.split("## v1.1.3")
    assert "`chat-v1.1.3`" in unreleased and "`ios-chat-v1.0.0`" in unreleased
    assert "`chat-v1.1.1`" in stable and "`chat-v1.1.2`" in stable
    assert "desktop-latest" not in text and "install-dev" not in text
    # a per-app release lists only the changes that touched its paths since its previous release
    after_1_1_2 = stable.split("`chat-v1.1.2`")[1]
    assert "feat(chat):** third" in after_1_1_2 and "second" not in after_1_1_2.split("\n- ")[0]
    assert "### Apps and installers" in stable and "### Apps and installers" in unreleased


def test_idempotent(repo):
    assert cl.build("v1.1.0") == cl.build("v1.1.0")


def test_unknown_since(repo):
    assert cl.build("v9.9.9") is None
