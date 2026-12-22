# SPDX-License-Identifier: MPL-2.0
"""SPEC §135: the generated agent catalog (TOOLCHAINS.md + env.sh) and the update script."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "scripts"))
_spec = importlib.util.spec_from_file_location("toolchains_catalog", os.path.join(HERE, "scripts", "toolchains_catalog.py"))
cat = importlib.util.module_from_spec(_spec)
sys.modules["toolchains_catalog"] = cat
_spec.loader.exec_module(cat)

LINKS = {
    "jdk/17": "x", "jdk/21": "x", "jdk/25": "x", "jdk/default": "@21",
    "gradle/dists/8.14.3": "x", "gradle/dists/9.9.3": "x", "gradle/default": "@dists/9.9.3", "gradle/ro-cache": "x",
    "android-sdk": "x", "node/20": "x", "node/22": "x", "node/default": "@22", "node/npm-cache": "x",
    "python/3.12": "x", "python/3.13": "x", "python/wheels": "x", "go/root": "x", "go/proxy": "x",
    "rust/toolchain": "x", "swift/root": "x", "xtool": "x",
}
BINS = {"uv": "x", "python3.12": "x", "python3.13": "x", "jq": "x", "xtool": "x"}
LOCK = {"generation": "g1", "created": "2026-12-22T00:00:00+00:00", "items": {
    "jdk-21": {"version": "jdk-21.0.13", "size_bytes": 1}, "swift": {"version": "swift-6.3.3"},
    "xtool": {"version": "1.26.0"}, "uv": {"version": "0.9.1"}, "go": {"version": "go1.27.4"},
    "rust": {"version": "1.100.0"}, "cli-jq": {"version": "jq-1.8.1"}}}


def test_every_sandbox_variable_is_exported_by_env_sh():
    """env.sh must not drift from code_runner/toolchains.py: env()."""
    from code_runner import config, toolchains
    v = toolchains.View(generation="g", jdks=(17, 21), jdk_default=21, android=True, gradle=("9.9.3",),
                        gradle_default="9.9.3", gradle_ro_cache=True, node=(22,), node_default=22,
                        npm_seed=True, pythons=("3.13",), wheels=True, go=True, go_proxy=True, rust=True,
                        swift=True, bin=True)
    s = config.Settings(toolchains_dir="/opt/eri-toolchains") if "toolchains_dir" in config.Settings.__dataclass_fields__ \
        else config.Settings()
    names = {e.split("=", 1)[0] for e in toolchains.env(s, v)}
    sh = cat.render_env(cat.view_of(LOCK, LINKS, BINS))
    exported = set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)=", sh))
    missing = {n for n in names if not n.startswith(("ERI_JDK_", "JAVA_HOME_")) and n not in exported}
    assert not missing, missing
    assert set(cat.SANDBOX_VARS) >= {n for n in names if not n.startswith(("ERI_JDK_", "JAVA_HOME_"))}


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_env_sh_is_self_locating_and_never_points_into_the_store_for_writes(tmp_path):
    root = tmp_path / "tc"
    cur = root / "current"
    for d in ("jdk/21/bin", "node/22/bin", "bin", "python/wheels"):
        os.makedirs(cur / d)
    os.symlink("21", cur / "jdk" / "default")
    os.symlink("22", cur / "node" / "default")
    links = {"jdk/21": "x", "jdk/default": "@21", "node/22": "x", "node/default": "@22", "python/wheels": "x"}
    (cur / "env.sh").write_text(cat.render_env(cat.view_of({}, links, {})))
    home = tmp_path / "home"
    home.mkdir()
    out = subprocess.run(["bash", "-c", f'. {cur}/env.sh; echo "$ERI_TOOLCHAINS|$JAVA_HOME|$GRADLE_USER_HOME|$UV_FIND_LINKS|$PATH"'],
                         env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout.strip()
    eri, java, gh, find, path = out.split("|")
    assert eri == str(cur) and java == f"{cur}/jdk/default" and find == f"{cur}/python/wheels"
    assert gh == f"{home}/.cache/gradle"                                   # writable cache, outside the store
    assert f"{cur}/jdk/default/bin" in path and f"{cur}/node/default/bin" in path and path.endswith("/usr/bin:/bin")


def test_catalog_mentions_what_is_there_and_what_is_planned():
    files = cat.render(LOCK, LINKS, BINS, "/data/tc")
    md = files["TOOLCHAINS.md"]
    for needle in ("jdk-21.0.13", "swift-6.3.3", "1.26.0", "9.9.3", "/data/tc/current", "/opt/eri-toolchains/current",
                   "heavy.lock", "Do not download", "## Planned / not installed", "iOS SDK", "env.sh",
                   "--offline", "uv venv", "xtool dev build", "For agent prompts"):
        assert needle in md, needle
    assert "ios-sdk" in md.lower() or "iOS SDK" in md
    assert "darwin" not in md.lower().replace("darwin swift", "")          # no Apple content or detail
    links = dict(LINKS, **{"ios-sdk": "x"})
    md2 = cat.render(dict(LOCK, items=dict(LOCK["items"], **{"ios-sdk": {"version": "Xcode 26.6"}})), links, BINS, "/data/tc")["TOOLCHAINS.md"]
    assert "is **not installed**" not in md2 and "Xcode 26.6" in md2


def test_catalog_carries_no_host_address_or_key():
    text = "\n".join(cat.render(LOCK, LINKS, BINS, "/data/tc").values())
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text)
    assert "ssh" not in text.lower() and "BEGIN" not in text


# ── toolchains_update.sh with stubbed git and docker ───────────────────────

UPDATE = os.path.join(HERE, "scripts", "toolchains_update.sh")


def _git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


def _setup(tmp_path, with_filler=True, docker_rc=0):
    origin, clone, d, bindir = tmp_path / "origin.git", tmp_path / "clone", tmp_path / "tc-dir", tmp_path / "bin"
    seed = tmp_path / "seed"
    for rel in ("code-runner/scripts/toolchains_fill.py", "code-runner/scripts/toolchains_catalog.py",
                "code-runner/toolchains/toolchains.yaml", "apps/brain-android/gradlew"):
        if not with_filler and rel.endswith("toolchains_fill.py"):
            continue
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text("x\n")
    _git("init", "-q", "-b", "main", str(seed))
    _git("add", ".", cwd=seed)
    _git("commit", "-q", "-m", "s", cwd=seed)
    _git("clone", "-q", "--bare", str(seed), str(origin))
    _git("clone", "-q", str(origin), str(clone))
    d.mkdir()
    (d / "tc" / "gens" / "g0").mkdir(parents=True)
    os.symlink("gens/g0", d / "tc" / "current")
    bindir.mkdir()
    (bindir / "docker").write_text(f"""#!/bin/bash
echo "docker $*" >> {tmp_path}/docker.log
case "$1" in
  inspect) printf 'PATH=/x\\nCODE_SANDBOX_IMAGE=img:1\\n' ;;
  rm) exit 0 ;;
  run) [ {docker_rc} -ne 0 ] && exit {docker_rc}
       mkdir -p {d}/tc/gens/g1 && echo '{{}}' > {d}/tc/gens/g1/eri-toolchains.json && echo cat > {d}/tc/gens/g1/TOOLCHAINS.md
       ln -sfn gens/g1 {d}/tc/current.new && mv -T {d}/tc/current.new {d}/tc/current ;;
esac
""")
    (bindir / "docker").chmod(0o755)
    return clone, d, bindir


def _run(tmp_path, clone, d, bindir):
    return subprocess.run(["bash", UPDATE], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "ERI_TC_DIR": str(d),
                               "ERI_TC_CLONE": str(clone)})


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("flock") is None, reason="needs git and flock")
def test_update_success_snapshots_from_git_and_ends_with_a_result_line(tmp_path):
    clone, d, bindir = _setup(tmp_path)
    r = _run(tmp_path, clone, d, bindir)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().splitlines()[-1].startswith("RESULT OK gen=g1 ")
    assert (d / "update-history.log").read_text().strip().splitlines()[-1].startswith("RESULT OK gen=g1")
    log = (tmp_path / "docker.log").read_text()
    assert "inspect code-runner" in log and "exec" not in log                  # never exec in a live container
    run_line = next(x for x in log.splitlines() if x.startswith("docker run"))
    assert "--mount type=bind" in run_line and " -v " not in run_line and "img:1" in run_line
    assert "--keep 3" in run_line and not (d / ".snap").exists()


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("flock") is None, reason="needs git and flock")
def test_update_fails_loudly_when_the_snapshot_is_incomplete(tmp_path):
    clone, d, bindir = _setup(tmp_path, with_filler=False)
    r = _run(tmp_path, clone, d, bindir)
    assert r.returncode != 0
    assert "RESULT FAIL" in r.stdout.splitlines()[-1] and "step=snapshot" in r.stdout.splitlines()[-1]
    assert "docker run" not in (tmp_path / "docker.log").read_text() if (tmp_path / "docker.log").exists() else True


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("flock") is None, reason="needs git and flock")
def test_update_reports_a_failed_fill_and_a_current_that_did_not_move(tmp_path):
    clone, d, bindir = _setup(tmp_path, docker_rc=3)
    r = _run(tmp_path, clone, d, bindir)
    assert r.returncode == 40 and "RESULT FAIL rc=40 step=fill" in r.stdout
    assert os.readlink(d / "tc" / "current") == "gens/g0"
    clone, d, bindir = _setup(tmp_path / "b")
    (bindir / "docker").write_text("#!/bin/bash\n[ \"$1\" = inspect ] && printf 'CODE_SANDBOX_IMAGE=i\\n'\nexit 0\n")
    r = _run(tmp_path, clone, d, bindir)
    assert "step=verify" in r.stdout and r.returncode == 51


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("flock") is None, reason="needs git and flock")
def test_update_refuses_to_run_twice_at_once(tmp_path):
    clone, d, bindir = _setup(tmp_path)
    import fcntl
    with open(d / ".update.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = _run(tmp_path, clone, d, bindir)
    assert r.returncode == 75 and "step=lock" in r.stdout
