# SPDX-License-Identifier: MPL-2.0
"""The TS port (apps/eri-cli/core/src/toolfix.ts) and `assist.toolcall_text.extract` share the vectors in
`apps/eri-cli/core/policy/toolcall_golden.jsonl`: this test keeps the Python side on them."""
import json
from pathlib import Path

import pytest

from assist.toolcall_text import extract

GOLDEN = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy" / "toolcall_golden.jsonl"
VECTORS = [json.loads(line) for line in GOLDEN.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_extract_matches_golden(v):
    tools = [{"function": {"name": n, "parameters": {"properties": {k: {"type": t} for k, t in p.items()}}}}
             for n, p in v["tools"].items()]
    clean, calls, names = extract(v["text"], tools)
    assert clean == v["clean"]
    assert [{"name": c["function"]["name"], "args": json.loads(c["function"]["arguments"])} for c in calls] == v["calls"]
    assert names == v["names"]
