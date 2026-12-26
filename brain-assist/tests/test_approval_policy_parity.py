# SPDX-License-Identifier: MPL-2.0
"""The approval policy of ERI Code: brain-assist's copy (a generated JSON + the clamp) is the runner's; this fails when the two drift.
`GEN=1 pytest tests/test_approval_policy_parity.py` rewrites the JSON from the runner."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "code-runner"))
from code_runner import approval_policy as P  # noqa: E402

JSON = Path(__file__).resolve().parents[1] / "assist" / "approval_policy_shipped.json"


def test_the_shipped_json_is_the_runners():
    want = json.dumps(P.shipped(), indent=1, sort_keys=True) + "\n"
    if os.environ.get("GEN") == "1":
        JSON.write_text(want, encoding="utf-8")
    assert JSON.read_text(encoding="utf-8") == want


def test_both_clamps_agree_on_every_combination():
    from assist import approval_policy_settings as S
    for admin in (False, True):
        for mode in P.MODES:
            for cat in P.categories():
                assert S.effective_level(mode, cat, {}, admin) == P.effective_level(mode, cat, {}, admin), (mode, cat, "default", admin)
                for lvl in P.LEVELS:
                    ov = {mode: {cat: lvl}}
                    assert S.effective_level(mode, cat, ov, admin) == P.effective_level(mode, cat, ov, admin), (mode, cat, lvl, admin)
