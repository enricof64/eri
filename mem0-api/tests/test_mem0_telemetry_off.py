# SPDX-License-Identifier: AGPL-3.0-only
"""The mem0 library must not phone home (it reads MEM0_TELEMETRY at import)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "import mem0api, os; print(os.environ['MEM0_TELEMETRY'])"
)


def _value(env: dict) -> str:
    return subprocess.run(
        [sys.executable, "-I", "-c", CODE, str(ROOT)],
        capture_output=True, text=True, env=env, check=True,
    ).stdout.strip()


def test_telemetry_defaults_to_off():
    env = {k: v for k, v in os.environ.items() if k != "MEM0_TELEMETRY"}
    assert _value(env) == "False"


def test_operator_choice_wins():
    assert _value(dict(os.environ, MEM0_TELEMETRY="True")) == "True"
