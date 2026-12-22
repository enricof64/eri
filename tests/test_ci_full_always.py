# SPDX-License-Identifier: MPL-2.0
"""Full CI runs on every non-draft PR; drafts get only the light gates; the label
`ci:full` is a recognised no-op; "Checks result" is red unless the full set passed."""
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"


def _load(name):
    return yaml.safe_load((WF / name).read_text())


def _on(doc):
    # PyYAML reads the bare key `on` as boolean True.
    return doc.get("on", doc.get(True))


def _step_script(doc, job, step_id=None, name=None):
    for st in doc["jobs"][job]["steps"]:
        if (step_id and st.get("id") == step_id) or (name and st.get("name") == name):
            return st
    raise AssertionError((job, step_id, name))


def test_pr_triggers_have_no_label_events_and_keep_ready_for_review():
    types = _on(_load("pr.yml"))["pull_request"]["types"]
    assert "ready_for_review" in types
    assert "labeled" not in types and "unlabeled" not in types, "a label must not restart a run"
    assert {"opened", "synchronize", "reopened"} <= set(types)


@pytest.mark.parametrize("name", ["install-smoke.yml", "ios-compile-linux.yml"])
def test_path_scoped_heavy_workflows_follow_draft_rule(name):
    doc = _load(name)
    assert "labeled" not in _on(doc)["pull_request"]["types"]
    text = (WF / name).read_text()
    assert "!github.event.pull_request.draft" in text
    assert "contains(github.event.pull_request.labels" not in text


def _mode_script():
    st = _step_script(_load("pr.yml"), "modo", step_id="m")
    return st["run"], st["env"]


def _run_mode(tmp_path, bozza, rilevante_files, label="false"):
    """Execute the real `modo` script with a fake `gh` and return its outputs."""
    script, env = _mode_script()
    assert "BOZZA" in env and "draft" in env["BOZZA"]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nprintf '%s\\n' " + " ".join(f"'{f}'" for f in rilevante_files) + "\n")
    gh.chmod(0o755)
    out = tmp_path / "out"
    summ = tmp_path / "sum"
    r = subprocess.run(
        ["bash", "-c", script],
        env={
            "PATH": f"{bindir}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(out),
            "GITHUB_STEP_SUMMARY": str(summ),
            "GITHUB_REPOSITORY": "o/r",
            "GH_TOKEN": "x",
            "BOZZA": bozza,
            "ETICHETTA": label,
            "AZIONE": "synchronize",
            "NUMERO": "1",
        },
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    return dict(l.split("=", 1) for l in out.read_text().splitlines())


CODE = ["eri-core/app.py"]
DOCS = ["docs/dev/x.md", "README.md"]


def test_mode_non_draft_code_pr_is_full_without_label(tmp_path):
    o = _run_mode(tmp_path, "false", CODE, label="false")
    assert o["completo"] == "true" and o["bozza"] == "false"


def test_mode_draft_is_never_full_even_with_label(tmp_path):
    o = _run_mode(tmp_path, "true", CODE, label="true")
    assert o["completo"] == "false" and o["bozza"] == "true" and o["rilevante"] == "true"


def test_mode_docs_only_runs_nothing_heavy(tmp_path):
    o = _run_mode(tmp_path, "false", DOCS)
    assert o["completo"] == "false" and o["rilevante"] == "false"


def test_mode_label_is_a_noop_on_non_draft(tmp_path):
    a = _run_mode(tmp_path / "a" if (tmp_path / "a").mkdir() is None else tmp_path, "false", CODE, "true")
    b = _run_mode(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, "false", CODE, "false")
    assert a == b


def test_heavy_jobs_depend_on_full_mode_only():
    doc = _load("pr.yml")
    for j in ("tests", "images", "android"):
        cond = doc["jobs"][j]["if"]
        assert "needs.modo.outputs.completo == 'true'" in cond
        assert "ci:full" not in cond
        assert "modo" in doc["jobs"][j]["needs"]


def test_gate_waits_for_all_and_runs_unless_cancelled():
    g = _load("pr.yml")["jobs"]["gate"]
    assert set(g["needs"]) == {"modo", "checks", "tests", "images", "android"}
    assert g["if"].replace(" ", "").startswith("${{!cancelled()")   # runs unless the run is cancelled
    assert "always()" not in g["if"]
    assert g["name"] == "Checks result"


def test_edited_without_base_change_runs_no_job():
    """`edited` is a trigger only for a retarget (changes.base); a title/body edit skips every root job."""
    doc = _load("pr.yml")
    on = doc.get("on") or doc[True]
    assert "edited" in on["pull_request"]["types"]
    guard = "github.event.action!='edited'||github.event.changes.base"
    for j in ("modo", "checks", "gate"):
        assert guard in doc["jobs"][j]["if"].replace(" ", ""), j
    grp = doc["concurrency"]["group"]
    assert "edited" in grp and "run_id" in grp and doc["concurrency"]["cancel-in-progress"] is True


def _gate_script():
    return _step_script(_load("pr.yml"), "gate", name="Summarise")["run"]


def _run_gate(tmp_path, **env):
    """Run the real gate script with a fake gh; return (exit code, status states)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    log = tmp_path / "gh.log"
    gh = bindir / "gh"
    gh.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\nexit 0\n")
    gh.chmod(0o755)
    base = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "sum"),
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_RUN_ID": "1",
        "SHA_TESTA": "abc",
        "URL_RUN": "u",
        "GH_TOKEN": "x",
        "MODO": "success",
        "CODICE": "success",
        "TEST": "success",
        "IMMAGINI": "success",
        "ANDROID": "success",
        "COMPLETO": "true",
        "RILEVANTE": "true",
        "BOZZA": "false",
    }
    base.update(env)
    r = subprocess.run(["bash", "-c", _gate_script()], env=base, capture_output=True, text=True)
    calls = log.read_text() if log.exists() else ""
    states = re.findall(r"state=(\w+)", calls)
    return r.returncode, states


def test_gate_full_green(tmp_path):
    rc, st = _run_gate(tmp_path)
    assert rc == 0 and st[-1] == "success"


def test_gate_full_skipped_is_ok(tmp_path):
    rc, st = _run_gate(tmp_path, ANDROID="skipped", IMMAGINI="skipped")
    assert rc == 0 and st[-1] == "success"


@pytest.mark.parametrize("which", ["TEST", "IMMAGINI", "ANDROID"])
@pytest.mark.parametrize("res", ["failure", "cancelled"])
def test_gate_red_when_a_full_job_did_not_pass(tmp_path, which, res):
    rc, st = _run_gate(tmp_path, **{which: res})
    assert rc == 1 and st[-1] == "failure"


def test_gate_red_when_gates_red(tmp_path):
    rc, st = _run_gate(tmp_path, CODICE="failure", TEST="skipped", IMMAGINI="skipped", ANDROID="skipped")
    assert rc == 1 and st[-1] == "failure"


def test_gate_red_when_mode_failed(tmp_path):
    rc, _ = _run_gate(tmp_path, MODO="failure", COMPLETO="")
    assert rc == 1


def test_gate_draft_light_green_status_pending(tmp_path):
    rc, st = _run_gate(
        tmp_path, COMPLETO="false", BOZZA="true", TEST="skipped", IMMAGINI="skipped", ANDROID="skipped"
    )
    assert rc == 0 and st[-1] == "pending"


def test_gate_docs_only_green_status_success(tmp_path):
    rc, st = _run_gate(
        tmp_path, COMPLETO="false", RILEVANTE="false", TEST="skipped", IMMAGINI="skipped", ANDROID="skipped"
    )
    assert rc == 0 and st[-1] == "success"


def test_gate_non_draft_without_full_run_is_never_green(tmp_path):
    rc, st = _run_gate(
        tmp_path, COMPLETO="false", BOZZA="false", TEST="skipped", IMMAGINI="skipped", ANDROID="skipped"
    )
    assert rc == 1 and st[-1] == "failure"


def test_full_ci_description_keeps_the_prefix_merge_scripts_read():
    # build-una-volta.sh promotion and the merge queues read `Full CI` = success
    # with a description starting with `full`.
    s = (WF / "pr.yml").read_text()
    assert 'stato success "full: tests=' in s
    assert 'context="Full CI"' in s
    assert 'startswith("full")' in (ROOT / ".github/scripts/build-una-volta.sh").read_text()


def test_pr_concurrency_cancels_in_progress():
    for name in ("pr.yml", "install-smoke.yml", "ios-compile-linux.yml", "migrations.yml", "providers.yml", "privacy.yml"):
        c = _load(name)["concurrency"]
        assert "cancel-in-progress" in c, name
    c = _load("pr.yml")["concurrency"]
    assert c["cancel-in-progress"] is True
    assert "pull_request.number" in c["group"]


def test_no_workflow_runs_on_branch_push_without_a_pr():
    """`push:` is only for main/tags; no workflow listens to every branch."""
    for f in WF.glob("*.yml"):
        push = (_on(yaml.safe_load(f.read_text())) or {}).get("push")
        if push is None:
            continue
        assert "branches" in push or "tags" in push, f.name
        assert set(push.get("branches", [])) <= {"main"}, f.name
