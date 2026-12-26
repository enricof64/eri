# SPDX-License-Identifier: MPL-2.0
"""SPEC §135: the operator's filler (scripts/toolchains_fill.py), offline parts:
manifest parsing, the immutable store, atomic generations, pruning, archives."""
import importlib.util
import io
import json
import os
import sys
import tarfile
import zipfile

import pytest
import yaml

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("toolchains_fill", os.path.join(HERE, "scripts", "toolchains_fill.py"))
tf = importlib.util.module_from_spec(_spec)
sys.modules["toolchains_fill"] = tf
_spec.loader.exec_module(tf)


def quiet(_msg):
    pass


def test_shipped_manifest_parses():
    m = tf.load_manifest(os.path.join(HERE, "toolchains", "toolchains.yaml"))
    assert 17 in m.jdk_versions and 21 in m.jdk_versions and m.jdk_default == 21
    assert any(p.startswith("platforms;android-3") for p in m.android_packages)
    assert "latest" in m.gradle_versions and m.gradle_default == "latest"
    assert "com.android.tools.build:gradle" in m.gradle_warm_jvm
    assert "org.opencv:opencv" in m.gradle_warm_android
    assert m.node_versions == [20, 22, 24] and m.node_default == 22 and "pnpm" in m.node_globals
    assert "3.12" in m.python_versions and m.uv == "latest"
    assert m.go_version == "latest" and m.rust_channel == "stable"
    assert "wasm32-unknown-unknown" in m.rust_targets
    assert m.cli["jq"]["url"].startswith("https://")


def _norm(n):
    return n.lower().replace("_", "-").replace(".", "-")


def test_shipped_python_wheels_are_unique_valid_and_cover_the_chat_python_tool():
    """SPEC §694: every wheel name is a plain PyPI name, none twice, and each package
    the `python` tool installs by default is in the cache (else it is silently skipped)."""
    import re
    from code_runner import config
    m = tf.load_manifest(os.path.join(HERE, "toolchains", "toolchains.yaml"))
    names = [_norm(w) for w in m.python_wheels]
    assert len(names) == len(set(names)), "duplicate wheel"
    assert all(re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", n) for n in names)
    assert m.python_versions == ["3.11", "3.12", "3.13", "3.14"]
    defaults = [_norm(p) for p in config.Settings().py_packages]
    assert set(defaults) <= set(names), set(defaults) - set(names)
    for p in ("scipy", "sympy", "pypdf", "reportlab", "python-docx", "python-pptx", "xlsxwriter", "pint"):
        assert p in names


@pytest.mark.parametrize("doc, err", [
    ({"schema": 2}, "schema"),
    ({"schema": 1, "jdk": {"versions": [17], "default": 21}}, "jdk.default"),
    ({"schema": 1, "jdk": {"versions": ["seventeen"]}}, "major"),
    ({"schema": 1, "jdk": {"vendor": "oracle", "versions": [21]}}, "temurin"),
    ({"schema": 1, "gradle": {"versions": ["8.14"], "default": "9.0"}}, "gradle.default"),
    ({"schema": 1, "gradle": {"warm": {"jvm": ["not a coordinate"]}}}, "coordinate"),
    ({"schema": 1, "android": {"packages": ["platforms;android-35 && rm -rf /"]}}, "package"),
    ({"schema": 1, "python": {"versions": ["2.7"]}}, "3.X"),
    ({"schema": 1, "cli": {"jq": {"url": "http://x/jq", "sha256": "a" * 64}}}, "https"),
    ({"schema": 1, "cli": {"jq": {"url": "https://x/jq"}}}, "sha256"),
    ([1, 2], "mapping"),
])
def test_manifest_errors(doc, err):
    with pytest.raises(tf.FillError, match=err):
        tf.parse_manifest(doc)


def test_minimal_manifest_defaults():
    m = tf.parse_manifest(yaml.safe_load("schema: 1\njdk: {versions: [17, 21]}\nnode: {versions: [22]}\n"))
    assert m.jdk_default == 21 and m.node_default == 22
    assert m.gradle_versions == [] and m.uv == "" and m.cli == {}


def test_store_build_is_idempotent_and_atomic(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    calls = []

    def fill(tmp):
        calls.append(tmp)
        with open(os.path.join(tmp, "f"), "w") as f:
            f.write("data")
        return {"version": "1.0"}
    p, meta = st.build("tool", "k1", fill)
    assert os.path.basename(p) == "tool-k1" and meta["version"] == "1.0" and meta["size_bytes"] > 0
    p2, _ = st.build("tool", "k1", fill)
    assert p2 == p and len(calls) == 1                    # cached: not rebuilt

    def boom(tmp):
        with open(os.path.join(tmp, "half"), "w") as f:
            f.write("x")
        raise tf.FillError("network down")
    with pytest.raises(tf.FillError):
        st.build("tool", "k2", boom)
    assert not os.path.exists(st.item_dir("tool", "k2"))
    assert not [n for n in os.listdir(st.store) if n.startswith(".tmp-")]


def test_store_build_seeds_from_previous(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    old, _ = st.build("cache", "a", lambda t: open(os.path.join(t, "old"), "w").close())

    def top_up(tmp):
        assert os.path.exists(os.path.join(tmp, "old"))
        assert not os.path.exists(os.path.join(tmp, ".eri-item.json"))
        open(os.path.join(tmp, "new"), "w").close()
    new, _ = st.build("cache", "b", top_up, seed=old)
    assert sorted(os.listdir(new)) == [".eri-item.json", "new", "old"]
    assert sorted(os.listdir(old)) == [".eri-item.json", "old"]        # the seed is untouched


def _gen(st, version, gen_id):
    p, meta = st.build("jdk-21", version, lambda t: os.makedirs(os.path.join(t, "bin")))
    open(os.path.join(p, "bin", "java"), "w").close()
    cli, cmeta = st.build("cli-jq", "j", lambda t: os.makedirs(os.path.join(t, "bin")))
    open(os.path.join(cli, "bin", "jq"), "w").close()
    return st.publish({"jdk/21": p, "jdk/default": "@21"}, {"jq": os.path.join(cli, "bin", "jq")},
                      {"items": {"jdk-21": {"key": version, "size_bytes": 1},
                                 "cli-jq": {"key": "j", "size_bytes": 1}}}, gen_id=gen_id)


def test_publish_swaps_current_atomically_with_relative_links(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    g1 = _gen(st, "v1", "g1")
    assert os.readlink(st.current) == "gens/g1"
    cur = os.path.join(st.root, "current")
    assert os.path.isfile(os.path.join(cur, "jdk", "default", "bin", "java"))
    assert os.path.isfile(os.path.join(cur, "bin", "jq"))
    for rel in ("jdk/21", "bin/jq"):
        assert not os.readlink(os.path.join(cur, rel)).startswith("/")    # relocatable view
    lock = json.load(open(os.path.join(cur, "eri-toolchains.json")))
    assert lock["generation"] == g1 and lock["schema"] == 1
    # the whole tree moves (another mount point) and still resolves
    moved = tmp_path / "elsewhere"
    os.rename(st.root, moved)
    assert os.path.isfile(moved / "current" / "jdk" / "default" / "bin" / "java")
    os.rename(moved, st.root)
    g2 = _gen(st, "v2", "g2")
    assert os.readlink(st.current) == "gens/g2" and g2 == "g2"
    assert os.path.isdir(os.path.join(st.gens, "g1"))                   # running sandboxes keep g1
    assert not [n for n in os.listdir(st.root) if n.startswith("current.tmp")]
    assert _gen(st, "v2", "g2") == "g2-2"                               # same id: a new name


def test_publish_refuses_targets_outside_the_root(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    with pytest.raises(tf.FillError):
        st.publish({"jdk/21": "/usr/lib/jvm"}, {}, {"items": {}}, gen_id="g")
    with pytest.raises(tf.FillError):
        st.publish({"../x": st.store}, {}, {"items": {}}, gen_id="h")


def test_prune_keeps_recent_generations_and_their_items(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    for i in range(4):
        _gen(st, f"v{i}", f"g{i}")
    removed = st.prune(keep=2)
    assert st.generations() == ["g2", "g3"]
    assert "store/jdk-21-v0" in removed and "store/jdk-21-v1" in removed
    assert os.path.isdir(st.item_dir("jdk-21", "v2")) and os.path.isdir(st.item_dir("cli-jq", "j"))
    assert os.readlink(st.current) == "gens/g3"


def test_carry_over_keeps_the_sections_not_rebuilt(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    p, _ = st.build("node-22", "n", lambda t: os.makedirs(os.path.join(t, "bin")))
    j, _ = st.build("jdk-21", "j", lambda t: None)
    f = tf.Filler(st, str(tmp_path / "w"), log=quiet)
    f.links = {"node/22": p, "node/default": "@22", "jdk/21": j}
    f.items = {"node-22": {"key": "n"}, "jdk-21": {"key": "j"}}
    st.publish(f.links, f.bin, {"items": f.items, "links": tf.lock_links(st, f)}, gen_id="g1")
    j2, _ = st.build("jdk-21", "j2", lambda t: None)
    f2 = tf.Filler(st, str(tmp_path / "w"), log=quiet)
    f2.links = {"jdk/21": j2}
    f2.items = {"jdk-21": {"key": "j2"}}
    tf.carry_over(st, f2, ["jdk"], warm=True)
    assert f2.links["jdk/21"] == j2                       # rebuilt section wins
    assert f2.links["node/22"] == p and f2.links["node/default"] == "@22"
    assert f2.items["node-22"] == {"key": "n"}


def _tar(path, members):
    with tarfile.open(path, "w:gz") as t:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = data
                t.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o755
                t.addfile(info, io.BytesIO(data))


def test_extract_strips_and_refuses_escapes(tmp_path):
    a = str(tmp_path / "ok.tar.gz")
    _tar(a, [("jdk-21/bin/java", b"x", "file"), ("jdk-21/legal/x", "../bin/java", "sym")])
    tf.extract(a, str(tmp_path / "out"), strip=1)
    assert os.access(tmp_path / "out" / "bin" / "java", os.X_OK)
    assert os.path.islink(tmp_path / "out" / "legal" / "x")
    for bad in ([("../evil", b"x", "file")], [("d/link", "/etc/passwd", "sym")],
                [("d/link", "../../../etc", "sym")]):
        b = str(tmp_path / "bad.tar.gz")
        _tar(b, bad)
        with pytest.raises(tf.FillError):
            tf.extract(b, str(tmp_path / "bad"), strip=0)


def test_extract_zip_keeps_exec_bits(tmp_path):
    z = str(tmp_path / "g.zip")
    with zipfile.ZipFile(z, "w") as w:
        info = zipfile.ZipInfo("gradle-9/bin/gradle")
        info.external_attr = (0o100755 << 16)
        w.writestr(info, "#!/bin/sh\n")
        w.writestr("gradle-9/lib/a.jar", "jar")
    tf.extract(z, str(tmp_path / "out"), strip=1)
    assert os.access(tmp_path / "out" / "bin" / "gradle", os.X_OK)
    assert not os.access(tmp_path / "out" / "lib" / "a.jar", os.X_OK)


def test_android_packages_follow_the_sdkmanager_dialect():
    new = ("  build-tools/36.0.0   36.0.0   Android SDK Build-Tools 36\n"
           "  build-tools/36.1.0   36.1.0   Android SDK Build-Tools 36.1\n"
           "  build-tools/36.1.0-rc1   36.1.0-rc.1   rc\n"
           "  platforms/android-36   1   Android SDK Platform 36\n")
    assert tf.expand_android_package("build-tools;36", new) == ["build-tools/36.0.0", "build-tools/36.1.0"]
    assert tf.expand_android_package("platforms;android-36", new) == ["platforms/android-36"]
    old = "  build-tools;35.0.1 | 35.0.1 | Android SDK Build-Tools 35.0.1\n  platforms;android-35 | 2\n"
    assert tf.expand_android_package("build-tools;35", old) == ["build-tools;35.0.1"]
    assert tf.expand_android_package("platform-tools", old) == ["platform-tools"]
    with pytest.raises(tf.FillError):
        tf.expand_android_package("build-tools;99", new)


def test_checksum_files_and_downloads(tmp_path, monkeypatch):
    text = f"{'a' * 64}  jq-linux-amd64\n{'b' * 64}  jq-macos-arm64\n"
    assert tf.sha_from_text(text, "jq-linux-amd64") == "a" * 64
    assert tf.sha_from_text(f"{'c' * 64}\n") == "c" * 64
    with pytest.raises(tf.FillError):
        tf.sha_from_text(text, "missing")
    with pytest.raises(tf.FillError, match="no checksum"):
        tf.download("https://example.invalid/x", str(tmp_path / "x"))


def test_key_and_wrapper_version(tmp_path):
    assert tf.key_of("a", [1]) == tf.key_of("a", [1]) != tf.key_of("a", [2])
    w = tmp_path / "p" / "gradle" / "wrapper"
    w.mkdir(parents=True)
    (w / "gradle-wrapper.properties").write_text(
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-9.8.2-bin.zip\n")
    assert tf.wrapper_version(str(tmp_path / "p")) == "9.8.2"
    assert tf.wrapper_version(str(tmp_path / "none")) == ""


def test_clean_ro_cache_drops_locks(tmp_path):
    (tmp_path / "modules-2" / "files-2.1").mkdir(parents=True)
    for n in ("modules-2/modules-2.lock", "modules-2/gc.properties", "modules-2/files-2.1/a.jar"):
        (tmp_path / n).write_text("x")
    tf.clean_ro_cache(str(tmp_path))
    assert sorted(os.listdir(tmp_path / "modules-2")) == ["files-2.1"]


def test_synthetic_project_lists_the_warm_coordinates(tmp_path):
    tf.write_synthetic_project(str(tmp_path / "p"), ["a.b:c"], ["x.y:z:1.0", "androidx.compose:compose-bom"])
    kts = (tmp_path / "p" / "build.gradle.kts").read_text()
    assert '"a.b:c"' in kts and '"x.y:z:1.0"' in kts and "latest.release" in kts
    assert 'status = "integration"' in kts and "lenient(true)" in kts


def test_dry_run_writes_nothing_but_the_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(tf, "resolve_jdk", lambda major: {"version": f"{major}.0.1", "url": "https://x/j.tgz",
                                                           "sha256": "a" * 64, "file": "j.tgz"})
    monkeypatch.setattr(tf, "resolve_node", lambda major: {"version": f"{major}.1.0", "url": "https://x/n",
                                                            "sha256": "b" * 64})
    man = tmp_path / "m.yaml"
    man.write_text("schema: 1\njdk: {versions: [21]}\nnode: {versions: [22]}\n")
    root = tmp_path / "tc"
    assert tf.main(["--root", str(root), "--manifest", str(man), "--dry-run"]) == 0
    assert not os.path.exists(root / "current") and os.listdir(root / "store") == []


# ── Swift / xtool / iOS SDK / smoke test / catalog (SPEC §135) ──────────────

SWIFT_DOC = {"schema": 1, "swift": {"version": "6.3.3", "sha256": "a" * 64}, "xtool": {"version": "latest"}}


def test_swift_and_xtool_manifest():
    m = tf.parse_manifest(SWIFT_DOC)
    assert (m.swift_version, m.swift_platform, m.xtool_version) == ("6.3.3", "debian12", "latest")
    shipped = tf.load_manifest(os.path.join(HERE, "toolchains", "toolchains.yaml"))
    assert shipped.swift_version == "6.3.3" and len(shipped.swift_sha256) == 64 and shipped.xtool_version


@pytest.mark.parametrize("swift, err", [
    ({"version": "6.3.3"}, "swift.sha256"),                               # no pinned hash: refuse
    ({"version": "latest", "sha256": "a" * 64}, "swift.version"),         # must match the Xcode
    ({"version": "6.3.3", "sha256": "a" * 64, "platform": "x/y"}, "swift.platform"),
])
def test_swift_manifest_errors(swift, err):
    with pytest.raises(tf.FillError, match=err):
        tf.parse_manifest({"schema": 1, "swift": swift})


def test_resolve_swift_url_and_xtool_digest(monkeypatch):
    info = tf.resolve_swift("6.3.3", "debian12", "b" * 64)
    assert info["url"] == ("https://download.swift.org/swift-6.3.3-release/debian12/"
                           "swift-6.3.3-RELEASE/swift-6.3.3-RELEASE-debian12.tar.gz")
    rel = {"tag_name": "1.26.0", "assets": [
        {"name": "xtool-x86_64.AppImage", "browser_download_url": "https://x/xtool", "digest": "sha256:" + "c" * 64}]}
    monkeypatch.setattr(tf, "http_json", lambda url: rel)
    assert tf.resolve_xtool("latest") == {"version": "1.26.0", "url": "https://x/xtool", "sha256": "c" * 64}
    rel["assets"][0]["digest"] = ""
    with pytest.raises(tf.FillError, match="SHA-256"):
        tf.resolve_xtool("latest")


def test_swift_item_is_checksummed_and_linked(tmp_path, monkeypatch):
    src = tmp_path / "swift.tar.gz"
    _tar(str(src), [("swift-6.3.3-RELEASE-debian12/usr/bin/swift", b"#!/bin/sh\n", "file")])
    seen = {}

    def fake_download(url, dest, sha256="", sha1=""):
        seen["sha256"] = sha256
        shutil_copy(str(src), dest)
        return dest
    monkeypatch.setattr(tf, "download", fake_download)
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    f = tf.Filler(st, str(tmp_path / "w"), log=quiet)
    f.swift("6.3.3", "debian12", "d" * 64)
    assert seen["sha256"] == "d" * 64                                    # the PINNED hash is what is checked
    assert os.path.isfile(os.path.join(f.links["swift/root"], "usr", "bin", "swift"))
    assert f.items["swift"]["version"] == "swift-6.3.3"


def shutil_copy(a, b):
    import shutil
    shutil.copy(a, b)


def test_xtool_view_link_is_relative_to_bin(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    def fill(t):
        os.makedirs(os.path.join(t, "usr", "bin"))
        open(os.path.join(t, "usr", "bin", "xtool"), "w").close()
    p, _ = st.build("xtool", "x", fill)
    st.publish({"xtool": p}, {"xtool": "@../xtool/usr/bin/xtool"}, {"items": {"xtool": {"key": "x"}}}, gen_id="g1")
    assert os.path.isfile(os.path.join(st.root, "current", "bin", "xtool"))      # resolves through the view


def test_publish_writes_extras_and_a_failed_smoke_keeps_current(tmp_path):
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    _gen(st, "v1", "g1")
    p, _ = st.build("jdk-21", "bad", lambda t: os.makedirs(os.path.join(t, "bin")))
    seen = {}

    def smoke(gen):
        seen["gen"] = gen
        assert os.path.isfile(os.path.join(gen, "NOTE.md"))           # inspected BEFORE the switch
        assert os.readlink(st.current) == "gens/g1"
        raise tf.FillError("boom")
    with pytest.raises(tf.FillError, match="boom"):
        st.publish({"jdk/21": p}, {}, {"items": {}}, gen_id="g2", extras={"NOTE.md": "x"}, smoke=smoke)
    assert os.readlink(st.current) == "gens/g1" and not os.path.exists(seen["gen"])
    st.publish({"jdk/21": p}, {}, {"items": {}}, gen_id="g3", extras=lambda gid: {"NOTE.md": gid}, smoke=lambda g: None)
    assert open(os.path.join(st.current, "NOTE.md")).read() == "g3"
    with pytest.raises(tf.FillError):
        st.publish({"jdk/21": p}, {}, {"items": {}}, gen_id="g4", extras={"../evil": "x"})


def _fake_tool(path, rc=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(f"#!/bin/sh\necho 'fake 1.0'\nexit {rc}\n")
    os.chmod(path, 0o755)


def test_smoke_test_fails_on_a_broken_tool_but_not_on_swift(tmp_path):
    gen = tmp_path / "gen"
    _fake_tool(str(gen / "jdk" / "default" / "bin" / "java"))
    _fake_tool(str(gen / "node" / "default" / "bin" / "node"))
    _fake_tool(str(gen / "bin" / "python3.13"))
    _fake_tool(str(gen / "swift" / "root" / "usr" / "bin" / "swift"), rc=127)   # libraries missing: warn only
    logs = []
    tf.smoke_test(str(gen), str(tmp_path / "w"), logs.append)
    assert any("smoke ok  java" in x for x in logs) and any("WARN swift" in x for x in logs)
    _fake_tool(str(gen / "node" / "default" / "bin" / "node"), rc=1)
    with pytest.raises(tf.FillError, match="node"):
        tf.smoke_test(str(gen), str(tmp_path / "w"), logs.append)


def test_ios_sdk_survives_every_later_fill_and_prune(tmp_path):
    """The SDK is installed by a separate script and is in no manifest: without the
    carry-over, prune() would delete it with the generation that held it."""
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    sdk = tmp_path / "sdk" / "darwin.xtoolsdk"
    os.makedirs(sdk)
    (sdk / "marker").write_text("x")
    f = tf.Filler(st, str(tmp_path / "w"), log=quiet)
    f.adopt_ios_sdk(str(sdk.parent), "Xcode 26.6")
    sdk_dir = f.links["ios-sdk"]
    assert os.path.isfile(os.path.join(sdk_dir, "darwin.xtoolsdk", "marker"))
    st.publish(f.links, f.bin, {"items": f.items, "links": tf.lock_links(st, f)}, gen_id="g0")
    for i in range(1, 5):                      # ordinary fills that know nothing of the SDK
        p, _ = st.build("jdk-21", f"k{i}", lambda t: os.makedirs(os.path.join(t, "bin")))
        g = tf.Filler(st, str(tmp_path / "w"), log=quiet)
        g.links = {"jdk/21": p}
        g.items = {"jdk-21": {"key": f"k{i}", "size_bytes": 1}}
        tf.carry_ios_sdk(st, g)
        st.publish(g.links, g.bin, {"items": g.items, "links": tf.lock_links(st, g)}, gen_id=f"g{i}")
        st.prune(keep=2)
    assert st.generations() == ["g3", "g4"]
    assert os.path.isfile(os.path.join(sdk_dir, "darwin.xtoolsdk", "marker"))          # still in the store
    assert os.path.isfile(os.path.join(st.current, "ios-sdk", "darwin.xtoolsdk", "marker"))
    assert tf.section_of("ios-sdk") == "ios-sdk" and tf.section_of("bin/xtool") == "xtool"
    assert tf.section_of("swift/root") == "swift"


def test_adopt_ios_sdk_keeps_everything_else(tmp_path, monkeypatch):
    man = tmp_path / "m.yaml"
    man.write_text("schema: 1\n")
    st = tf.Store(str(tmp_path / "tc"), log=quiet)
    p, _ = st.build("node-22", "n", lambda t: os.makedirs(os.path.join(t, "bin")))
    open(os.path.join(p, "bin", "node"), "w").close()
    f = tf.Filler(st, str(tmp_path / "w"), log=quiet)
    f.links = {"node/22": p, "node/default": "@22"}
    f.items = {"node-22": {"key": "n", "size_bytes": 1}}
    st.publish(f.links, f.bin, {"items": f.items, "links": tf.lock_links(st, f)}, gen_id="g1")
    sdk = tmp_path / "out" / "darwin.xtoolsdk"
    os.makedirs(sdk)
    (sdk / "m").write_text("1")
    assert tf.main(["--root", str(tmp_path / "tc"), "--manifest", str(man), "--no-smoke",
                    "--adopt-ios-sdk", str(sdk.parent), "--ios-sdk-label", "Xcode 26.6"]) == 0
    cur = os.path.join(st.root, "current")
    assert os.path.isfile(os.path.join(cur, "node", "22", "bin", "node"))              # carried over
    assert os.path.isfile(os.path.join(cur, "ios-sdk", "darwin.xtoolsdk", "m"))
    assert "ios-sdk" in json.load(open(os.path.join(cur, "eri-toolchains.json")))["items"]
    assert os.path.isfile(os.path.join(cur, "TOOLCHAINS.md")) and os.path.isfile(os.path.join(cur, "env.sh"))
