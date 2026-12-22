# SPDX-License-Identifier: MPL-2.0
"""A catalog entry with `"apk": false` (library-only contract, e.g. eri-files S0): no assembleDebug, no APK copy."""
import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows/_android-app.yml"
SCRIPT = ROOT / ".github/scripts/android-apk-apps.sh"
CATALOG = [
    {"app": "eri-chat", "module": "app-chat", "tests": [":app-chat:test"], "lint": [], "release": False},
    {"app": "eri-files", "module": "core:files", "tests": [":core:files:testDebugUnitTest"], "lint": [":core:files:lintDebug"],
     "apk": False, "release": False, "github_release": False},
]


def steps():
    d = yaml.safe_load(WF.read_text())
    return d["jobs"]["apk"]["steps"]


def jq_program(var: str) -> str:
    """The jq program the workflow assigns to shell variable `var` (tasks / tasks_apk)."""
    m = re.search(rf"{var}=\$\(jq -r --argjson s \"\$app_json\" '(.*?)' \"\$CAT\"\)", WF.read_text(), re.S)
    assert m, var
    return m.group(1)


def jq(program: str, cat: Path, apps: list[str]) -> str:
    return subprocess.run(["jq", "-r", "--argjson", "s", json.dumps(apps), program, str(cat)], capture_output=True, text=True, check=True).stdout.strip()


def test_tasks_skip_assemble_for_library_contract(tmp_path):
    cat = tmp_path / "c.json"; cat.write_text(json.dumps(CATALOG))
    t = jq(jq_program("tasks"), cat, ["eri-files"])
    assert ":core:files:testDebugUnitTest" in t and "assembleDebug" not in t
    assert ":app-chat:assembleDebug" in jq(jq_program("tasks"), cat, ["eri-chat", "eri-files"])
    assert jq(jq_program("tasks_apk"), cat, ["eri-files"]) in ("", "")
    assert jq(jq_program("tasks_apk"), cat, ["eri-chat", "eri-files"]) == ":app-chat:assembleDebug"


def test_apk_apps_filters_and_missing_key_means_true(tmp_path):
    cat = tmp_path / "c.json"; cat.write_text(json.dumps(CATALOG))
    run = lambda *a: subprocess.run(["bash", str(SCRIPT), str(cat), *a], capture_output=True, text=True).stdout.strip()
    assert run("eri-files") == "" and run("eri-chat", "eri-files") == "eri-chat" and run("eri-files", "eri-chat") == "eri-chat"


def test_copy_loop_does_not_fail_for_files_entry(tmp_path):
    """Dry run of the real loop of the workflow: the library has no APK, the app has one."""
    cat = tmp_path / ".github"; cat.mkdir(); (cat / "android-apps.json").write_text(json.dumps(CATALOG))
    text = WF.read_text()
    m = re.search(r"(          for a in \$APK_APPS; do\n.*?\n          done\n)", text, re.S)
    assert m and "$APPS;" not in m.group(1)
    (tmp_path / "app-chat/build/outputs/apk/debug").mkdir(parents=True)
    (tmp_path / "app-chat/build/outputs/apk/debug/app-chat-debug.apk").write_text("x")
    apps = subprocess.run(["bash", str(SCRIPT), str(cat / "android-apps.json"), "eri-chat", "eri-files"], capture_output=True, text=True).stdout.strip()
    env = {**os.environ, "APK_APPS": apps, "GITHUB_WORKSPACE": str(tmp_path), "APK_DIR": str(tmp_path / "apk"), "NOME": "1.0.1"}
    r = subprocess.run(["bash", "-euc", m.group(1)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "apk/eri-chat/eri-chat-1.0.1-debug.apk").exists() and not (tmp_path / "apk/eri-files").exists()
    # the old loop over every selected app (APPS) is what failed with `cp: cannot stat core:files/...`
    env["APK_APPS"] = "eri-chat eri-files"
    assert subprocess.run(["bash", "-euc", m.group(1)], cwd=tmp_path, env=env, capture_output=True, text=True).returncode != 0


def test_workflow_uses_apk_apps_for_every_apk_loop():
    text = WF.read_text()
    assert text.count("steps.piano.outputs.apk_apps") >= 4
    assert "android-apk-apps.sh" in text
