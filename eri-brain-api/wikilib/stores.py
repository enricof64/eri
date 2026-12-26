# SPDX-License-Identifier: MPL-2.0
"""Which store holds a wiki's files (SPEC 1001, slice W2): the old vault folder or the ERI Files wiki space.

The choice is per wiki and lives in the wiki's index row: `meta["store"] = {"kind": "files", "files_space": "wiki",
"dir": "", "moved_at": <epoch>}`. No record = the old vault (`FsVault`), exactly as before. `RoutedVault` has the vault
contract, so the 30 `self.vault.*` call sites of the service stay as they are: it reads the record LIVE on every call (no
cache), so a running server stops writing the old folder the moment the flip lands, and a rollback is just as immediate.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from .vault import VaultError, clean_rel

STORE_KEY = "store"
KIND_FILES = "files"
#: informational tombstone left in the OLD wiki folder (never used for routing; the index record is the switch)
TOMBSTONE = ".eri-moved-to-files.json"


def space_from_dir(space_dir: str) -> str:
    """Inverse of `vault.space_dir`: `personal--alice` -> `personal:alice` (only the first `--` is the separator)."""
    return space_dir.replace("--", ":", 1) if space_dir.startswith(("personal--", "shared--")) else space_dir


def record_of(wiki: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    rec = ((wiki or {}).get("meta") or {}).get(STORE_KEY)
    return rec if isinstance(rec, dict) and rec.get("kind") == KIND_FILES else None


def with_record(wiki: Dict[str, Any], rec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    meta = dict(wiki.get("meta") or {})
    if rec is None:
        meta.pop(STORE_KEY, None)
    else:
        meta[STORE_KEY] = rec
    return {**wiki, "meta": meta}


class RoutedVault:
    """`default` serves every wiki without a record; `files_for(space, record)` returns the `FilesVault` of one that has one."""

    def __init__(self, default: Any, index: Any, files_for: Callable[[str, Dict[str, Any]], Any]):
        self.default, self.index, self.files_for = default, index, files_for

    def _pick(self, rel: str) -> Any:
        parts = clean_rel(rel).split("/")
        if len(parts) < 2:
            return self.default
        rec = record_of(self.index.get_wiki(space_from_dir(parts[0]), parts[1]))
        if rec is None:
            return self.default
        try:
            return self.files_for(space_from_dir(parts[0]), rec)
        except VaultError:
            raise
        except Exception:                                   # noqa: BLE001 - never fall back to the old copy: it is stale
            raise VaultError(503, "wiki.store_unavailable", "the Files store of this wiki is not reachable") from None

    def read(self, rel: str) -> Optional[Tuple[str, int]]:
        return self._pick(rel).read(rel)

    def write(self, rel: str, text: str) -> int:
        return self._pick(rel).write(rel, text)

    def delete(self, rel: str) -> bool:
        return self._pick(rel).delete(rel)

    def write_bytes(self, rel: str, data: bytes) -> None:
        return self._pick(rel).write_bytes(rel, data)

    def read_bytes(self, rel: str) -> Optional[bytes]:
        return self._pick(rel).read_bytes(rel)

    def move(self, src: str, dst: str) -> None:
        a, b = self._pick(src), self._pick(dst)
        if a is b:
            return a.move(src, dst)
        data = a.read_bytes(src)                           # across two stores: copy, then remove
        if data is None:
            raise VaultError(404, "wiki.not_found", "file not found")
        if b.read_bytes(dst) is not None:
            raise VaultError(409, "wiki.exists", "the target path is taken")
        b.write_bytes(dst, data)
        a.delete(src)

    def listing(self, prefix: str) -> List[str]:
        return self._pick(prefix).listing(prefix)

    def count(self) -> int:
        return self.default.count()
