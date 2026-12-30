# SPDX-License-Identifier: MPL-2.0
"""The `android` output of pr.yml's Mode job may only say `false` when the Android job
would pick no app: its path filter must cover every path in .github/android-apps.json."""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _filter():
    doc = yaml.safe_load((ROOT / ".github/workflows/pr.yml").read_text())
    run = next(s for s in doc["jobs"]["modo"]["steps"] if s.get("id") == "m")["run"]
    m = re.search(r"grep -qE '(\^\(apps/brain-android/.*?)' <<<", run)
    assert m, "android filter not found in pr.yml"
    return re.compile(m.group(1))


def test_filter_covers_every_catalog_path():
    rx = _filter()
    apps = json.loads((ROOT / ".github/android-apps.json").read_text())
    paths = set()
    for a in apps:
        paths |= {p for p in a["paths"] if not p.startswith(":(exclude")}
        paths.add(".github/workflows/" + a["workflow"])
        for v in (a.get("inputs") or {}).values():
            paths |= set(v)
    assert paths
    for p in sorted(paths):
        probe = p if p.endswith(".yml") else p.rstrip("/") + "/x"
        assert rx.search(probe), f"android-apps.json path not covered by pr.yml filter: {p}"


def test_filter_covers_shared_job_inputs():
    rx = _filter()
    for p in (".github/workflows/_android-app.yml", ".github/android-apps.json", ".github/gradle/a",
              ".github/actions/build-una-volta/action.yml", ".github/scripts/build-una-volta.sh"):
        assert rx.search(p), p


def test_filter_skips_unrelated():
    rx = _filter()
    for p in ("docs/dev/ci.md", "brain-assist/app/x.py", "rust/Cargo.toml"):
        assert not rx.search(p), p
