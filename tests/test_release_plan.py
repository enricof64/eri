# SPDX-License-Identifier: MPL-2.0
"""Fixture git repositories for .github/scripts/release-plan.py (per-app, affected-only releases)."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_plan", REPO / ".github/scripts/release-plan.py")
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)

A = "apps/brain-android"
CATALOG = [
    {"app": "second-brain", "name": "ERI Brain", "module": "androidApp"},
    {"app": "eri-chat", "name": "ERI Chat", "module": "app-chat"},
    {"app": "eri-phone", "name": "ERI Phone", "module": "app-phone"},
    {"app": "eri-auto", "name": "ERI Auto", "module": "app-auto", "github_release": False},
]
BUILDS = {
    "core/model": "",
    "core/chatui": 'dependencies { api(project(":core:model")) }',
    "androidApp": 'dependencies { implementation(project(":core:model")) }',
    "app-chat": 'dependencies { implementation(project(":core:chatui")) }',
    "app-phone": 'dependencies { implementation(project(":core:model")) }',
    "app-auto": "",
}


def sh(root, *a):
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@x", "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(root)})


def write(root, path, text="x"):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def commit(root, msg="c"):
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", msg, "--no-gpg-sign")


@pytest.fixture
def repo(tmp_path):
    sh(tmp_path, "init", "-q", "-b", "main")
    mods = list(BUILDS)
    write(tmp_path, f"{A}/settings.gradle.kts", "".join(f'include(":{m.replace("/", ":")}")\n' for m in mods))
    for d, t in BUILDS.items():
        write(tmp_path, f"{A}/{d}/build.gradle.kts", t)
        write(tmp_path, f"{A}/{d}/src/Main.kt", "1")
    write(tmp_path, ".github/android-apps.json", json.dumps(CATALOG))
    write(tmp_path, "README.md")
    commit(tmp_path, "base")
    return tmp_path


def tag_all(root, version="1.1.23", prefixes=("brain", "chat", "phone")):
    for p in prefixes:
        sh(root, "tag", f"{p}-v{version}")


def run(root, apps="auto", **kw):
    return rp.plan("android", CATALOG, apps, root=root, **kw)


def released(p):
    return {a["prefix"]: a["version"] for a in p["release"]}


def test_only_docs_server_ci_other_changes_release_nothing(repo):
    tag_all(repo)
    write(repo, "docs/x.md", "d")
    write(repo, "brain-assist/server.py", "s")
    write(repo, ".github/workflows/android-release.yml", "w")
    write(repo, "recipes/a.yml", "r")
    write(repo, f"{A}/app-chat/README.md", "m")
    commit(repo)
    p = run(repo)
    assert p["any"] is False and p["build"] == []
    assert all(a["changed_files"] == 5 and not a["affected"] for a in p["apps"])


def test_one_app_module_releases_only_that_app(repo):
    tag_all(repo)
    write(repo, f"{A}/app-chat/src/Main.kt", "2")
    commit(repo)
    p = run(repo)
    assert released(p) == {"chat": "1.1.24"}
    chat = next(a for a in p["apps"] if a["prefix"] == "chat")
    assert "app-chat/src/Main.kt" in chat["reason"] and chat["tag"] == "chat-v1.1.24"
    assert [c["public"] for c in p["carry"]] == ["eri-brain", "eri-phone"]


def test_shared_core_releases_all_dependents(repo):
    tag_all(repo)
    write(repo, f"{A}/core/chatui/src/Main.kt", "2")  # only chat depends on chatui
    commit(repo)
    assert released(run(repo)) == {"chat": "1.1.24"}
    write(repo, f"{A}/core/model/src/Main.kt", "2")  # everyone depends on model
    commit(repo)
    p = run(repo)
    assert released(p) == {"brain": "1.1.24", "chat": "1.1.24", "phone": "1.1.24"}
    assert "core:model" in next(a for a in p["apps"] if a["prefix"] == "phone")["reason"]


def test_global_input_or_unknown_file_builds_all(repo):
    tag_all(repo)
    write(repo, f"{A}/gradle.properties", "a=b")
    commit(repo)
    assert set(released(run(repo))) == {"brain", "chat", "phone"}


def test_base_is_each_apps_own_tag_commit(repo):
    tag_all(repo)
    write(repo, f"{A}/app-phone/src/Main.kt", "2")
    commit(repo)
    sh(repo, "tag", "phone-v1.1.24")  # phone released after its change
    write(repo, "docs/y.md")
    commit(repo)
    p = run(repo)
    assert p["any"] is False
    write(repo, f"{A}/app-phone/src/Main.kt", "3")
    commit(repo)
    assert released(run(repo)) == {"phone": "1.1.25"}


def test_same_commit_as_tag_is_not_released(repo):
    tag_all(repo)
    p = run(repo)
    assert p["any"] is False and "already points" in p["apps"][0]["reason"]


def test_first_release_starts_from_highest_existing_version(repo):
    tag_all(repo, "1.1.23", ("brain", "chat"))  # phone has no tag
    p = run(repo)
    assert released(p) == {"phone": "1.1.23"}
    assert "first release" in p["apps"][2]["reason"]


def test_first_release_without_any_tag_is_1_0_0(repo):
    assert released(run(repo)) == {"brain": "1.0.0", "chat": "1.0.0", "phone": "1.0.0"}


def test_highest_version_wins_and_bump_rules(repo):
    for t in ("chat-v1.1.9", "chat-v1.1.10", "chat-v1.2.0", "brain-v2.0.3", "phone-v1.0.0"):
        sh(repo, "tag", t)
    write(repo, f"{A}/core/model/src/Main.kt", "2")
    commit(repo)
    assert released(run(repo)) == {"brain": "2.0.4", "chat": "1.2.1", "phone": "1.0.1"}
    assert released(run(repo, bump_how="minor")) == {"brain": "2.1.0", "chat": "1.3.0", "phone": "1.1.0"}
    assert released(run(repo, bump_how="major")) == {"brain": "3.0.0", "chat": "2.0.0", "phone": "2.0.0"}
    with pytest.raises(rp.PlanError):
        run(repo, bump_how="huge")


def test_all_and_explicit_list_ignore_detection(repo):
    tag_all(repo)
    write(repo, "docs/x.md")
    commit(repo)
    p = run(repo, "all")
    assert set(released(p)) == {"brain", "chat", "phone"} and "requested" in p["release"][0]["reason"]
    p = run(repo, "Chat, eri-phone")
    assert released(p) == {"chat": "1.1.24", "phone": "1.1.24"}
    with pytest.raises(rp.PlanError):
        run(repo, "auto2")


def test_tag_override_must_be_higher(repo):
    tag_all(repo)
    p = run(repo, "chat", tag_override="v1.3.0")
    assert released(p) == {"chat": "1.3.0"} and p["release"][0]["tag"] == "chat-v1.3.0"
    with pytest.raises(rp.PlanError):
        run(repo, "chat", tag_override="v1.1.23")


def test_ios_scheme_and_paths(repo):
    cat = [{"app": "eri-chat", "name": "Chat", "paths": ["apps/brain-ios/Chat"]},
           {"app": "eri-note", "name": "Note", "paths": ["apps/brain-ios/Note"]}]
    for t in ("ios-chat-v0.4.0", "ios-note-v0.4.0", "chat-v9.9.9"):  # the android-style tag must not count
        sh(repo, "tag", t)
    write(repo, "apps/brain-ios/Chat/a.swift")
    write(repo, "docs/z.md")
    commit(repo)
    p = rp.plan("ios", cat, "auto", root=repo, scheme="ios-{prefix}-v{version}")
    assert released(p) == {"chat": "0.4.1"} and p["release"][0]["tag"] == "ios-chat-v0.4.1"
    write(repo, "apps/brain-ios/Shared/s.swift")
    commit(repo)
    p = rp.plan("ios", cat, "auto", root=repo, scheme="ios-{prefix}-v{version}", global_paths=["apps/brain-ios/Shared"])
    assert released(p) == {"chat": "0.4.1", "note": "0.4.1"}


def test_current_catalog_has_ten_apps_and_no_auto():
    cat = json.loads((REPO / ".github/android-apps.json").read_text())
    names = [e["prefix"] for e in rp.entries_for("android", cat)]
    assert names == ["brain", "chat", "note", "task", "phone", "messaggi", "files", "finance", "mail", "archive"]


def test_archive_first_release_with_forced_version(repo):
    cat = json.loads((REPO / ".github/android-apps.json").read_text())
    p = rp.plan("android", cat, "archive", root=repo, tag_override="v0.1.0")
    assert [(b["public"], b["module"], b["title"], b["tag"]) for b in p["build"]] == [
        ("eri-archive", "app-archive", "ERI Archive", "archive-v0.1.0")]


def test_finance_and_mail_first_release_with_forced_version(repo):
    cat = json.loads((REPO / ".github/android-apps.json").read_text())
    p = rp.plan("android", cat, "finance,mail", root=repo, tag_override="v0.1.0")
    assert [(b["public"], b["module"], b["title"], b["tag"]) for b in p["build"]] == [
        ("eri-finance", "app-finance", "ERI Finance", "finance-v0.1.0"),
        ("eri-mail", "app-mail", "ERI Mail", "mail-v0.1.0")]


def test_cli_prints_json_and_summary(repo, tmp_path_factory, capsys):
    tag_all(repo)
    f = tmp_path_factory.mktemp("o")
    cat = repo / ".github/android-apps.json"
    assert rp.main(["--platform", "android", "--apps-json", str(cat), "--root", str(repo), "--summary", str(f / "s.md")]) == 0
    assert json.loads(capsys.readouterr().out)["any"] is False
    assert "Nothing to release" in (f / "s.md").read_text()
    assert rp.main(["--platform", "android", "--apps-json", str(cat), "--root", str(repo), "--apps", "zzz"]) == 1


def test_channel_does_not_change_the_version_scheme(repo):
    """A dev (pre-release) and a stable release are both just a git tag `<app>-vX.Y.Z`: the plan
    reads tags only, so versions keep rising across channels (the same call serves both)."""
    sh(repo, "tag", "chat-v1.1.24")  # imagine it was published as a dev pre-release
    sh(repo, "tag", "brain-v1.1.25")  # and this one as stable
    write(repo, f"{A}/core/model/src/Main.kt", "3")
    commit(repo)
    assert released(run(repo)) == {"brain": "1.1.26", "chat": "1.1.25", "phone": "1.1.25"}
