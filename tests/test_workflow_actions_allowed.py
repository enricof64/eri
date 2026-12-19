# SPDX-License-Identifier: MPL-2.0
"""A workflow that uses an Action the repository does not allow never starts: the run ends as
`startup_failure` with no job and no log (that is what stopped the image-provenance PR). The allowlist is
a repository setting (Settings > Actions > selected actions); this mirrors it, so the mismatch shows up here."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# GitHub-owned (actions/*, github/*) are always allowed; these are the repository's extra patterns.
ALLOWED = re.compile(
    r"^(actions/|github/|docker/|gradle/actions/|android-actions/setup-android@|renovatebot/github-action@|astral-sh/setup-uv@|\./)"
)


def _uses():
    files = list((ROOT / ".github/workflows").glob("*.y*ml")) + list((ROOT / ".github/actions").rglob("*.y*ml"))
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"\s*(?:-\s*)?uses:\s*(\S+)", line)
            if m:
                yield f.relative_to(ROOT), n, m.group(1)


def test_every_action_is_allowed_by_the_repository():
    bad = [f"{f}:{n} {ref}" for f, n, ref in _uses() if not ALLOWED.match(ref)]
    assert not bad, "not in the repository's Actions allowlist (the run would be a startup_failure): " + ", ".join(bad)
