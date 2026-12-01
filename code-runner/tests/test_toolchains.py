# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §135: the shared read-only toolchain cache in the sandboxes (runner side)."""
import json
import os

import pytest

from code_runner import config, sandbox, toolchains
from code_runner.engine import PiEngine
from code_runner.workspace import Workspace


def _pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def _touch(path, mode=0o755):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(path, mode)


def make_tree(root):
    """A filled toolchains dir: store items + one generation + current."""
    store = root / "store"
    gen = root / "gens" / "g1"
    items = {"jdk-17": "jdk/17", "jdk-21": "jdk/21", "gradle-9.8.2": "gradle/dists/9.8.2",
             "gradle-8.14.3": "gradle/dists/8.14.3", "gradle-cache": "gradle/ro-cache",
             "android-sdk": "android-sdk", "node-22": "node/22", "npm-cache": "node/npm-cache",
             "python": "python/3.12", "wheels": "python/wheels", "go": "go/root", "go-proxy": "go/proxy",
             "rust": "rust/toolchain"}
    for name, rel in items.items():
        d = store / f"{name}-k"
        d.mkdir(parents=True)
        link = gen / rel
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.relpath(d, link.parent), link)
    for n in (17, 21):
        _touch(str(store / f"jdk-{n}-k" / "bin" / "java"))
    for v in ("9.8.2", "8.14.3"):
        _touch(str(store / f"gradle-{v}-k" / "bin" / "gradle"))
    (store / "gradle-cache-k" / "modules-2").mkdir()
    (store / "android-sdk-k" / "platform-tools").mkdir()
    _touch(str(store / "node-22-k" / "bin" / "node"))
    (store / "npm-cache-k" / "_cacache").mkdir()
    (store / "npm-cache-k" / "_cacache" / "index").write_text("x")
    _touch(str(store / "go-k" / "bin" / "go"))
    _touch(str(store / "rust-k" / "bin" / "cargo"))
    os.symlink("21", gen / "jdk" / "default")
    os.symlink("dists/9.8.2", gen / "gradle" / "default")
    os.symlink("22", gen / "node" / "default")
    (gen / "bin").mkdir()
    (gen / toolchains.LOCK_FILE).write_text(json.dumps({"generation": "g1", "items": {
        "npm-cache": {"key": "k", "size_bytes": 1234}}}))
    os.symlink("gens/g1", root / "current")
    return root


@pytest.fixture
def tc(env, tmp_path, monkeypatch):
    root = make_tree(tmp_path / "toolchains")
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", str(root))
    config.reset()
    return root


def _ws(env):
    return Workspace(mode="new", path=f"{env['root']}/proj", sid="a" * 32)


def test_off_when_unset_or_missing(env, tmp_path, monkeypatch):
    assert toolchains.view(config.settings()) is None
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", str(tmp_path / "nope"))
    config.reset()
    assert toolchains.view(config.settings()) is None
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", str(tmp_path / "empty"))      # no `current` yet
    config.reset()
    assert toolchains.view(config.settings()) is None
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", "relative/dir")
    config.reset()
    assert config.settings().toolchains_dir == ""
    # the sandbox starts exactly as before: no toolchain mount, no ~/.cache bind
    argv = sandbox.engine_argv(config.settings(), _ws(env), "a" * 32, 1, f"{env['state']}/a", ["pi"])
    assert not any(toolchains.MOUNT in v or toolchains.CACHE in v for v in _pairs(argv, "-v"))


def test_view_scans_the_current_generation(tc):
    v = toolchains.view(config.settings())
    assert v.generation == "g1"
    assert v.jdks == (17, 21) and v.jdk_default == 21
    assert v.gradle == ("8.14.3", "9.8.2") and v.gradle_default == "9.8.2" and v.gradle_ro_cache
    assert v.android and v.node == (22,) and v.node_default == 22
    assert v.npm_seed and v.npm_seed_bytes == 1234
    assert v.pythons == ("3.12",) and v.wheels and v.go and v.go_proxy and v.rust and v.bin


def test_runner_dir_can_differ_from_the_host_path(env, tmp_path, monkeypatch):
    root = make_tree(tmp_path / "seen-by-runner")
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", "/srv/eri-toolchains")
    monkeypatch.setenv("CODE_TOOLCHAINS_RUNNER_DIR", str(root))
    config.reset()
    s = config.settings()
    v = toolchains.view(s)
    assert v is not None
    vols = _pairs(toolchains.docker_args(s, v, "/host/state/sessions/x/cache"), "-v")
    assert vols[0] == f"/srv/eri-toolchains:{toolchains.MOUNT}:ro"


def test_mount_is_read_only_and_cache_writable(tc, env):
    s = config.settings()
    v = toolchains.view(s)
    args = toolchains.docker_args(s, v, "/host/state/sessions/x/cache")
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/sessions/x/agent",
                               PiEngine.command("eri-nothink", "a" * 32), toolchains=args)
    vols = _pairs(argv, "-v")
    assert f"{tc}:/opt/eri-toolchains:ro" in vols
    assert "/host/state/sessions/x/cache:/home/agent/.cache:rw" in vols
    assert toolchains.CACHE == f"{sandbox.HOME}/.cache"
    # the hardening is untouched and every toolchain flag precedes the image
    assert "--read-only" in argv and _pairs(argv, "--cap-drop") == ["ALL"]
    assert argv.index(f"{tc}:/opt/eri-toolchains:ro") < argv.index("code-sandbox:test")
    check = sandbox.check_argv(s, _ws(env), "a" * 32, "./gradlew test", toolchains=args)
    assert f"{tc}:/opt/eri-toolchains:ro" in _pairs(check, "-v")
    assert _pairs(check, "--network") == ["none"]


def test_env_points_at_the_cache(tc):
    s = config.settings()
    e = dict(x.split("=", 1) for x in toolchains.env(s, toolchains.view(s)))
    c = "/opt/eri-toolchains/current"
    assert e["JAVA_HOME"] == f"{c}/jdk/default"
    assert e["ERI_JDK_17"] == f"{c}/jdk/17" and e["JAVA_HOME_21_X64"] == f"{c}/jdk/21"
    assert e["ANDROID_HOME"] == e["ANDROID_SDK_ROOT"] == f"{c}/android-sdk"
    assert e["GRADLE_RO_DEP_CACHE"] == f"{c}/gradle/ro-cache"
    assert e["GRADLE_USER_HOME"] == "/home/agent/.cache/gradle"           # writable, per session
    assert e["npm_config_cache"] == "/home/agent/.cache/npm" and e["npm_config_prefer_offline"] == "true"
    assert e["UV_CACHE_DIR"].startswith("/home/agent/.cache/")
    assert e["UV_FIND_LINKS"] == e["PIP_FIND_LINKS"] == f"{c}/python/wheels"
    assert e["GOPROXY"].startswith(f"file://{c}/go/proxy,")
    assert e["CARGO_HOME"] == "/home/agent/.cache/cargo"
    path = e["PATH"].split(":")
    # the image's own dirs first (Pi runs on the image's node), toolchains after
    assert path.index("/usr/local/bin") < path.index(f"{c}/node/default/bin")
    for p in (f"{c}/jdk/default/bin", f"{c}/gradle/default/bin", f"{c}/android-sdk/platform-tools",
              f"{c}/go/root/bin", f"{c}/rust/toolchain/bin", f"{c}/bin"):
        assert p in path
    assert not any("TOKEN" in k or "KEY" in k for k in e)


def test_only_what_exists_is_wired(env, tmp_path, monkeypatch):
    root = tmp_path / "tc"
    (root / "gens" / "g" / "node" / "22" / "bin").mkdir(parents=True)
    _touch(str(root / "gens" / "g" / "node" / "22" / "bin" / "node"))
    os.symlink("gens/g", root / "current")
    monkeypatch.setenv("CODE_TOOLCHAINS_DIR", str(root))
    config.reset()
    s = config.settings()
    v = toolchains.view(s)
    e = dict(x.split("=", 1) for x in toolchains.env(s, v))
    assert "JAVA_HOME" not in e and "ANDROID_HOME" not in e and "GRADLE_RO_DEP_CACHE" not in e
    assert "GOPROXY" not in e and v.node_default == 22
    assert "ERI_JDK" not in toolchains.note(v) and "Node 22" in toolchains.note(v)


def test_prepare_cache_seeds_gradle_wrapper_and_npm(tc, env):
    s = config.settings()
    v = toolchains.view(s)
    cache = os.path.join(str(env["state"]), "sessions", "x", "cache")
    toolchains.prepare_cache(s, v, cache)
    props = open(os.path.join(cache, "gradle", "gradle.properties")).read()
    assert "org.gradle.java.installations.paths=/opt/eri-toolchains/current/jdk/17," \
           "/opt/eri-toolchains/current/jdk/21" in props
    d = os.path.join(cache, "gradle", "wrapper", "dists", "gradle-9.8.2-bin", "8wepis63pzuhrlfaiy04bagwu")
    assert os.readlink(os.path.join(d, "gradle-9.8.2")) == "/opt/eri-toolchains/current/gradle/dists/9.8.2"
    assert os.path.isfile(os.path.join(d, "gradle-9.8.2-bin.zip.ok"))
    assert os.path.isdir(os.path.join(cache, "gradle", "wrapper", "dists", "gradle-8.14.3-all"))
    assert open(os.path.join(cache, "npm", "_cacache", "index")).read() == "x"
    # idempotent; the npm seed is copied once (the session's own writes survive)
    with open(os.path.join(cache, "npm", "mine"), "w") as f:
        f.write("1")
    with open(os.path.join(cache, "gradle", "gradle.properties"), "a") as f:
        f.write("org.gradle.jvmargs=-Xmx2g\n")
    toolchains.prepare_cache(s, v, cache)
    assert os.path.exists(os.path.join(cache, "npm", "mine"))
    props = open(os.path.join(cache, "gradle", "gradle.properties")).read()
    assert props.count("org.gradle.java.installations.paths=") == 1 and "Xmx2g" in props


def test_npm_seed_over_the_cap_is_skipped(tc, env, monkeypatch):
    monkeypatch.setenv("CODE_TOOLCHAINS_NPM_SEED_MB", "0")
    config.reset()
    s = config.settings()
    cache = os.path.join(str(env["state"]), "sessions", "y", "cache")
    toolchains.prepare_cache(s, toolchains.view(s), cache)
    assert os.listdir(os.path.join(cache, "npm")) == []


def test_wrapper_hash_matches_gradle():
    # the directory names Gradle's own wrapper creates for these URLs
    assert toolchains.wrapper_hash("https://services.gradle.org/distributions/gradle-9.8.2-bin.zip") \
        == "8wepis63pzuhrlfaiy04bagwu"
    assert toolchains.wrapper_hash("https://services.gradle.org/distributions/gradle-8.14.3-bin.zip") \
        == "cv11ve7ro1n3o1j4so8xd9n66"


def test_note_guides_the_agent(tc):
    n = toolchains.note(toolchains.view(config.settings()))
    assert "/opt/eri-toolchains/current" in n and "read-only" in n
    assert "JAVA_HOME=$ERI_JDK_17" in n and "~/.cache" in n
    argv = PiEngine.command("eri-nothink", "a" * 32, toolchains_note=n)
    assert n in argv
    assert not any("eri-toolchains" in a for a in PiEngine.command("eri-nothink", "a" * 32))


def test_misses_spot_downloads_and_unresolved():
    out = ("Downloading https://services.gradle.org/distributions/gradle-8.9-bin.zip\n"
           "> Could not resolve com.example:lib:1.2.3.\n"
           "go: downloading github.com/google/uuid v1.6.0\n"
           "Downloading cpython-3.10.15-linux-x86_64-gnu (21.0MiB)\n"
           "ERROR: No matching distribution found for torch==2.9\n"
           "  Downloaded serde v1.0.210\n"
           "Failed to find Build Tools revision 34.0.0\n")
    found = toolchains.misses("sdkmanager \"platforms;android-33\" && curl -LO "
                              "https://api.adoptium.net/v3/binary/latest/11/ga/linux/x64/jdk", out)
    assert ("gradle-dist", "gradle-8.9-bin") in found
    assert ("maven", "com.example:lib:1.2.3") in found
    assert ("go-module", "github.com/google/uuid v1.6.0") in found
    assert ("python", "cpython-3.10.15") in found
    assert ("pypi", "torch==2.9") in found
    assert ("crate", "serde v1.0.210") in found
    assert ("android-sdk", "platforms;android-33") in found
    assert ("android-sdk", "34.0.0") in found
    assert any(t == "jdk" for t, _ in found)
    assert toolchains.misses("ls -la", "total 0\n") == []
    assert len(toolchains.misses("", "\n".join(f"go: downloading m{i} v1" for i in range(200)))) \
        == toolchains.MAX_MISSES


def test_record_misses_appends_jsonl(env):
    s = config.settings()
    toolchains.record_misses(s, "b" * 32, [("maven", "a:b:1")])
    toolchains.record_misses(s, "b" * 32, [])
    lines = open(os.path.join(str(env["state"]), toolchains.MISSES_FILE)).read().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["item"] == "a:b:1"
