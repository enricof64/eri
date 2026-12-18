# SPDX-License-Identifier: MPL-2.0
"""Image tag channels: main publishes `dev`, only a stable v* tag moves `latest`.

Static checks on images.yml / publish.yml plus a behavioural test of
.github/scripts/image-channel.sh against a throw-away git "remote".
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/image-channel.sh"
IMAGES = (ROOT / ".github/workflows/images.yml").read_text()
PUBLISH = (ROOT / ".github/workflows/publish.yml").read_text()


def code_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]


# ── workflow structure ───────────────────────────────────────────────────────
def test_main_retag_and_build_use_dev_not_latest():
    code = "\n".join(code_lines(IMAGES))
    retag = re.search(r"imagetools create[^\n]*", code).group(0)
    assert ":dev" in retag and ":latest" not in retag
    assert "type=raw,value=dev,enable={{is_default_branch}}" in code
    # the old main-driven latest is gone: `latest` is only driven by the Channel step
    assert "value=latest,enable={{is_default_branch}}" not in code
    assert "value=latest,enable=${{ steps.canale.outputs.latest == 'true' }}" in code


def test_automatic_latest_of_metadata_action_is_off():
    assert re.search(r"flavor:\s*\|\s*\n\s*latest=false", IMAGES)


def test_tag_builds_version_tags_and_prerelease_skips_minor_major():
    code = "\n".join(code_lines(IMAGES))
    assert "type=semver,pattern={{version}}" in code
    for p in ("{{major}}.{{minor}}", "{{major}}"):
        assert f"type=semver,pattern={p},enable=${{{{ !contains(github.ref_name, '-') }}}}" in code


def test_channel_step_runs_before_metadata():
    assert IMAGES.index("id: canale") < IMAGES.index("id: meta")
    assert "image-channel.sh" in IMAGES


def test_publish_triggers_main_and_v_tags():
    assert 'tags: ["v*"]' in PUBLISH and "branches: [main]" in PUBLISH


# ── image-channel.sh ─────────────────────────────────────────────────────────
@pytest.fixture()
def remote(tmp_path):
    def g(*a, cwd=None):
        subprocess.run(["git", *a], cwd=cwd or tmp_path / "r", check=True, capture_output=True,
                       env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                            "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path)})
    (tmp_path / "r").mkdir()
    g("init", "-q")
    g("-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "x")

    def tags(*names):
        for n in names:
            g("tag", n)
        return str(tmp_path / "r")
    return tags


def channel(ref: str, remote_path: str) -> str:
    r = subprocess.run(["bash", str(SCRIPT), ref, remote_path], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return re.search(r"^latest=(\w+)$", r.stdout, re.M).group(1)


def test_main_never_moves_latest(remote):
    path = remote("v1.0.0")
    assert channel("refs/heads/main", path) == "false"
    assert channel("refs/pull/3/merge", path) == "false"


def test_stable_tag_moves_latest(remote):
    path = remote("v1.4.2")
    assert channel("refs/tags/v1.4.2", path) == "true"


def test_highest_wins_numerically(remote):
    path = remote("v1.9.0", "v1.10.0")
    assert channel("refs/tags/v1.10.0", path) == "true"
    assert channel("refs/tags/v1.9.0", path) == "false"


@pytest.mark.parametrize("tag", ["v1.5.0-rc.1", "v1.5.0-dev", "v1.5.0-rc1+build", "v1.5", "v1.5.0.1", "v2"])
def test_prerelease_or_odd_suffix_never_moves_latest(remote, tag):
    path = remote("v1.4.2", tag)
    assert channel(f"refs/tags/{tag}", path) == "false"


def test_prerelease_of_higher_version_does_not_hide_stable(remote):
    # v1.5.0-rc.1 exists, v1.4.2 is still the highest STABLE tag
    path = remote("v1.4.2", "v1.5.0-rc.1")
    assert channel("refs/tags/v1.4.2", path) == "true"


def test_unreachable_remote_fails_closed():
    assert channel("refs/tags/v1.0.0", "/nonexistent/remote") == "false"
