# SPDX-License-Identifier: AGPL-3.0-only
"""Pack profiles for a laptop (SPEC 781.6) and the rules that keep a shard on the server.

`lite`: documentation shards in full + the hot tier of Stack Overflow. `full`: lite with the full Stack Overflow shard
instead of the hot tier, plus the Stack Exchange sites. A shard whose manifest says `local_only` is never offered.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

PROFILES: dict[str, list[str]] = {
    "lite": ["devdocs", "mdn", "man", "pep", "tldr", "ours", "official", "rfc", "so-hot"],
    "full": ["devdocs", "mdn", "man", "pep", "tldr", "ours", "official", "rfc", "so", "se"],
}
FILE_RX = re.compile(r"^[a-z0-9][a-z0-9-]*\.(sqlite|vec|scale|manifest\.json)$")
EXTS = ("sqlite", "vec", "scale")


def load_manifest(directory: Path, name: str) -> dict | None:
    p = directory / f"{name}.manifest.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def pack_listing(directory: str | Path, profile: str) -> dict:
    """What a client may download for `profile`: only finished, shareable shards that exist here."""
    d = Path(directory)
    if profile not in PROFILES:
        raise KeyError(profile)
    shards = []
    for name in PROFILES[profile]:
        m = load_manifest(d, name)
        if not m or m.get("local_only") or not all((d / f"{name}.{e}").exists() for e in ("sqlite",)):
            continue
        files = m.get("files") or {}
        shards.append({"name": name, "units": m.get("units"), "embedder": m.get("embedder"), "built": m.get("built"),
                       "bytes": m.get("bytes"), "manifest": m,
                       "files": {e: {"name": f"{name}.{e}", **files[e]} for e in EXTS if e in files}})
    return {"profile": profile, "shards": shards, "bytes": sum(int(s.get("bytes") or 0) for s in shards)}


def servable(directory: str | Path, filename: str) -> Path | None:
    """The path of a downloadable file, or None (bad name, unknown, or a local_only shard)."""
    if not FILE_RX.match(filename):
        return None
    d = Path(directory)
    name = filename.split(".", 1)[0]
    m = load_manifest(d, name)
    if not m or m.get("local_only"):
        return None
    p = d / filename
    return p if p.is_file() else None
