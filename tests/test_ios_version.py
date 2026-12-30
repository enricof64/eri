# SPDX-License-Identifier: MPL-2.0
"""One iOS version source (apps/brain-ios/VERSION) and the release selection (.github/scripts/ios-release-select.py)."""
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github/scripts" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


chk = load("ios_version_check", "ios-version-check.py")
sel_mod = load("ios_release_select", "ios-release-select.py")


def test_version_file_and_committed_project_agree():
    assert chk.problems() == []
    v = (ROOT / "apps/brain-ios/VERSION").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", v) and v != "0.1.0"


def test_generator_and_script_use_the_version_file():
    assert "0.1.0" not in (ROOT / "apps/brain-ios/generate-xcodeproj.rb").read_text()
    t = (ROOT / "apps/brain-ios/scripts/testflight.sh").read_text()
    assert "$IOS/VERSION" in t and "MARKETING_VERSION=$VERSION" in t


def test_disagreement_is_detected_and_set_fixes_it(tmp_path, monkeypatch):
    pbx = tmp_path / "project.pbxproj"
    pbx.write_text((ROOT / "apps/brain-ios/ERIChat.xcodeproj/project.pbxproj").read_text())
    ver = tmp_path / "VERSION"
    ver.write_text("1.1.23\n")
    monkeypatch.setattr(chk, "PBXPROJ", pbx)
    monkeypatch.setattr(chk, "VERSION_FILE", ver)
    monkeypatch.setattr(chk, "ROOT", tmp_path.parent)  # only used for relative messages
    assert chk.problems() == []
    ver.write_text("1.1.24\n")
    assert any("1.1.23" in p for p in chk.problems())
    assert chk.main(["x", "--set", "1.1.24"]) == 0
    assert "MARKETING_VERSION = 1.1.24;" in pbx.read_text() and "1.1.23;" not in pbx.read_text()
    assert chk.main(["x", "--set", "1.2"]) == 2


ct = load("ios_catalog", "ios-catalog.py")
tr = load("ios_tag_releases", "ios-tag-releases.py")


def git(repo, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *a], cwd=repo, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """A tiny repo with the REAL planner, catalog and the real module layout (empty files), two commits apart from the first tags."""
    r = tmp_path / "r"
    (r / ".github/scripts").mkdir(parents=True)
    for f in ("release-plan.py", "android-affected.py", "ios-release-select.py"):
        (r / ".github/scripts" / f).write_text((ROOT / ".github/scripts" / f).read_text())
    (r / ".github/ios-apps.json").write_text((ROOT / ".github/ios-apps.json").read_text())
    for p in ("apps/brain-ios/ERIChat/a.swift", "apps/brain-ios/ERINote/a.swift", "apps/brain-ios/ERITask/a.swift", "apps/brain-ios/ERIBrain/a.swift",
              "apps/brain-ios/scripts/testflight.sh", "apps/brain-android/core/tasks/T.kt", "apps/brain-android/core/chatui/C.kt",
              "apps/brain-android/core/notes/N.kt", "apps/brain-android/core/finance/F.kt", "docs/a.txt", "server/s.py"):
        (r / p).parent.mkdir(parents=True, exist_ok=True)
        (r / p).write_text("x")
    git(r, "init", "-q", "-b", "main")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    for a in ct.APPS:
        git(r, "tag", f"ios-{a}-v1.1.20")
    return r


def commit(r, path):
    (r / path).write_text("changed")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", path)


def sel(r, apps="auto", version="", event="workflow_dispatch", ref=""):
    return sel_mod.select(r, event, ref, apps, version)[0]


def plan_of(r, **kw):
    return {c["app"]: c["version"] for c in sel(r, **kw)}


def test_docs_and_server_only_release_nothing(repo):
    commit(repo, "docs/a.txt")
    commit(repo, "server/s.py")
    assert sel(repo) == []


def test_only_the_apps_that_reach_a_change_are_released(repo):
    commit(repo, "apps/brain-android/core/tasks/T.kt")   # tasks: used by task, chat, brain (through today/...) but not note
    got = plan_of(repo)
    assert "task" in got and "note" not in got
    commit(repo, "apps/brain-ios/ERINote/a.swift")
    assert plan_of(repo)["note"] == "1.1.21"


def test_core_notes_reaches_note_only(repo):
    commit(repo, "apps/brain-android/core/notes/N.kt")
    assert set(plan_of(repo)) == {"note"}


def test_global_path_releases_every_app(repo):
    commit(repo, "apps/brain-ios/scripts/testflight.sh")
    assert set(plan_of(repo)) == set(ct.APPS)


def test_version_aligns_with_android_when_higher(repo):
    git(repo, "tag", "chat-v1.1.23")
    commit(repo, "apps/brain-ios/ERIChat/a.swift")
    assert plan_of(repo) == {"chat": "1.1.23"}                       # planner alone: 1.1.21
    git(repo, "tag", "chat-v1.1.10")
    assert plan_of(repo, version="1.2.0") == {"chat": "1.2.0"}      # an explicit version wins
    with pytest.raises(SystemExit):
        sel(repo, version="1.1.20")                                  # not higher than the last iOS tag: the planner refuses


def test_all_and_lists_override_auto(repo):
    assert set(plan_of(repo, apps="all")) == set(ct.APPS)
    assert set(plan_of(repo, apps="note,chat")) == {"note", "chat"}
    with pytest.raises(SystemExit):
        sel(repo, apps="chat,tsak")


def test_tag_builds_exactly_its_app_and_never_goes_down(repo):
    git(repo, "tag", "ios-note-v1.1.30")
    assert sel(repo, event="push", ref="ios-note-v1.1.30") == [{"app": "note", "version": "1.1.30", "reason": "tag"}]
    with pytest.raises(SystemExit):
        sel(repo, event="push", ref="ios-note-v1.1.25")
    for bad in ("chat-v1.1.23", "v1.1.23", "ios-phone-v1.0.0", "ios-chat-v1.1"):
        with pytest.raises(SystemExit):
            sel(repo, event="push", ref=bad)


def test_first_release_without_ios_tags_is_affected(tmp_path, repo):
    for a in ct.APPS:
        git(repo, "tag", "-d", f"ios-{a}-v1.1.20")
    assert set(plan_of(repo)) == set(ct.APPS)


def test_catalog_is_what_the_gradle_graph_says():
    assert ct.build() == json.loads((ROOT / ".github/ios-apps.json").read_text())
    assert ct.main(["x", "--check"]) == 0


def test_catalog_paths_exist_and_cover_each_frameworks_dependencies():
    for e in json.loads((ROOT / ".github/ios-apps.json").read_text()):
        for p in e["paths"]:
            assert (ROOT / p).exists(), f"{e['app']}: {p}"
        for m in ct.closure(ROOT, e["app"]):
            assert f"apps/brain-android/{m}" in e["paths"] or m.startswith(":")
    chat = {e["app"]: e["paths"] for e in json.loads((ROOT / ".github/ios-apps.json").read_text())}["chat"]
    assert "apps/brain-android/core/chatui" in chat and "apps/brain-android/core/notes" not in chat


def test_global_paths_match_the_catalog_generator():
    assert sel_mod.GLOBAL_PATHS == ct.GLOBAL


def test_only_uploaded_apps_get_a_tag():
    def job(app, concl, upload):
        return {"name": f"attempt1 ({app}) / ERI {app}", "conclusion": concl,
                "steps": [{"name": "Upload to TestFlight", "conclusion": upload}]}
    jobs = [job("chat", "success", "success"), job("note", "success", "skipped"), job("task", "failure", "failure"),
            job("brain", "cancelled", None)]
    assert tr.uploaded_apps(jobs) == ["chat"]


def test_files_and_finance_are_released_apps():
    assert {"files", "finance"} <= set(ct.APPS) and {"files", "finance"} <= set(sel_mod.APPS)
    assert all("github_release" not in e for e in json.loads((ROOT / ".github/ios-apps.json").read_text()))


def test_profile_targets_match_testflight_script_and_build_workflow():
    import re as _re
    sh = (ROOT / "apps/brain-ios/scripts/testflight.sh").read_text()
    wf = (ROOT / ".github/workflows/ios-testflight-build.yml").read_text()
    for app, targets in sel_mod.TARGETS.items():
        m = _re.search(rf'^\s*{app}\)\s.*?EXTRAS="([^"]*)"', sh, _re.M)
        assert m, app
        assert ["IOS"] + [x.upper() for x in m.group(1).split()] == targets, app
        for name in sel_mod.secret_names(app):
            assert f"{name}: ${{{{ secrets.{name} }}}}" in wf, name  # the build job passes every secret it may need
        assert app in wf


def test_files_and_finance_changes_build_only_their_app(repo):
    for p in ("apps/brain-ios/ERIFiles/a.swift", "apps/brain-android/core/filesui/F.kt", "apps/brain-android/core/financeui/F.kt"):
        (repo / p).parent.mkdir(parents=True, exist_ok=True)
        (repo / p).write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "files")
    for a in ct.APPS:
        git(repo, "tag", "-f", f"ios-{a}-v1.1.20")
    commit(repo, "apps/brain-android/core/filesui/F.kt")
    assert set(plan_of(repo)) == {"files"}
    commit(repo, "apps/brain-android/core/financeui/F.kt")
    assert set(plan_of(repo)) == {"files", "finance"}
    assert plan_of(repo, apps="finance") == {"finance": "1.1.21"}
    assert plan_of(repo, event="push", ref="ios-files-v1.2.0", apps="auto") == {"files": "1.2.0"}
