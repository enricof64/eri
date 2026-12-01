# SPDX-License-Identifier: AGPL-3.0-only
"""Confinement, slug validation and the project picker."""
import os

import pytest

from code_runner import config, paths
from code_runner.paths import PathError

from conftest import make_repo, requires_git


@pytest.mark.parametrize("slug", ["app", "my-app", "x1", "a.b_c-d", "0day"])
def test_valid_slugs(env, slug):
    assert paths.validate_slug(slug) == slug


@pytest.mark.parametrize("slug", ["", "-x", ".x", "..", "My-App", "a/b", "a b", "x" * 64, "a..b",
                                  "café", "x\x00"])
def test_invalid_slugs(env, slug):
    with pytest.raises(PathError) as e:
        paths.validate_slug(slug)
    assert e.value.code == "slug.invalid"


@pytest.mark.parametrize("slug", ["repo.git", "wt-code-foo", "trailing."])
def test_reserved_slugs(env, slug):
    with pytest.raises(PathError):
        paths.validate_slug(slug)


def test_resolve_inside(env):
    (env["root"] / "proj" / "sub").mkdir(parents=True)
    assert paths.resolve("proj") == os.path.realpath(env["root"] / "proj")
    assert paths.resolve("proj/sub/") == os.path.realpath(env["root"] / "proj" / "sub")


@pytest.mark.parametrize("bad", ["", "/etc", "../x", "proj/../../x", ".", "a/b/c/d", ".hidden",
                                 "proj/.git"])
def test_resolve_refuses(env, bad):
    (env["root"] / "proj" / ".git").mkdir(parents=True)
    with pytest.raises(PathError):
        paths.resolve(bad)


def test_resolve_symlink_escape(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, env["root"] / "link")
    with pytest.raises(PathError) as e:
        paths.resolve("link")
    assert e.value.code == "path.outside"


def test_resolve_missing(env):
    with pytest.raises(PathError) as e:
        paths.resolve("nope")
    assert e.value.code == "path.not_found"


def test_within_root(env, tmp_path):
    (env["root"] / "a").mkdir()
    assert paths.within_root(str(env["root"] / "a"))
    assert not paths.within_root(str(env["root"]))
    assert not paths.within_root(str(tmp_path))


def test_root_problem_refuses_mnt_user(monkeypatch, use_platform):
    use_platform("unraid")
    monkeypatch.setenv("CODE_ROOT", "/mnt/user/projects")
    monkeypatch.setenv("CODE_HOST_ROOT", "")
    config.reset()
    assert "not allowed" in config.root_problem()
    monkeypatch.setenv("CODE_ROOT", "/mnt/cache/projects")
    config.reset()
    assert config.root_problem() is None
    monkeypatch.setenv("CODE_HOST_ROOT", "/mnt/user/projects")
    config.reset()
    assert config.root_problem() is not None
    config.reset()


def test_host_path_translation(env):
    s = config.settings()
    assert s.host_path(str(env["root"] / "x")) == "/host/projects/x"
    assert s.host_path(str(env["state"] / "sessions" / "a")) == "/host/state/sessions/a"
    with pytest.raises(ValueError):
        s.host_path("/etc/passwd")


@requires_git
def test_listing(env):
    make_repo(env["root"] / "repo1")
    (env["root"] / "plain").mkdir()
    (env["root"] / ".hidden").mkdir()
    (env["root"] / "wt-code-repo1-abc").mkdir()
    (env["root"] / "file.txt").write_text("x")
    rows = {r["path"]: r for r in paths.listing(details=True)}
    assert set(rows) == {"repo1", "plain"}
    assert rows["repo1"]["path"] == "repo1" and rows["repo1"]["git"] is True and rows["repo1"]["kind"] == "repo"
    assert rows["repo1"]["branch"] == "main" and rows["repo1"]["dirty"] is False
    assert rows["repo1"]["remotes"] == [] and rows["repo1"]["openspec"] is False
    assert rows["repo1"]["openspec_specs"] == 0 and rows["repo1"]["forks"] == 0
    # Check last_commit for the repo
    assert "last_commit" in rows["repo1"] and rows["repo1"]["last_commit"] is not None
    lc = rows["repo1"]["last_commit"]
    assert "sha" in lc and "subject" in lc and "date" in lc
    assert len(lc["sha"]) > 0 and isinstance(lc["subject"], str) and len(lc["date"]) > 0
    assert rows["plain"]["git"] is False
    (env["root"] / "repo1" / "new.txt").write_text("x")
    assert {r["path"]: r for r in paths.listing(details=True)}["repo1"]["dirty"] is True
    assert "wt-code-repo1-abc" in {r["path"] for r in paths.listing(include_worktrees=True)}


@requires_git
def test_listing_expands_project_groups(env):
    """A folder with a `.projects-group` marker is not a project: its content
    is listed in its place (`acme/app`, `acme/wt/…`), up to the depth cap."""
    g = env["root"] / "acme"
    g.mkdir()
    (g / ".projects-group").write_text("")
    make_repo(g / "app")
    (g / "wt").mkdir()
    (g / "wt" / ".projects-group").write_text("")
    (g / "wt" / "feature-x").mkdir()
    (g / "notes").mkdir()
    make_repo(env["root"] / "solo")
    rows = {r["path"]: r for r in paths.listing()}
    assert {"acme/app", "acme/wt/feature-x", "acme/notes", "solo"} <= set(rows)
    assert "acme" not in rows and "acme/wt" not in rows
    assert rows["acme/app"]["kind"] == "repo"
    assert paths.resolve("acme/app").endswith("/acme/app")


def test_root_problem_generic_has_no_unraid_rule(monkeypatch):
    monkeypatch.setenv("CODE_ROOT", "/mnt/user/projects")
    monkeypatch.setenv("CODE_HOST_ROOT", "")
    config.reset()
    assert config.root_problem() is None
    config.reset()
