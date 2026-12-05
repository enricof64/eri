# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests of .github/scripts/android-affected.py (docs/design/2026-12-05-per-app-releases.md, section 2)."""
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / ".github/scripts/android-affected.py"
spec = importlib.util.spec_from_file_location("android_affected", SCRIPT)
aa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aa)

A = "apps/brain-android"


def make_repo(tmp_path, builds=None, catalog=None):
    """Tiny project: model <- wiki <- chatui <- app-chat ; model <- app-phone ; kanban reads shared/golden."""
    builds = builds or {
        "core/model": "",
        "core/wiki": 'dependencies { api(project(":core:model")) }',
        "core/kanban": "",
        "core/chatui": 'dependencies {\n implementation(project(":core:wiki"))\n implementation(project(":core:kanban"))\n // project(":core:ghost")\n}',
        "app-chat": 'dependencies { implementation(project(":core:chatui")); implementation(project(":core:model")) }',
        "app-phone": 'dependencies { implementation(project(":core:model")) }',
    }
    mods = ["core:model", "core:wiki", "core:kanban", "core:chatui", "app-chat", "app-phone"]
    (tmp_path / A).mkdir(parents=True)
    (tmp_path / A / "settings.gradle.kts").write_text("".join(f'include(":{m}")\n' for m in mods))
    for d, text in builds.items():
        (tmp_path / A / d).mkdir(parents=True, exist_ok=True)
        (tmp_path / A / d / "build.gradle.kts").write_text(text)
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/android-apps.json").write_text(json.dumps(catalog or [
        {"app": "eri-chat", "module": "app-chat", "inputs": {":core:kanban": ["shared/golden"]}},
        {"app": "eri-phone", "module": "app-phone"},
    ]))
    return tmp_path


def run(tmp_path, *files):
    return aa.analyse(list(files), root=make_repo(tmp_path))


def test_wiki_change_does_not_select_phone(tmp_path):
    r = run(tmp_path, f"{A}/core/wiki/src/Main.kt")
    assert r["all"] is False
    assert r["apps"] == ["eri-chat"]
    assert ":core:wiki" in r["modules"] and ":app-phone" not in r["modules"]


def test_model_change_selects_every_dependent_app(tmp_path):
    r = run(tmp_path, f"{A}/core/model/src/M.kt")
    assert r["apps"] == ["eri-chat", "eri-phone"]
    assert set(r["modules"]) == {":core:model", ":core:wiki", ":core:chatui", ":app-chat", ":app-phone"}


@pytest.mark.parametrize("f", [
    f"{A}/build-logic/convention/src/X.kt", f"{A}/gradle/libs.versions.toml", f"{A}/gradle.properties",
    f"{A}/settings.gradle.kts", f"{A}/build.gradle.kts", ".github/gradle/ci-build-cache.init.gradle",
    ".github/scripts/android-gradle.sh", ".github/android-apps.json",
])
def test_global_input_selects_all(tmp_path, f):
    r = run(tmp_path, f)
    assert r["all"] is True and r["apps"] == ["eri-chat", "eri-phone"] and "global input" in r["reason"]


def test_unknown_file_selects_all(tmp_path):
    r = run(tmp_path, f"{A}/mystery/Thing.kt")
    assert r["all"] is True and "unknown file" in r["reason"]
    assert run(tmp_path / "second", f"{A}/.gitignore")["all"] is True


def test_markdown_only_selects_none(tmp_path):
    r = run(tmp_path, f"{A}/core/model/README.md", f"{A}/docs/x.md", "docs/a.md")
    assert r["all"] is False and r["apps"] == [] and r["modules"] == []


def test_files_outside_android_are_ignored(tmp_path):
    assert run(tmp_path, "brain-assist/server.py")["apps"] == []


def test_declared_extra_input(tmp_path):
    r = run(tmp_path, "shared/golden/board.jsonl")
    assert r["apps"] == ["eri-chat"] and ":core:kanban" in r["modules"] and ":core:model" not in r["modules"]


def test_parse_error_selects_all(tmp_path):
    root = make_repo(tmp_path)
    (root / A / "settings.gradle.kts").write_text("// nothing")
    r = aa.analyse([f"{A}/core/wiki/a.kt"], root=root)
    assert r["all"] is True and "settings.gradle.kts" in r["reason"]


def test_unmatched_project_reference_selects_all(tmp_path):
    for bad in ('api(projects.core.model)', 'api(project(path = ":core:model"))', 'api(project(":core:" + x))'):
        root = make_repo(tmp_path / str(abs(hash(bad))),
                         builds={"core/wiki": f"dependencies {{ {bad} }}", "core/model": "", "core/kanban": "",
                                 "core/chatui": "", "app-chat": "", "app-phone": ""})
        r = aa.analyse([f"{A}/core/model/a.kt"], root=root)
        assert r["all"] is True and "did not match" in r["reason"], bad


def test_dependency_on_unknown_module_selects_all(tmp_path):
    root = make_repo(tmp_path, builds={"core/wiki": 'x(project(":core:nope"))', "core/model": "", "core/kanban": "",
                                       "core/chatui": "", "app-chat": "", "app-phone": ""})
    assert aa.analyse([f"{A}/core/model/a.kt"], root=root)["all"] is True


def test_missing_catalog_selects_all(tmp_path):
    root = make_repo(tmp_path)
    (root / ".github/android-apps.json").write_text("{not json")
    assert aa.analyse([f"{A}/core/model/a.kt"], root=root)["all"] is True


def test_gradle_comments_are_not_dependencies(tmp_path):
    # core:chatui mentions :core:ghost only in a comment: no parse error, no edge.
    assert run(tmp_path, f"{A}/core/model/a.kt")["all"] is False


# ---- --verify comparison logic (fixture text, Gradle is never run) ----------------

GRADLE_OUT = """
implementation - Implementation only dependencies for source set 'main'.
+--- project :core:chatui
|    +--- project :core:kanban
|    \\--- project :core:wiki
|         \\--- project :core:model
\\--- project :core:model (*)
testImplementation
\\--- project :core:model
"""


def test_gradle_projects_parse():
    assert aa.gradle_projects(GRADLE_OUT) == {":core:chatui", ":core:kanban", ":core:wiki", ":core:model"}


def test_compare_graphs_ok_and_extra(tmp_path):
    _, g = aa.load_graph(make_repo(tmp_path))
    missing, extra = aa.compare_graphs(":app-chat", g, GRADLE_OUT)
    assert missing == [] and extra == []
    missing, extra = aa.compare_graphs(":app-chat", g, "\\--- project :core:chatui")
    assert missing == [] and extra == [":core:kanban", ":core:model", ":core:wiki"]


def test_compare_graphs_missing_edge(tmp_path):
    _, g = aa.load_graph(make_repo(tmp_path))
    missing, _ = aa.compare_graphs(":app-phone", g, "+--- project :core:model\n\\--- project :core:kanban")
    assert missing == [":core:kanban"]


def test_verify_without_gradlew_is_noop(tmp_path):
    assert aa.verify(tmp_path) == 0


# ---- the real repository -----------------------------------------------------------

def test_real_graph_parses_and_matches_catalog():
    modules, graph = aa.load_graph(REPO)
    cat = aa.load_catalog(REPO)
    assert {aa.app_module(a) for a in cat} <= set(modules)
    r = aa.analyse([f"{A}/core/wiki/src/x.kt"], root=REPO)
    assert r["all"] is False and "eri-phone" not in r["apps"]
    assert "eri-chat" in r["apps"]
    assert "eri-phone" in aa.analyse([f"{A}/core/model/src/x.kt"], root=REPO)["apps"]
    kb = aa.analyse(["shared/board-golden/board.jsonl"], root=REPO)
    assert ":core:kanban" in kb["modules"] and kb["all"] is False


def test_cli_stdin(monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO("README.md\n"))
    assert aa.main(["-"]) == 0
    assert json.loads(capsys.readouterr().out)["apps"] == []
