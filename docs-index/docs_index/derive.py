# SPDX-License-Identifier: AGPL-3.0-only
"""Derived shards: the hot tier of Stack Overflow (accepted answer and score >= 10), copied with its vectors."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np

from .shard import Shard, ShardWriter


def derive_hot(directory: str | Path, source: str = "so", name: str = "so-hot", log=print) -> Optional[dict]:
    """Write `<name>` from the `hot` rows of `<source>`; None if the source is missing."""
    d = Path(directory)
    if not (d / f"{source}.manifest.json").exists():
        return None
    src = Shard(d, source)
    w = ShardWriter(d, name)
    if w.count:                                     # always from scratch: it is cheap and the source may have changed
        w.db.close(); w._vec.close(); w._scale.close()
        for p in (w.p_db, w.p_vec, w.p_scale):
            p.unlink(missing_ok=True)
        w = ShardWriter(d, name)
    for r in src.db.execute("SELECT rowid FROM unit WHERE hot=1 ORDER BY rowid").fetchall():
        rid = int(r[0])
        u = src.get(rid)
        vec = src.vector(rid)
        w.add(u, vec if vec is not None else None)
        if w.count % 5000 == 0:
            w.checkpoint(str(rid))
    w.checkpoint("done")
    m = w.finalize({"family": "so", "derived_from": source, "embedder": src.manifest.get("embedder"),
                    "books": src.manifest.get("books"), "licences": src.manifest.get("licences"), "tier": "hot"}, keep_prev=False)
    log(f"[{name}] derived from {source}: {m['units']} units")
    return m
