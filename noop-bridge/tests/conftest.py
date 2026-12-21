# SPDX-License-Identifier: MPL-2.0
"""compat_env lives in shared/ (the image copies it next to the package): put it on the path."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))

from noop_bridge import bridge  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    """Back-to-back POST retries must not slow the tests down."""
    monkeypatch.setattr(bridge, "POST_PAUSE_S", 0)
