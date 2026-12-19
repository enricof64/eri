# SPDX-License-Identifier: MPL-2.0
"""The repo-less install: scripts/make-install-bundle.sh (the tarball), get.sh (the bootstrap), the stable/dev
channels and the rule "only a stable promotion is GitHub's latest" (install-bundle.yml, install-promote.yml)."""
import hashlib
import http.server
import os
import re
import shutil
import subprocess
import tarfile
import threading
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
MAKE = ROOT / "scripts/make-install-bundle.sh"
GET = ROOT / "get.sh"
WF = ROOT / ".github/workflows"
needs_gnu_tar = pytest.mark.skipif("GNU tar" not in subprocess.run(["tar", "--version"], capture_output=True, text=True).stdout,
                                   reason="GNU tar needed")


def build(out, *args):
    return subprocess.run(["bash", str(MAKE), "--out", str(out), *args], cwd=ROOT, capture_output=True, text=True)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def dev_bundle(tmp_path_factory):
    out = tmp_path_factory.mktemp("dev")
    r = build(out)
    assert r.returncode == 0, r.stderr
    return out


@needs_gnu_tar
def test_two_builds_are_identical(dev_bundle, tmp_path):
    assert build(tmp_path).returncode == 0
    assert sha(tmp_path / "eri-install.tar.gz") == sha(dev_bundle / "eri-install.tar.gz")
    assert (tmp_path / "SHA256SUMS").read_text() == (dev_bundle / "SHA256SUMS").read_text()


@needs_gnu_tar
def test_members_are_sorted_with_fixed_metadata(dev_bundle):
    with tarfile.open(dev_bundle / "eri-install.tar.gz") as t:
        ms = t.getmembers()
    names = [m.name for m in ms]
    assert names == sorted(names)
    assert {(m.mtime, m.uid, m.gid, m.uname) for m in ms} == {(0, 0, 0, "")}
    assert next(m for m in ms if m.name == "install.sh").mode & 0o111      # still executable


@needs_gnu_tar
def test_bundle_has_every_file_install_sh_references_and_nothing_else(dev_bundle):
    with tarfile.open(dev_bundle / "eri-install.tar.gz") as t:
        names = set(t.getnames())
    text = (ROOT / "install.sh").read_text() + "".join(p.read_text() for p in (ROOT / "install").glob("*.sh"))
    refs = set(re.findall(r'\$ROOT/((?:install|scripts|models)/[A-Za-z0-9_.-]+\.[a-z]+)', text))
    refs |= set(re.findall(r"docker-compose(?:\.[a-z-]+)?\.yml", text)) - {"docker-compose.override.yml"}
    assert refs and refs <= names, sorted(refs - names)
    assert {"install.sh", ".env.essential", "BUNDLE", "install/smoke.py"} <= names
    for bad in ("tests", "apps", "docs", ".git", "brain-assist", "eri-core"):
        assert not any(n == bad or n.startswith(bad + "/") for n in names), bad
    assert (dev_bundle / "eri-install.tar.gz").stat().st_size < 2_000_000


def test_channels_and_pinning(tmp_path):
    r = build(tmp_path / "s", "--channel", "stable", "--version", "1.2.3", "--image-tag", "sha-abc1234")
    assert r.returncode == 0, r.stderr
    with tarfile.open(tmp_path / "s/eri-install.tar.gz") as t:
        b = t.extractfile("BUNDLE").read().decode()
    assert "version=1.2.3\nchannel=stable\n" in b and "image_tag=sha-abc1234\n" in b
    for args in (["--channel", "stable"], ["--channel", "stable", "--version", "1.2.3"],
                 ["--channel", "stable", "--version", "1.2.3", "--image-tag", "latest"],
                 ["--channel", "stable", "--version", "x", "--image-tag", "1.2.3"], ["--channel", "beta"]):
        assert build(tmp_path / "bad", *args).returncode != 0, args


# ── get.sh against a local stand-in for the GitHub release URLs (file://) ─────────────────────────────────────────
def fake_bundle(d, label):
    """A tiny bundle whose install.sh prints which bundle it is, its arguments and SB_TAG."""
    src = d / ("src-" + label)
    src.mkdir(parents=True)
    (src / "install.sh").write_text('#!/bin/sh\necho "RAN %s args=$* SB_TAG=${SB_TAG:-}"\n' % label)
    (src / "install.sh").chmod(0o755)
    (src / "BUNDLE").write_text("version=%s\nchannel=x\ncommit=c\nimage_tag=%s\n" % (label, "pin-" + label))
    return src


def publish(rel, sub, label, tmp):
    src = fake_bundle(tmp, label)
    dst = rel / sub
    dst.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-czf", str(dst / "eri-install.tar.gz"), "-C", str(src), "."], check=True)
    (dst / "SHA256SUMS").write_text("%s  eri-install.tar.gz\n" % sha(dst / "eri-install.tar.gz"))
    return dst


def get(rel, cwd, *args, env=None):
    e = {"PATH": os.environ["PATH"], "ERI_RELEASES_URL": rel.as_uri()}
    e.update(env or {})
    return subprocess.run(["sh", str(GET), *args], cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def releases(tmp_path):
    rel = tmp_path / "rel"
    publish(rel, "latest/download", "stable", tmp_path)
    publish(rel, "download/install-v1.2.3", "v123", tmp_path)
    publish(rel, "download/install-dev", "dev", tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    return rel, work


@pytest.mark.parametrize("args,label", [([], "stable"), (["--channel", "dev"], "dev"), (["--version", "dev"], "dev"),
                                        (["--version", "1.2.3"], "v123")])
def test_get_selects_the_channel_and_pins_the_images(releases, args, label):
    rel, work = releases
    r = get(rel, work, *args, "--dry-run", "--profile", "memory")
    assert r.returncode == 0, r.stderr
    assert "RAN %s args=--dry-run --profile memory SB_TAG=pin-%s" % (label, label) in r.stdout
    assert "verified" in r.stdout and not (work / "eri/.download").exists()


def test_get_keeps_a_sb_tag_the_user_set(releases):
    rel, work = releases
    assert "SB_TAG=mine" in get(rel, work, env={"SB_TAG": "mine"}).stdout


def test_get_refuses_a_bad_checksum_and_unpacks_nothing(releases):
    rel, work = releases
    (rel / "latest/download/SHA256SUMS").write_text("0" * 64 + "  eri-install.tar.gz\n")
    r = get(rel, work)
    assert r.returncode != 0 and "CHECKSUM MISMATCH" in r.stderr and "RAN" not in r.stdout
    assert not (work / "eri/install.sh").exists()


def test_get_refuses_a_missing_checksum_line(releases):
    rel, work = releases
    (rel / "latest/download/SHA256SUMS").write_text("")
    assert get(rel, work).returncode != 0 and not (work / "eri/install.sh").exists()


def test_get_refuses_a_non_empty_directory_unless_forced(releases):
    rel, work = releases
    (work / "eri").mkdir()
    (work / "eri/mine.txt").write_text("keep")
    r = get(rel, work)
    assert r.returncode != 0 and "not empty" in r.stderr and not (work / "eri/install.sh").exists()
    assert get(rel, work, "--force").returncode == 0 and (work / "eri/mine.txt").read_text() == "keep"


def test_get_writes_only_in_the_target_directory(releases):
    rel, work = releases
    get(rel, work)
    assert sorted(p.name for p in work.iterdir()) == ["eri"]


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_shellcheck_clean():
    for f in (GET, MAKE, ROOT / "scripts/verify-install-images.sh"):
        assert subprocess.run(["shellcheck", str(f)], capture_output=True, text=True).returncode == 0, f


def test_get_is_short_posix_sh():
    text = GET.read_text()
    assert text.startswith("#!/bin/sh") and "set -eu" in text and len(text.splitlines()) <= 60
    assert "sudo" not in text.replace("No sudo", "")


# ── the image check ────────────────────────────────────────────────────────────────────────────────────────────────
class Registry(http.server.BaseHTTPRequestHandler):
    good = "1.2.3"

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"token": "t"}')

    def do_HEAD(self):
        self.send_response(200 if self.path.endswith("/manifests/" + self.good) else 404)
        self.end_headers()


def run_verify(tag, good):
    Registry.good = good
    srv = http.server.HTTPServer(("127.0.0.1", 0), Registry)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_port
    try:
        return subprocess.run(["bash", str(ROOT / "scripts/verify-install-images.sh"), tag, "ghcr.io/o/r"], capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], "SB_VERIFY_REGISTRY_URL": url, "SB_VERIFY_TOKEN_URL": url + "/token"})
    finally:
        srv.shutdown()


def test_verify_images_passes_and_fails():
    assert run_verify("1.2.3", "1.2.3").returncode == 0
    r = run_verify("1.2.4", "1.2.3")
    assert r.returncode != 0 and "MISSING" in r.stdout


def test_verified_images_are_the_ones_install_sh_can_start():
    text = (ROOT / "install.sh").read_text()
    started = set()
    for m in re.finditer(r'^\s*(?:CORE|BUILT)="([^"]+)"', text, re.M):
        started |= set(m.group(1).split()) - {"postgres"}
    started |= {"eri-core"}
    listed = set(re.search(r'^IMAGES="([^"]+)"', (ROOT / "scripts/verify-install-images.sh").read_text(), re.M).group(1).split())
    assert started <= listed, sorted(started - listed)


# ── workflows: only a stable promotion is GitHub's "latest" ───────────────────────────────────────────────────────
def wf(name):
    return yaml.safe_load((WF / name).read_text()), (WF / name).read_text()


def test_dev_release_is_a_prerelease_and_never_latest():
    d, text = wf("install-bundle.yml")
    assert "--prerelease --latest=false" in text and "--latest=true" not in text and "--latest\n" not in text
    assert d["permissions"] == {"contents": "read"} and d["jobs"]["dev"]["permissions"] == {"contents": "write"}
    assert "environment" not in d["jobs"]["dev"] and d["jobs"]["dev"]["needs"] == "check"
    assert "tags" not in (d.get(True) or d["on"])["push"]


def test_stable_is_gated_pinned_verified_and_the_only_latest():
    d, text = wf("install-promote.yml")
    job = d["jobs"]["promote"]
    assert d["permissions"] == {"contents": "read"} and job["environment"] == "release" and job["permissions"] == {"contents": "write"}
    assert text.count("--latest=true") == 1 and "--latest=false" in text      # publish = latest; demote clears it
    assert text.index("verify-install-images.sh") < text.index("gh release create")   # images checked BEFORE publishing
    assert "--image-tag" in text and "never latest" in text
    inp = (d.get(True) or d["on"])["workflow_dispatch"]["inputs"]
    assert inp["channel"]["default"] == "stable" and inp["version"]["required"] is True
    assert "is the current latest" in text                                     # the current latest cannot be demoted


def test_no_other_workflow_marks_the_install_release_or_a_prerelease_latest():
    for p in WF.glob("*.yml"):
        if p.name == "install-promote.yml":
            continue
        assert "--latest=true" not in p.read_text(), p.name


def test_actions_are_sha_pinned():
    for n in ("install-bundle.yml", "install-promote.yml"):
        for m in re.finditer(r"uses:\s*(\S+)", (WF / n).read_text()):
            assert re.search(r"@[0-9a-f]{40}$", m.group(1)), (n, m.group(1))
