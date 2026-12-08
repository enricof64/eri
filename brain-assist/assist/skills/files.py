# SPDX-License-Identifier: AGPL-3.0-only
"""Files a skill bundles (SPEC §184): text resources next to its `SKILL.md`.

An Agent Skills folder often holds more than `SKILL.md`: references the text
tells the agent to read (`HUNTING.md`, `report-schema.json`), templates, small
scripts. ERI keeps them as **data**: UTF-8 text, under fixed limits, with safe
relative paths. Nothing here ever runs a file; a script is only runnable inside
an ERI Code session's sandbox, like any file of the repository there.

Pure functions only (no store, no network): the importer, the store and the
API all go through `check` so the limits hold whoever writes.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

# one path component: no leading dot (no hidden files, no `.`/`..`), a safe charset
_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
MAX_DEPTH = 5
MAX_PATH = 200
# text formats kept; anything else is skipped at import (binaries, images, archives)
TEXT_EXT = frozenset((
    "md", "markdown", "txt", "rst", "adoc", "json", "jsonc", "jsonl", "yaml", "yml", "toml", "csv", "tsv",
    "xml", "ini", "cfg", "conf", "properties", "html", "htm", "css", "scss", "js", "cjs", "mjs", "ts",
    "tsx", "jsx", "py", "sh", "bash", "zsh", "fish", "ps1", "rb", "go", "rs", "java", "kt", "swift", "c",
    "h", "cpp", "hpp", "cs", "php", "pl", "lua", "r", "sql", "graphql", "proto", "j2", "jinja", "tmpl",
    "tpl", "template", "mustache", "diff", "patch"))
TEXT_NAMES = frozenset(("LICENSE", "LICENCE", "NOTICE", "COPYING", "README", "AUTHORS", "CHANGELOG",
                        "Makefile", "Dockerfile", "Justfile"))
SKIP_DIRS = frozenset(("node_modules", "__pycache__"))
# files that RUN when something starts them: a skill that bundles one «contains scripts». Same list
# as the hub's `has_scripts` (eri-hub tools/build_index.py), plus anything under a `scripts/` folder.
SCRIPT_SUFFIXES = frozenset((".sh", ".bash", ".zsh", ".py", ".js", ".cjs", ".mjs", ".ts", ".rb", ".pl",
                             ".ps1", ".bat", ".cmd", ".php", ".go", ".rs", ".lua", ".exe", ".jar", ".wasm"))


def is_script(path: str) -> bool:
    """A file that is (or lives among) scripts: never shown to Chat, and sent
    to ERI Code only once the person confirmed the skill's scripts."""
    low = (path or "").lower()
    name = low.rsplit("/", 1)[-1]
    return ("." + name.rsplit(".", 1)[-1] in SCRIPT_SUFFIXES if "." in name else False) \
        or "scripts/" in f"/{low}"


def has_scripts(files: Iterable[Dict[str, Any]]) -> bool:
    return any(is_script(str(f.get("path") or "")) for f in files or [])


def plan(entries: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Which files of a manifest (`[{path, bytes, sha256}]`, no content yet)
    may be fetched: the same rules and limits as `check`, applied in path
    order. Returns (wanted, refused)."""
    lim = limits()
    wanted: List[Dict[str, Any]] = []
    refused: List[Dict[str, str]] = []
    total = 0
    seen = set()
    for f in sorted([x for x in (entries or []) if isinstance(x, dict)], key=lambda x: str(x.get("path") or "")):
        p = safe_path(f.get("path"))
        n = f.get("bytes")
        sh = str(f.get("sha256") or "").lower()
        if p is None:
            refused.append({"path": str(f.get("path") or "")[:MAX_PATH], "reason": "path"})
        elif p in seen:
            refused.append({"path": p, "reason": "duplicate"})
        elif not is_text_name(p):
            refused.append({"path": p, "reason": "not_text"})
        elif not isinstance(n, int) or isinstance(n, bool) or n < 0 or not re.fullmatch(r"[0-9a-f]{64}", sh):
            refused.append({"path": p, "reason": "manifest"})
        elif n > lim["file"]:
            refused.append({"path": p, "reason": "too_large"})
        elif len(wanted) >= lim["count"]:
            refused.append({"path": p, "reason": "too_many"})
        elif total + n > lim["total"]:
            refused.append({"path": p, "reason": "total"})
        else:
            seen.add(p)
            total += n
            wanted.append({"path": p, "bytes": n, "sha256": sh})
    return wanted, refused


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def limits() -> Dict[str, int]:
    """`count` files per skill, `file` bytes each, `total` bytes together."""
    return {"count": _int_env("SKILLS_FILES_MAX", 128),
            "file": _int_env("SKILLS_FILE_MAX_BYTES", 1024 * 1024),
            "total": _int_env("SKILLS_FILES_MAX_BYTES", 5 * 1024 * 1024)}


def sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def safe_path(path: Any) -> Optional[str]:
    """The path if it is a safe relative file path inside the skill folder,
    else None: `/`-separated, at most MAX_DEPTH parts, no empty / hidden /
    `..` part, no backslash, not the top-level `SKILL.md`."""
    if not isinstance(path, str) or not path or len(path) > MAX_PATH or "\\" in path or "\x00" in path:
        return None
    parts = path.split("/")
    if len(parts) > MAX_DEPTH or not all(_PART.match(p) for p in parts):
        return None
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return None
    if len(parts) == 1 and parts[0].lower() == "skill.md":
        return None
    return path


def is_text_name(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return name in TEXT_NAMES
    stem, ext = name.rsplit(".", 1)
    return ext.lower() in TEXT_EXT or (stem in TEXT_NAMES and ext.lower() in ("md", "txt"))


def decode(raw: bytes) -> Optional[str]:
    """UTF-8 text, or None for anything binary (invalid UTF-8 or a NUL byte)."""
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def digest(files: Iterable[Dict[str, Any]]) -> str:
    """One sha256 for a set of files (order-independent): what the person
    reviewed. Empty set = sha256 of the empty string."""
    lines = sorted(f"{f['path']}\x00{f.get('sha256') or sha256(f.get('content') or '')}" for f in files)
    return sha256("\n".join(lines))


def check(files: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """(kept, refused): the files that may be stored, each `{path, content,
    sha256, bytes}`, in path order; refused ones with a reason code. Enforced
    by the store whoever calls it. Limits are applied in path order, so the
    same input always keeps the same files."""
    lim = limits()
    kept: List[Dict[str, Any]] = []
    refused: List[Dict[str, str]] = []
    total = 0
    seen = set()
    items = [f for f in (files or []) if isinstance(f, dict)]
    for f in sorted(items, key=lambda x: str(x.get("path") or "")):
        p = safe_path(f.get("path"))
        content = f.get("content")
        if p is None:
            refused.append({"path": str(f.get("path") or "")[:MAX_PATH], "reason": "path"})
            continue
        if p in seen:
            refused.append({"path": p, "reason": "duplicate"})
            continue
        if not isinstance(content, str) or "\x00" in content:
            refused.append({"path": p, "reason": "binary"})
            continue
        n = len(content.encode("utf-8"))
        if n > lim["file"]:
            refused.append({"path": p, "reason": "too_large"})
            continue
        if len(kept) >= lim["count"]:
            refused.append({"path": p, "reason": "too_many"})
            continue
        if total + n > lim["total"]:
            refused.append({"path": p, "reason": "total"})
            continue
        seen.add(p)
        total += n
        kept.append({"path": p, "content": content, "sha256": sha256(content), "bytes": n})
    return kept, refused
