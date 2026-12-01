# SPDX-License-Identifier: AGPL-3.0-only
"""Project preparation: `prepare_init` and `prepare_clone` for the Nuovo
progetto flow (SPEC §112). Real git in a tmpdir, no network, fictional
project «Acme»."""
import os
import pytest
from conftest import make_repo, requires_git
from fastapi.testclient import TestClient

from code_runner import api, engine, forges, workspace
from code_runner.paths import PathError

pytestmark = requires_git

AUTH_HEADER = {"Authorization": "Bearer runner-token"}


@pytest.fixture
def forge_world(env, tmp_path):
    """A bare origin repo reachable via file:// (simulating a forge with owner/repo structure)."""
    root = env["root"]
    origin = tmp_path / "forge"
    origin.mkdir()

    # Create owner/repo structure: origin/alice/acme.git
    (origin / "alice").mkdir()
    bare_repo = origin / "alice" / "acme.git"
    make_repo(str(bare_repo), files={"README.md": "Acme Project\n", "main.py": "def main(): pass\n"})
    # Convert to bare repo
    import subprocess
    subprocess.run(["git", "-C", str(bare_repo), "config", "--bool", "core.bare", "true"],
                   check=True, capture_output=True)

    yield {
        "root": root,
        "origin": origin,
        "bare_repo": bare_repo,
        "git_url": f"file://{origin}",  # file:// URL pointing to forge root
    }


@pytest.fixture
def client(env):
    """TestClient with the manager initialized (env fixture ensures settings are set)."""
    from code_runner.sessions import Manager
    m = Manager()

    async def factory(sess, run_no, model):
        raise AssertionError("no engine in project prepare tests")

    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c
    api.MANAGER = None


class TestPrepareInit:
    """Tests for workspace.prepare_init()."""

    def test_init_with_git(self, env):
        """prepare_init with git_init=True creates a git repo on main with one commit."""
        result = workspace.prepare_init("notes", git_init=True, s=api.settings())

        # Check return value
        assert result["path"] == "notes"
        assert result["created"] is True
        assert result["reused"] is False
        assert result["git"] is True

        # Check folder exists
        target = os.path.join(env["root"], "notes")
        assert os.path.isdir(target)
        assert os.path.isdir(os.path.join(target, ".git"))

        # Check main branch with one commit
        import subprocess
        branch = subprocess.run(
            ["git", "-C", target, "rev-parse", "--abbrev-ref", "HEAD"],
            check=True, capture_output=True, text=True
        ).stdout.strip()
        assert branch == "main"

        log = subprocess.run(
            ["git", "-C", target, "log", "--oneline"],
            check=True, capture_output=True, text=True
        ).stdout.strip()
        lines = log.splitlines()
        assert len(lines) == 1
        assert "Initial commit" in lines[0]

    def test_init_without_git(self, env):
        """prepare_init with git_init=False creates a non-git folder."""
        result = workspace.prepare_init("plain", git_init=False, s=api.settings())

        assert result["path"] == "plain"
        assert result["created"] is True
        assert result["git"] is False

        target = os.path.join(env["root"], "plain")
        assert os.path.isdir(target)
        assert not os.path.exists(os.path.join(target, ".git"))

    def test_init_duplicate_name_raises(self, env):
        """A second init with the same name raises PathError."""
        workspace.prepare_init("notes", git_init=True, s=api.settings())

        with pytest.raises(PathError) as exc_info:
            workspace.prepare_init("notes", git_init=True, s=api.settings())

        assert exc_info.value.code == "workspace.exists"

    def test_init_invalid_names_raise(self, env):
        """Invalid folder names raise PathError."""
        # Path traversal
        with pytest.raises(PathError) as exc:
            workspace.prepare_init("../x", s=api.settings())
        assert exc.value.code == "clone.name"

        # Hidden name
        with pytest.raises(PathError) as exc:
            workspace.prepare_init(".hidden", s=api.settings())
        assert exc.value.code == "clone.name"

        # .git suffix
        with pytest.raises(PathError) as exc:
            workspace.prepare_init("repo.git", s=api.settings())
        assert exc.value.code == "clone.name"


class TestPrepareClone:
    """Tests for workspace.prepare_clone()."""

    def test_clone_creates_folder(self, env, forge_world):
        """prepare_clone creates <root>/<name> with origin remote."""
        forge = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url=forge_world["git_url"],
            owner="alice",
            repo="acme",
            token="",
        )

        result = workspace.prepare_clone("acme", forge, s=api.settings())

        assert result["path"] == "acme"
        assert result["created"] is True
        assert result["reused"] is False

        # Check folder and git structure
        target = os.path.join(env["root"], "acme")
        assert os.path.isdir(target)
        assert os.path.isdir(os.path.join(target, ".git"))

        # Check files from the bare repo
        assert os.path.exists(os.path.join(target, "README.md"))
        assert os.path.exists(os.path.join(target, "main.py"))

    def test_clone_with_upstream(self, env, forge_world):
        """prepare_clone sets upstream when given an upstream_url."""
        forge = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url=forge_world["git_url"],
            owner="alice",
            repo="acme",
            token="",
        )

        upstream_url = f"file://{forge_world['origin']}/alice/acme.git"
        result = workspace.prepare_clone(
            "fork-acme", forge, upstream_url=upstream_url, s=api.settings()
        )

        assert result["created"] is True

        target = os.path.join(env["root"], "fork-acme")
        import subprocess
        remotes = subprocess.run(
            ["git", "-C", target, "config", "--get-regexp", r"^remote\."],
            capture_output=True, text=True, check=True
        ).stdout
        assert "upstream" in remotes

    def test_clone_idempotent(self, env, forge_world):
        """A second prepare_clone with same forge returns reused=True."""
        forge = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url=forge_world["git_url"],
            owner="alice",
            repo="acme",
            token="",
        )

        # First call
        result1 = workspace.prepare_clone("app", forge, s=api.settings())
        assert result1["created"] is True

        # Second call with same forge
        result2 = workspace.prepare_clone("app", forge, s=api.settings())
        assert result2["created"] is False
        assert result2["reused"] is True

    def test_clone_different_origin_raises(self, env, forge_world):
        """prepare_clone raises when folder exists with a different origin."""
        forge1 = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url=forge_world["git_url"],
            owner="alice",
            repo="acme",
            token="",
        )

        workspace.prepare_clone("project", forge1, s=api.settings())

        # Different forge (different repo URL)
        forge2 = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url="https://github.com/",
            owner="other",
            repo="repo",
            token="",
        )

        with pytest.raises(PathError) as exc:
            workspace.prepare_clone("project", forge2, s=api.settings())
        assert exc.value.code == "workspace.exists"

    def test_clone_invalid_names_raise(self, env):
        """Invalid folder names raise PathError."""
        forge = forges.Forge(
            provider="github",
            api_url="https://api.github.com",
            git_url="https://github.com/",
            owner="owner",
            repo="repo",
            token="",
        )

        with pytest.raises(PathError) as exc:
            workspace.prepare_clone("../bad", forge, s=api.settings())
        assert exc.value.code == "clone.name"

        with pytest.raises(PathError) as exc:
            workspace.prepare_clone(".hidden", forge, s=api.settings())
        assert exc.value.code == "clone.name"


class TestProjectsPrepareEndpoint:
    """Tests for POST /projects/prepare HTTP endpoint."""

    def test_endpoint_init_kind(self, client, env):
        """POST /projects/prepare with kind=init returns 200."""
        resp = client.post(
            "/projects/prepare",
            headers=AUTH_HEADER,
            json={"kind": "init", "name": "newproj", "git_init": True}
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["path"] == "newproj"
        assert data["created"] is True

        target = os.path.join(env["root"], "newproj")
        assert os.path.isdir(target)

    def test_endpoint_clone_without_forge(self, client):
        """POST /projects/prepare with kind=clone but no forge returns 422."""
        resp = client.post(
            "/projects/prepare",
            headers=AUTH_HEADER,
            json={"kind": "clone", "name": "clone", "forge": None}
        )

        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "clone.forge"

    def test_endpoint_auth_required(self, client):
        """POST /projects/prepare without auth returns 401."""
        resp = client.post(
            "/projects/prepare",
            json={"kind": "init", "name": "test"}
        )

        assert resp.status_code == 401


class TestNewProjectNote:
    """Tests for NEW_PROJECT_NOTE in PiEngine.command()."""

    def test_new_project_note_in_command(self):
        """PiEngine.command() includes NEW_PROJECT_NOTE."""
        argv = engine.PiEngine.command(
            model="eri",
            sid="a" * 32,
            context_files=True,
            reply_language="",
            host_tools=False,
            full_access=False,
        )

        # Find the --append-system-prompt flag followed by NEW_PROJECT_NOTE
        argv_str = " ".join(argv)
        assert engine.NEW_PROJECT_NOTE in argv_str

        # Verify it comes after --append-system-prompt
        assert "--append-system-prompt" in argv
        idx = -1
        for i, arg in enumerate(argv):
            if arg == "--append-system-prompt" and i + 1 < len(argv):
                if engine.NEW_PROJECT_NOTE in argv[i + 1]:
                    idx = i
                    break
        assert idx >= 0, "NEW_PROJECT_NOTE not found after --append-system-prompt"

    def test_new_project_note_content(self):
        """NEW_PROJECT_NOTE contains guidance about Nuovo progetto."""
        assert "Nuovo progetto" in engine.NEW_PROJECT_NOTE
        assert "fork" in engine.NEW_PROJECT_NOTE.lower()
        assert "clone" in engine.NEW_PROJECT_NOTE.lower() or "repository" in engine.NEW_PROJECT_NOTE.lower()
