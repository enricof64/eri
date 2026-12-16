#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Decide whether an iOS TestFlight attempt is worth repeating (ios-testflight.yml).

An attempt is retried ONLY when GitHub never gave its macOS job a runner: the
job ends cancelled/failed with the annotation "The job was not acquired by
Runner of type hosted even after multiple attempts", `runner_name` empty and no
step ever started. Every other outcome (success, a failing step, a job that had
a runner) is final. The reason is printed in the job summary.

    ios-retry-decide.py --attempt N --max 5          # in CI: reads the run through `gh api`
    ios-retry-decide.py --attempt N --jobs FILE      # offline: FILE = {"jobs":[...], "annotations": {"<job id>": [...]}}

An attempt is a matrix over apps (jobs named `attemptN (<app>) / ...`): each app is judged on its own and the NEXT attempt builds
only the apps that got no runner (output `apps`, a JSON list), so an app that succeeded (or really failed) is never built again.

Outputs (GITHUB_OUTPUT): retry=true|false, apps=<JSON list of apps to retry>, matrix=<the plan's {app,version} entries of those apps, from env PLAN_MATRIX>, category=<name>, reason=<text>.
Exit code 1 only when the last attempt was also not acquired (nothing left to try).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

NOT_ACQUIRED = "not acquired by runner"
BAD_CONCLUSIONS = {"failure", "cancelled", "timed_out"}


def _started_steps(job: dict) -> list[str]:
    return [s.get("name", "?") for s in job.get("steps") or []
            if s.get("conclusion") not in (None, "skipped")]


def classify_job(job: dict, annotations: list[dict] | None) -> tuple[str, str]:
    """-> (category, reason). category in: succeeded, not_acquired, runner_assigned,
    step_failed, no_runner_other, unknown."""
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return "succeeded", "the attempt succeeded"
    if conclusion not in BAD_CONCLUSIONS:
        return "unknown", f"job conclusion is {conclusion!r}, not a failure"
    started = _started_steps(job)
    if started:
        return "step_failed", f"a step ran ({', '.join(started[:3])}): a real build/sign/upload failure"
    if job.get("runner_name"):
        return "runner_assigned", f"runner {job['runner_name']!r} was assigned: not a runner-availability problem"
    if annotations is None:
        return "no_runner_other", "no runner and no step, but the annotations could not be read: not retried to be safe"
    texts = " | ".join((a.get("message") or "") + " " + (a.get("title") or "") for a in annotations).lower()
    if NOT_ACQUIRED in texts:
        return "not_acquired", "GitHub never gave the job a macOS runner (not acquired after multiple attempts)"
    return "no_runner_other", ("no runner and no step, but without the 'not acquired' annotation "
                               "(e.g. environment/deployment rule, billing or permission): not retried")


APP_IN_NAME = re.compile(r"^attempt\d+ \(([a-z]+)\)")


def decide(jobs: list[dict], attempt: int, max_attempts: int, annotations: dict) -> dict:
    prefix = f"attempt{attempt} "
    mine = [j for j in jobs if (j.get("name") or "").startswith(prefix) or (j.get("name") or "").startswith(f"attempt{attempt}/")]
    if not mine:
        return {"retry": False, "category": "unknown", "exhausted": False, "apps": [],
                "reason": f"no job named 'attempt{attempt} ...' found in the run: not retried"}
    per_app: list[tuple[str, str, str]] = []  # (app, category, reason)
    for j in mine:
        m = APP_IN_NAME.match(j.get("name") or "")
        cat, reason = classify_job(j, annotations.get(str(j["id"])))
        per_app.append((m.group(1) if m else "?", cat, reason))
    # only an app that never got a runner is worth another attempt; every other outcome of an app is final
    again = [app for app, cat, _ in per_app if cat == "not_acquired"]
    detail = "; ".join(f"{app}: {cat}" for app, cat, _ in per_app)
    if again and "?" in again:
        # a job name without the app cannot be rebuilt selectively: do not guess
        return {"retry": False, "category": "unknown", "exhausted": False, "apps": [],
                "reason": f"a not-acquired job has no '(<app>)' in its name, cannot retry selectively ({detail})"}
    if not again:
        first = next((c for c in per_app if c[1] != "succeeded"), per_app[0])
        return {"retry": False, "category": first[1], "exhausted": False, "apps": [],
                "reason": first[2] if len(per_app) == 1 else f"{detail}; first: {first[2]}"}
    if attempt >= max_attempts:
        return {"retry": False, "category": "not_acquired", "exhausted": True, "apps": again,
                "reason": f"attempt {attempt} of {max_attempts} also got no macOS runner for {', '.join(again)}: giving up"}
    return {"retry": True, "category": "not_acquired", "exhausted": False, "apps": again,
            "reason": f"no macOS runner for {', '.join(again)} ({detail})"}


def _gh(path: str) -> str:
    return subprocess.run(["gh", "api", "--paginate", path], check=True, capture_output=True, text=True).stdout


def _stream(text: str):
    dec, i = json.JSONDecoder(), 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        obj, i = dec.raw_decode(text, i)
        yield obj


def fetch(repo: str, run_id: str) -> tuple[list[dict], dict]:
    jobs: list[dict] = []
    for page in _stream(_gh(f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")):
        jobs += page.get("jobs", [])
    ann: dict = {}
    for j in jobs:
        try:
            ann[str(j["id"])] = [a for p in _stream(_gh(f"repos/{repo}/check-runs/{j['id']}/annotations?per_page=100"))
                                 for a in (p if isinstance(p, list) else [])]
        except Exception:  # unreadable -> the classifier refuses to retry
            pass
    return jobs, ann


def retry_matrix(apps: list[str]) -> list[dict]:
    """The plan's entries (app + its version) of the apps to build again; PLAN_MATRIX is the plan job's `matrix` output."""
    try:
        plan = json.loads(os.environ.get("PLAN_MATRIX") or "[]")
    except ValueError:
        plan = []
    return [e for e in plan if e.get("app") in apps]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempt", type=int, required=True)
    ap.add_argument("--max", type=int, default=5)
    ap.add_argument("--jobs", help="offline JSON instead of the API")
    a = ap.parse_args()
    if a.jobs:
        data = json.load(open(a.jobs))
        jobs, ann = data["jobs"], data.get("annotations", {})
    else:
        jobs, ann = fetch(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"])
    r = decide(jobs, a.attempt, a.max, ann)
    line = f"attempt {a.attempt}: {r['category']}: {r['reason']}"
    print(line)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"retry={'true' if r['retry'] else 'false'}\napps={json.dumps(r['apps'])}\nmatrix={json.dumps(retry_matrix(r['apps']), separators=(',', ':'))}\ncategory={r['category']}\nreason={r['reason']}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        if r["retry"]:
            head = f"Attempt {a.attempt}: no macOS runner for {', '.join(r['apps'])}, retrying only those (attempt {a.attempt + 1} of {a.max})"
        elif r["exhausted"]:
            head = f"Attempt {a.attempt}: no macOS runner, FAILED after {a.max} attempts"
        elif r["category"] == "succeeded":
            head = f"Attempt {a.attempt}: succeeded"
        else:
            head = f"Attempt {a.attempt}: not retried: {r['reason']}"
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(f"### {head}\n\n- category: `{r['category']}`\n- reason: {r['reason']}\n")
    if r["exhausted"]:
        print(f"::error::{r['reason']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
