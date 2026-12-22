# SPDX-License-Identifier: MPL-2.0
"""Offline tests of .github/scripts/model-name-check.py (literal model names in Kotlin/Rust/TS/JSON)."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/model-name-check.py"
spec = importlib.util.spec_from_file_location("model_name_check", SCRIPT)
mnc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mnc)


def _keys(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text)
    mnc.ROOT = tmp_path
    return [k for k, _, _ in mnc.findings(f)]


def test_kotlin_rust_ts_json_literals_are_found(tmp_path):
    assert _keys(tmp_path, "A.kt", 'val model = "local-invented-1"\n') == ["A.kt::model:local-invented-1"]
    assert _keys(tmp_path, "a.rs", 'let model = "qwen9-test".to_string();\n') == ["a.rs::model:qwen9-test"]
    assert _keys(tmp_path, "a.ts", 'const cfg = { model: "claude-test-5" };\n') == ["a.ts::model:claude-test-5"]
    assert _keys(tmp_path, "a.json", '{"default_model": "gemma-test-4"}\n') == ["a.json::model:gemma-test-4"]


def test_continuation_lines_take_the_context_above(tmp_path):
    assert _keys(tmp_path, "B.kt", 'val models = listOf(\n    "local-aa-1",\n)\n') == ["B.kt::model:local-aa-1"]


def test_not_a_model_context_comments_allow_and_other_strings(tmp_path):
    assert _keys(tmp_path, "C.kt", 'val name = "local-invented-1"\n') == []          # no «model» before it
    assert _keys(tmp_path, "C.kt", '// model = "local-invented-1"\n') == []
    assert _keys(tmp_path, "C.kt", 'val model = "local-invented-1" // model-name:allow (default value)\n') == []
    assert _keys(tmp_path, "C.kt", 'val model = "not a model name"\n') == []
    assert _keys(tmp_path, "d.rs", 'fn a() {}\n#[cfg(test)]\nmod t { let model = "local-x-1"; }\n') == []


def test_files_skip_tests_lockfiles_and_vendored_code(tmp_path, monkeypatch):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for rel in ("src/Main.kt", "src/MainTest.kt", "app/androidUnitTest/X.kt", "package-lock.json", "web/a.test.ts",
                "third-party/x/a.rs", "locales/it.json"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    monkeypatch.setattr(mnc, "ROOT", tmp_path)
    assert [p.relative_to(tmp_path).as_posix() for p in mnc.files()] == ["src/Main.kt"]


def test_the_repo_is_clean_against_its_own_baseline():
    mnc.ROOT = Path(__file__).resolve().parents[1]
    assert mnc.main() == 0
