# SPDX-License-Identifier: MPL-2.0
"""The committed golden fixtures (shared/mail-golden/expected.json) are what the Python oracle produces today."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def test_expected_json_matches_the_oracle():
    root = os.path.dirname(HERE)
    r = subprocess.run([sys.executable, os.path.join(root, "..", "shared", "mail-golden", "gen.py"), "--check"], cwd=root,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-800:]
