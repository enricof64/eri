# SPDX-License-Identifier: AGPL-3.0-only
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
    assert names(r, "build") == ["eri-brain", "eri-chat", "eri-note", "eri-task", "eri-phone", "eri-messaggi"]
    assert r["carry"] == []
    assert carry.plan("", APPS) == r


def test_chat_only():
    r = carry.plan("chat", APPS)
    assert names(r, "build") == ["eri-chat"]
    assert r["build"][0]["module"] == "app-chat"
    assert names(r, "carry") == ["eri-brain", "eri-note", "eri-task", "eri-phone", "eri-messaggi"]


def test_list_with_spaces_and_brain_alias():
    r = carry.plan(" Brain, chat ,", APPS)
    assert names(r, "build") == ["eri-brain", "eri-chat"]
    assert r["build"][0]["module"] == "androidApp"


@pytest.mark.parametrize("bad", ["chatt", "chat,foo", ",", "second-brain"])
def test_bad_input_fails(bad):
    with pytest.raises(ValueError):
        carry.plan(bad, APPS)


REL = [
    {"tag": "v1.1.16", "assets": ["eri-chat-1.1.16.apk", "eri-brain-1.1.16.apk", "mapping-eri-brain-1.1.16.txt", "SHA256SUMS"]},
    {"tag": "v1.1.15", "assets": ["eri-note-1.1.15.apk", "mapping-eri-note-1.1.15.txt"]},
]


def test_find_previous_picks_newest_and_its_mapping():
    assert carry.find_previous("eri-brain", REL) == ("v1.1.16", "eri-brain-1.1.16.apk", "mapping-eri-brain-1.1.16.txt")
    assert carry.find_previous("eri-chat", REL) == ("v1.1.16", "eri-chat-1.1.16.apk", None)
    assert carry.find_previous("eri-note", REL)[0] == "v1.1.15"


def test_find_previous_does_not_confuse_prefixes_or_mappings():
    assert carry.find_previous("eri-task", REL) is None
    assert carry.find_previous("eri-ch", REL) is None


def test_fetch_downloads_unchanged_name_and_fails_when_missing(tmp_path):
    calls = []

    def run(*a):
        calls.append(a)
        if a[:2] == ("release", "download"):
            (tmp_path / "eri-note-1.1.15.apk").write_bytes(b"apk")
        return ""

    r = carry.fetch("eri-note", tmp_path, "v1.1.17", run=run, releases=REL)
    assert r == {"tag": "v1.1.15", "apk": "eri-note-1.1.15.apk", "mapping": "mapping-eri-note-1.1.15.txt"}
    assert "--pattern" in calls[0]
    with pytest.raises(LookupError, match="eri-phone"):
        carry.fetch("eri-phone", tmp_path, "v1.1.17", run=run, releases=REL)


def test_list_releases_skips_the_tag_being_cut():
    def run(*a):
        if a[1] == "list":
            return json.dumps([{"tagName": "v1.1.17"}, {"tagName": "v1.1.16"}])
        return json.dumps({"assets": [{"name": "eri-chat-1.1.16.apk"}]})

    assert carry.list_releases("v1.1.17", run=run) == [{"tag": "v1.1.16", "assets": ["eri-chat-1.1.16.apk"]}]
