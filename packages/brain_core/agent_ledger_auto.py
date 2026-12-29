# SPDX-License-Identifier: MPL-2.0
"""Agent ledger: automatic recording from MACHINE signals (phase 2).

Platform code that holds a structured outcome (a check's exit code, a CI conclusion, a pull request that was
merged or closed, an error code from a crew step) sends it here as DATA. This module turns the signal into
ledger records, and it does so by code: the outcome, the approach identity, the subject and the evidence are
all derived from the structured fields. No free text from a model ever becomes a subject, a reason or an
approach, so nothing an agent wrote can reach the ledger through this door.

`signal_records(signal)` is pure (no database): it returns the keyword arguments for `agent_ledger.record`,
one per subject, always with `trust="machine_verified"`. Signals that say nothing definite (a check that
did not run, a CI run that was cancelled, a PR still open) return an empty list.

Signal kinds:

* `check`  - the project's own check command ended: `rc` (exit code), `command`, `ref` (the run), `files`.
* `ci`     - a CI conclusion for a pull request: `conclusion` (success/failure), `check` (name), `pr`, `sha`.
* `pr`     - a pull request ended: `state` (merged/closed), `pr`, `sha`.
* `step`   - a step of a crew, a consult or a background task failed: `step` (kind), `code`, `ref`, `subject_id`.
              Only failures are recorded: a step that worked is not an approach worth remembering.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping

from .agent_ledger import LedgerError, MAX_ID, _flat

KINDS = ("check", "ci", "pr", "step")
STEP_KINDS = ("crew", "consult", "task")
MAX_FILES = 3                      # the subjects of one signal: a few changed files, never the whole diff

_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
_CODE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")
_SHA = re.compile(r"[0-9a-f]{7,40}")
_FP = re.compile(r"[0-9a-f]{7,64}")
_PATH = re.compile(r"[A-Za-z0-9._@+/-][A-Za-z0-9._@+/-]{0,198}")
_SUBJECT_ID = re.compile(r"[a-z0-9][a-z0-9._:-]{0,100}")
_SLUG_BAD = re.compile(r"[^a-z0-9._-]+")


def _bad(msg: str) -> LedgerError:
    return LedgerError("ledger.bad_signal", msg)


def _int(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise _bad(f"{name}: an integer is required")
    return v


def _ref(v: Any, name: str) -> str:
    s = _flat(v)
    if not _REF.fullmatch(s):
        raise _bad(f"{name}: a short identifier is required")
    return s


def _family(command: Any) -> str:
    """The check command reduced to its family: the first three words, lower case, no flags with values.
    `pytest -x tests/` and `pytest -q` are the same approach; the identity must not depend on arguments."""
    words = [w for w in _flat(command).lower().split(" ") if w and not w.startswith("-")]
    fam = " ".join(words[:3])[:80]
    if not fam:
        raise _bad("command: the check command is required")
    return fam


def _slug(text: str) -> str:
    return _SLUG_BAD.sub("-", text.lower()).strip("-")[:60] or "check"


def _files(items: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for it in (items or [])[:MAX_FILES * 4]:
        if isinstance(it, str):
            path, fp = it, ""
        elif isinstance(it, Mapping):
            path, fp = str(it.get("path") or ""), str(it.get("fp") or "")
        else:
            continue
        path = path.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        path = path.lstrip("/")
        if not path or ".." in path.split("/") or not _PATH.fullmatch(path):
            continue                                            # an odd path is simply not a subject
        fp = fp.strip().lower()
        if fp and not _FP.fullmatch(fp):
            fp = ""
        if all(path != o["path"] for o in out):
            out.append({"path": path, "fp": fp})
        if len(out) >= MAX_FILES:
            break
    return out


def _subjects(files: List[Dict[str, str]], fallback: str) -> List[Dict[str, str]]:
    return [{"subject": f"file:{f['path']}", "fingerprint": f["fp"]} for f in files] or \
           [{"subject": fallback, "fingerprint": ""}]


def _evidence(*pairs: Any) -> List[str]:
    """ONE reference per event: the proof of this observation (a run, a commit, a PR). A second reference that
    is the same for every event would only add confidence, and a replay would not be told from a new run."""
    out = []
    for kind, ident in pairs:
        if ident and len(f"{kind}:{ident}") <= MAX_ID:
            out.append(f"{kind}:{ident}")
    return out


def signal_records(signal: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Structured signal -> [kwargs of `agent_ledger.record`] (without owner and scope). Raises LedgerError
    `ledger.bad_signal` for a malformed one; returns [] for a signal that is not a definite outcome."""
    kind = str(signal.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise _bad(f"kind: one of {', '.join(KINDS)}")
    if kind == "check":
        return _check(signal)
    if kind == "ci":
        return _ci(signal)
    if kind == "pr":
        return _pr(signal)
    return _step(signal)


def _check(s: Mapping[str, Any]) -> List[Dict[str, Any]]:
    if s.get("rc") is None:
        return []                                               # the check did not run: no outcome
    rc = _int(s.get("rc"), "rc")
    fam = _family(s.get("command"))
    ref = _ref(s.get("ref"), "ref")
    ok = rc == 0
    base = {"outcome": "worked" if ok else "failed", "approach": f"check: {fam}",
            "reason": "" if ok else f"the check exited with code {rc}", "method": "check", "target": fam,
            "evidence": _evidence(("run", ref)), "trust": "machine_verified"}
    return [{**base, **sub} for sub in _subjects(_files(s.get("files")), f"test:{_slug(fam)}")]


def _ci(s: Mapping[str, Any]) -> List[Dict[str, Any]]:
    concl = str(s.get("conclusion") or "").strip().lower()
    if concl not in ("success", "failure"):
        return []                                               # cancelled / neutral / pending: not an outcome
    pr = _int(s.get("pr"), "pr")
    sha = str(s.get("sha") or "").strip().lower()
    if sha and not _SHA.fullmatch(sha):
        raise _bad("sha: a commit id")
    name = _flat(s.get("check") or "ci").lower()
    name = _slug(name) if name else "ci"
    ok = concl == "success"
    base = {"outcome": "worked" if ok else "failed", "approach": f"CI check: {name}",
            "reason": "" if ok else f"the CI check '{name}' failed", "method": "ci", "target": name,
            "evidence": _evidence(("commit", sha) if sha else ("pr", str(pr))), "trust": "machine_verified"}
    return [{**base, **sub} for sub in _subjects(_files(s.get("files")), "topic:ci")]


def _pr(s: Mapping[str, Any]) -> List[Dict[str, Any]]:
    state = str(s.get("state") or "").strip().lower()
    if state not in ("merged", "closed"):
        return []                                               # still open: not an outcome yet
    pr = _int(s.get("pr"), "pr")
    sha = str(s.get("sha") or "").strip().lower()
    if sha and not _SHA.fullmatch(sha):
        raise _bad("sha: a commit id")
    merged = state == "merged"
    base = {"outcome": "worked" if merged else "failed", "approach": "pull request for the change",
            "reason": "" if merged else "the pull request was closed without merging", "method": "pr",
            "target": "pull-request", "evidence": _evidence(("pr", str(pr))),
            "trust": "machine_verified"}
    return [{**base, **sub} for sub in _subjects(_files(s.get("files")), "topic:pull-requests")]


def _step(s: Mapping[str, Any]) -> List[Dict[str, Any]]:
    step = str(s.get("step") or "").strip().lower()
    if step not in STEP_KINDS:
        raise _bad(f"step: one of {', '.join(STEP_KINDS)}")
    code = _flat(s.get("code")).lower()
    if not _CODE.fullmatch(code):
        raise _bad("code: a short error code (letters, digits, . _ -)")
    sid = _flat(s.get("subject_id")).lower()
    if not _SUBJECT_ID.fullmatch(sid):
        raise _bad("subject_id: a short identifier of the crew, agent or task")
    ref = _ref(s.get("ref"), "ref")
    return [{"outcome": "failed", "approach": f"{step} step ended with {code}", "reason": f"error code {code}",
             "method": f"step-{step}", "target": sid, "args": code, "evidence": _evidence(("run", ref)),
             "trust": "machine_verified", "subject": f"topic:{step}:{sid}", "fingerprint": ""}]
