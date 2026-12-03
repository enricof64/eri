# SPDX-License-Identifier: AGPL-3.0-only
"""The `raw/` convention (SPEC §822.3): where raw verbatim data may live on disk.

Anything ERI writes that is a RAW copy of someone's words — call audio, call transcripts, an exported chat
archive kept for processing — lives under ONE directory, `ERI_RAW_DIR` (default `/data/raw`), and nowhere
else. The operator excludes that single path from the file backups (restic `--exclude`), so a backup
holds the distilled summaries, facts and memories but not the raw material. A new exporter that takes its
path from `raw_path()` is excluded automatically; one that does not fails `tests/test_raw_convention.py`.

Stdlib only (brain-assist copies this file into its image as `brain_core/rawpaths.py`).
"""
from __future__ import annotations

import os

DEFAULT_RAW_DIR = "/data/raw"


def raw_dir() -> str:
    return (os.environ.get("ERI_RAW_DIR") or DEFAULT_RAW_DIR).rstrip("/") or DEFAULT_RAW_DIR


def raw_path(*parts: str) -> str:
    """A path under the raw directory. Refuses anything that would climb out of it."""
    root = raw_dir()
    p = os.path.normpath(os.path.join(root, *parts))
    if p != root and not p.startswith(root + os.sep):
        raise ValueError("raw path escapes the raw directory")
    return p


def is_raw_path(path: str) -> bool:
    root = raw_dir()
    p = os.path.normpath(path)
    return p == root or p.startswith(root + os.sep)


def adopt_legacy(old: str, new: str) -> None:
    """One-time move of a file written before the convention existed (best effort, never raises)."""
    try:
        if old and os.path.exists(old) and not os.path.exists(new):
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.replace(old, new)
    except OSError:
        pass
