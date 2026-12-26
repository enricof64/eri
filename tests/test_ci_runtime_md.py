# SPDX-License-Identifier: MPL-2.0
"""CI path filters must not treat runtime .md (prompts, skills, manuals) as inert docs,
and the PR gate must fail when the mode job did not succeed."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"

RUNTIME_MD = [
    "brain-assist/assist/prompt_blocks/openui-v1.md",
    "brain-assist/assist/skills/builtin/adhd-focus.md",
    "apps/eri-cli/core/prompts/working.md",
]


def _excludes(text, start_marker):
    i = text.index(start_marker)
    return re.findall(r":\(exclude,glob\)[^\s')]+", text[i:i + 3000])


def _tracked(excludes):
    out = subprocess.run(
        ["git", "ls-files", "--", ".", *excludes], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    return set(out)


def _check(excludes):
    assert not any(e == ":(exclude,glob)**/*.md" for e in excludes), "wholesale **/*.md exclude"
    kept = _tracked(excludes)
    for f in RUNTIME_MD:
        if (ROOT / f).exists():
            assert f in kept, f"{f} is excluded from the CI plan"
    assert "README.md" not in kept
    assert not any(k.startswith("docs/") and k.endswith(".md") for k in kept)


def test_images_plan_keeps_runtime_md():
    _check(_excludes((WF / "images.yml").read_text(), "COMUNI=("))


def test_checks_plan_keeps_runtime_md():
    _check(_excludes((WF / "checks.yml").read_text(), "id: codice"))


def test_pr_light_run_not_docs_only_for_runtime_md():
    s = (WF / "pr.yml").read_text()
    m = re.search(r"grep -qvE '(.+?)' <<<\"\$files\"", s)
    assert m
    rx = re.compile(m.group(1).replace(r"\.", r"\."))
    for f in RUNTIME_MD:
        assert not rx.search(f), f
    assert rx.search("docs/x.md") and rx.search("README.md")


def test_gate_checks_mode_result():
    s = (WF / "pr.yml").read_text()
    assert "MODO: ${{ needs.modo.result }}" in s
    assert '"$MODO" != success' in s


def test_secrets_probe_removed():
    assert not list(WF.glob("secrets-probe*.yml"))
