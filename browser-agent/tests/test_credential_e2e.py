# SPDX-License-Identifier: AGPL-3.0-only
"""The credential hand-off in the real browser with the canary (SPEC §232).

Skipped when Chromium is not installed here; CI runs the same program inside the built image
(image-smoke.sh: `python -m browser_agent.credential_selftest`)."""
import subprocess
import sys

import pytest

pytest.importorskip("playwright.async_api")
from test_e2e import _chromium_ok  # noqa: E402


@pytest.mark.skipif(not _chromium_ok(), reason="Chromium for Playwright not installed (run in the image)")
@pytest.mark.parametrize("flags", [[], ["--mutation-control"]], ids=["canary", "negative-control"])
def test_canary(flags):
    r = subprocess.run([sys.executable, "-m", "browser_agent.credential_selftest", *flags], capture_output=True,
                       text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
