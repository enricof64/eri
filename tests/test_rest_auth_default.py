# SPDX-License-Identifier: AGPL-3.0-only
"""The REST auth middleware is `enforce` unless an operator says otherwise (docs/dev/security.md)."""
import subprocess
import sys
from pathlib import Path

SHARED = Path(__file__).resolve().parents[1] / "shared"


def test_default_mode_is_enforce():
    # A fresh interpreter with REST_AUTH_MODE unset (the module reads it at import time).
    code = ("import os, sys; os.environ.pop('REST_AUTH_MODE', None); sys.path.insert(0, %r); "
            "import rest_auth; print(rest_auth.MODE)" % str(SHARED))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "enforce"


def test_empty_value_is_enforce():
    code = ("import os, sys; os.environ['REST_AUTH_MODE'] = ''; sys.path.insert(0, %r); "
            "import rest_auth; print(rest_auth.MODE)" % str(SHARED))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "enforce"
