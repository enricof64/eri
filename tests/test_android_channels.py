# SPDX-License-Identifier: MPL-2.0
"""Release channels of the Android apps: dev = GitHub pre-release (default), stable = normal release;
android-promote.yml moves an existing release between the two (docs/dev/android.md, "Channels")."""
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github/workflows"


def load(name):
    d = yaml.safe_load((WF / name).read_text())
    return d, d.get(True) or d.get("on")  # PyYAML reads the key `on` as True


def test_release_channel_input_defaults_to_dev():
    _, on = load("android-release.yml")
    ch = on["workflow_dispatch"]["inputs"]["channel"]
    assert ch["type"] == "choice" and ch["options"] == ["dev", "stable"] and ch["default"] == "dev"


def test_release_uses_prerelease_flag_and_notes_line():
    text = (WF / "android-release.yml").read_text()
    assert "args+=(--prerelease)" in text and "Channel: dev (pre-release)" in text and "Channel: stable" in text


def test_promote_workflow_is_gated_and_least_privilege():
    wf, on = load("android-promote.yml")
    inp = on["workflow_dispatch"]["inputs"]
    assert inp["app"]["options"] == ["brain", "chat", "note", "task", "phone", "messaggi", "files", "finance", "mail", "archive"]
    assert inp["version"]["required"] is True
    assert inp["channel"]["default"] == "stable" and inp["channel"]["options"] == ["stable", "dev"]
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["promote"]
    assert job["environment"] == "release" and job["permissions"] == {"contents": "write"}
    assert "uses:" not in (WF / "android-promote.yml").read_text().replace("# ", "#")  # no third-party actions
