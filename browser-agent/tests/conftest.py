# SPDX-License-Identifier: AGPL-3.0-only
"""browser-agent tests: no network (the proxy tests use local sockets only),
no Chromium except in test_e2e.py, which is skipped when Playwright or its
browser is not installed (CI runs the same scenario inside the image:
`python -m browser_agent.selftest`, .github/scripts/image-smoke.sh)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
