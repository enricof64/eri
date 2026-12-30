# SPDX-License-Identifier: MPL-2.0
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("carry", ROOT / ".github/scripts/android-release-carry.py")
carry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(carry)

APPS = json.loads((ROOT / ".github/android-apps.json").read_text())


def names(r, k):
    return [e["public"] for e in r[k]]


def test_all_builds_everything_as_today():
    r = carry.plan("all", APPS)
    assert names(r, "build") == ["eri-brain", "eri-chat", "eri-note", "eri-task", "eri-phone", "eri-messaggi", "eri-files", "eri-finance", "eri-mail", "eri-archive"]
    assert r["carry"] == []
    assert carry.plan("", APPS) == r


def test_an_app_for_google_play_only_is_never_planned():
    # ERI Auto ships through Google Play (SPEC 901): the catalog says "github_release": false
    assert any(a["app"] == "eri-auto" and a.get("github_release") is False for a in APPS)
    assert "eri-auto" not in names(carry.plan("all", APPS), "build")
    with pytest.raises(ValueError):
        carry.plan("auto", APPS)


def test_chat_only():
    r = carry.plan("chat", APPS)
    assert names(r, "build") == ["eri-chat"]
    assert r["build"][0]["module"] == "app-chat"
    assert names(r, "carry") == ["eri-brain", "eri-note", "eri-task", "eri-phone", "eri-messaggi", "eri-files", "eri-finance", "eri-mail", "eri-archive"]


def test_list_with_spaces_and_brain_alias():
    r = carry.plan(" Brain, chat ,", APPS)
    assert names(r, "build") == ["eri-brain", "eri-chat"]
    assert r["build"][0]["module"] == "androidApp"


@pytest.mark.parametrize("bad", ["chatt", "chat,foo", ",", "second-brain"])
def test_bad_input_fails(bad):
    with pytest.raises(ValueError):
        carry.plan(bad, APPS)


def test_every_app_gets_its_own_release_tag_and_title():
    r = carry.plan("all", APPS)
    got = {e["public"]: (e["tag_prefix"], e["title"]) for e in r["build"]}
    assert got == {
        "eri-brain": ("brain", "ERI Brain"),
        "eri-chat": ("chat", "ERI Chat"),
        "eri-note": ("note", "ERI Note"),
        "eri-task": ("task", "ERI Task"),
        "eri-phone": ("phone", "ERI Phone"),
        "eri-messaggi": ("messaggi", "ERI Message"),
        "eri-files": ("files", "ERI Files"),
        "eri-finance": ("finance", "ERI Finance"),
        "eri-mail": ("mail", "ERI Mail"),
        "eri-archive": ("archive", "ERI Archive"),
    }
    # the tag prefixes are the short names accepted by the `apps` input, and are unique
    assert len({e["tag_prefix"] for e in r["build"]}) == 10


def test_unbuilt_apps_get_no_release():
    r = carry.plan("note", APPS)
    assert names(r, "build") == ["eri-note"]
    assert "eri-chat" in names(r, "carry")


WORKFLOW = (ROOT / ".github/workflows/android-release.yml").read_text()


def test_workflow_publishes_per_app_and_never_copies_old_apks():
    # one Release per built app, tagged by the plan (<prefix>-v<per-app version>); no copy of an earlier APK into a new Release
    assert ".tag]" in WORKFLOW and "release-plan.py" in WORKFLOW
    assert "--latest=false" in WORKFLOW
    assert "android-release-carry.py fetch" not in WORKFLOW
    assert "carried.txt" not in WORKFLOW
    assert 'gh release create "$TAG"' not in WORKFLOW


def test_workflow_is_dispatch_only_and_plans_before_the_release_environment():
    head = WORKFLOW.split("\njobs:")[0]
    assert "push:" not in head and "workflow_dispatch:" in head
    assert "default: auto" in head
    plan_job, release_job = WORKFLOW.split("\n  release:\n")
    assert "environment: release" not in plan_job and "secrets." not in plan_job
    assert "needs.plan.outputs.any == 'true'" in release_job
