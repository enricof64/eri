# SPDX-License-Identifier: MPL-2.0
"""Host-side git reads pause the session's sandbox and always unpause it."""
import pytest

from code_runner import browse, freeze, paths, sandbox, workspace

from conftest import make_repo, requires_git


@pytest.fixture
def calls(monkeypatch):
    log = []

    def fake(verb, name):
        log.append((verb, name))
        return True
    monkeypatch.setattr(freeze, "docker", fake)
    freeze._paths.clear()
    freeze._holds.clear()
    yield log
    freeze._paths.clear()
    freeze._holds.clear()


def test_pause_then_unpause_in_order(calls, tmp_path):
    freeze.register("eri-code-aaa-1", [str(tmp_path)])
    with freeze.frozen(str(tmp_path / "sub")) as paused:
        assert paused is True
        assert calls == [("pause", "eri-code-aaa-1")]
    assert calls == [("pause", "eri-code-aaa-1"), ("unpause", "eri-code-aaa-1")]


def test_unpause_on_exception(calls, tmp_path):
    freeze.register("eri-code-aaa-1", [str(tmp_path)])
    with pytest.raises(RuntimeError):
        with freeze.frozen(str(tmp_path)):
            raise RuntimeError("boom")
    assert calls[-1] == ("unpause", "eri-code-aaa-1")


def test_no_pause_when_nothing_is_running(calls, tmp_path):
    with freeze.frozen(str(tmp_path)) as paused:
        assert paused is False
    freeze.register("eri-code-aaa-1", [str(tmp_path / "other")])
    with freeze.frozen(str(tmp_path)):
        pass
    freeze.unregister("eri-code-aaa-1")
    with freeze.frozen(str(tmp_path / "other")):
        pass
    assert calls == []


def test_nested_freeze_pauses_once(calls, tmp_path):
    freeze.register("c1", [str(tmp_path)])
    with freeze.frozen(str(tmp_path)):
        with freeze.frozen(str(tmp_path)):
            pass
        assert calls == [("pause", "c1")]
    assert calls == [("pause", "c1"), ("unpause", "c1")]


def test_a_failed_pause_does_not_block_the_call(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(freeze, "docker", lambda v, n: seen.append(v) or False)
    freeze._paths.clear()
    freeze.register("c1", [str(tmp_path)])
    with freeze.frozen(str(tmp_path)) as paused:
        assert paused is False
    assert seen == ["pause"]                       # nothing to unpause
    freeze._paths.clear()


def test_unregister_forgets_the_container(calls, tmp_path):
    freeze.register("c1", [str(tmp_path)])
    freeze.unregister("c1")
    with freeze.frozen(str(tmp_path)):
        pass
    assert calls == []


@requires_git
def test_workspace_reads_freeze_around_git(env, calls):
    ws = workspace.create_new("f" * 32, "frz")
    freeze.register("eri-code-fff-1", [ws.path])
    workspace.fingerprint(ws)
    workspace.diff(ws)
    workspace.is_dirty(ws)
    verbs = [v for v, _ in calls]
    assert verbs and verbs.count("pause") == verbs.count("unpause") and verbs[0] == "pause"
    assert verbs[-1] == "unpause"


@requires_git
def test_browse_and_paths_git_freeze(env, calls):
    repo = env["root"] / "proj"
    make_repo(repo)
    freeze.register("c9", [str(repo)])
    paths._git(str(repo), "status", "--porcelain")
    browse._ignored(str(repo), str(repo), [("x.txt", False)])
    assert [v for v, _ in calls] == ["pause", "unpause", "pause", "unpause"]


def test_pause_is_released_even_when_git_raises(env, calls, monkeypatch):
    ws = workspace.create_new("e" * 32, "frz2")
    freeze.register("c2", [ws.path])
    monkeypatch.setattr(workspace, "git", lambda *a, **k: (_ for _ in ()).throw(workspace.GitError("x")))
    with pytest.raises(workspace.GitError):
        workspace.is_dirty(ws)
    assert [v for v, _ in calls] == ["pause", "unpause"]


def test_pipe_stop_unregisters(monkeypatch, tmp_path):
    import asyncio
    freeze._paths.clear()
    freeze.register("c3", [str(tmp_path)])

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(sandbox, "kill", noop)
    monkeypatch.setattr(sandbox, "unpause", noop)
    asyncio.run(sandbox.Pipe(["true"], "c3").stop())
    assert "c3" not in freeze._paths
