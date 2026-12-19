# SPDX-License-Identifier: MPL-2.0
"""The golden vectors in `shared/ingest-golden/vectors.json` are what THIS code produces, today.

They pin the decisions that, if a second ingest implementation (or a change here) got them wrong, would
re-embed already indexed documents or delete them: hashes, hrefs, part boundaries, mirror paths, owners, stale
sets and rendered texts (T1-T11, see `shared/ingest-golden/gen.py`). A change to the Python that moves any of
them fails here: regenerate the file in the same PR (`python3 shared/ingest-golden/gen.py`) only when the change
is intended, and say in the PR what it does to the existing index."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import test_support  # noqa: F401  (loads the service offline)

GEN = Path(__file__).resolve().parent.parent / "shared" / "ingest-golden" / "gen.py"


def _gen():
    spec = importlib.util.spec_from_file_location("ingest_golden_gen", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_vectors_match_the_code():
    gen = _gen()
    committed = json.loads(gen.OUT.read_text(encoding="utf-8"))
    fresh = json.loads(gen.render())
    for trap in sorted(k for k in fresh if k != "format"):
        assert fresh[trap] == committed.get(trap), (
            f"{trap} changed: the Python now decides differently from shared/ingest-golden/vectors.json. "
            "If intended, regenerate it with `python3 shared/ingest-golden/gen.py` and explain the effect on "
            "the existing index in the PR")


def test_streaming_cases_are_covered():
    """T1 must exercise the multi-byte sequences a streaming or non-Python decoder gets wrong."""
    t1 = json.loads(_gen().OUT.read_text(encoding="utf-8"))["T1"]
    hexes = {c["in"].get("hex", "") for c in t1}
    for needle in ("eda080", "c0af", "e282", "efbbbf", "f09f99"):
        assert any(needle in h for h in hexes), needle
    assert {c["out"]["formula"] for c in t1} == {"bytes", "utf8-ignore"}
