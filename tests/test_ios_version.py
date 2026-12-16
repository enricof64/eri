# SPDX-License-Identifier: MPL-2.0
"""One iOS version source (apps/brain-ios/VERSION) and the release selection (.github/scripts/ios-release-select.py)."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github/scripts" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


chk = load("ios_version_check", "ios-version-check.py")
sel = load("ios_release_select", "ios-release-select.py")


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


def plan_file(tmp_path, monkeypatch, apps):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"apps": apps}))
    monkeypatch.setenv("ERI_RELEASE_PLAN_JSON", str(f))


def test_tag_builds_exactly_its_app():
    m, _ = sel.select("push", "ios-note-v1.1.25", "", "", False)
    assert m == [{"app": "note", "version": "1.1.25", "reason": "tag"}]
    for bad in ("chat-v1.1.23", "v1.1.23", "ios-phone-v1.0.0", "ios-chat-v1.1"):
        with pytest.raises(SystemExit):
            sel.select("push", bad, "", "", False)


def test_auto_asks_the_planner_and_may_release_nothing(tmp_path, monkeypatch):
    plan_file(tmp_path, monkeypatch, [{"app": "task", "version": "1.1.24", "reason": "core/tasks changed"},
                                      {"app": "chat", "version": "1.1.24", "reason": "x"}])
    m, _ = sel.select("workflow_dispatch", "main", "auto", "", False)
    assert [(c["app"], c["version"]) for c in m] == [("chat", "1.1.24"), ("task", "1.1.24")]
    plan_file(tmp_path, monkeypatch, [])
    assert sel.select("workflow_dispatch", "main", "auto", "", False)[0] == []


def test_explicit_apps_dry_run_and_version(tmp_path, monkeypatch):
    monkeypatch.delenv("ERI_RELEASE_PLAN_JSON", raising=False)
    m, _ = sel.select("workflow_dispatch", "main", "note,chat", "", False)
    assert [(c["app"], c["version"]) for c in m] == [("chat", ""), ("note", "")]
    m, _ = sel.select("workflow_dispatch", "main", "all", "1.2.0", True)
    assert [c["app"] for c in m] == ["brain", "chat", "note", "task"] and {c["version"] for c in m} == {"1.2.0"}
    with pytest.raises(SystemExit):
        sel.select("workflow_dispatch", "main", "chat,tsak", "", False)


def test_upload_without_version_needs_the_planner(tmp_path, monkeypatch):
    plan_file(tmp_path, monkeypatch, [{"app": "chat", "version": "1.1.30"}])
    assert sel.select("workflow_dispatch", "main", "chat", "", True)[0][0]["version"] == "1.1.30"
    plan_file(tmp_path, monkeypatch, [])
    with pytest.raises(SystemExit):
        sel.select("workflow_dispatch", "main", "chat", "", True)


def test_unreadable_planner_output_never_means_nothing(tmp_path, monkeypatch):
    (tmp_path / "p.json").write_text('{"apps": [{"app": "chat"}]}')
    monkeypatch.setenv("ERI_RELEASE_PLAN_JSON", str(tmp_path / "p.json"))
    with pytest.raises(SystemExit):
        sel.select("workflow_dispatch", "main", "auto", "", False)
