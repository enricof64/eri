# SPDX-License-Identifier: MPL-2.0
"""The hook for semantic mail search (ERI Mail M2a): an interface and a null implementation. The RAG slice registers a real one;
until then `available()` is false and the API says so instead of pretending. Mail text never leaves the store through
this module: an implementation receives the person and the query, and answers message ids with scores."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Protocol


@dataclass(frozen=True)
class SemanticHit:
    mailbox: str
    message_id: str
    score: float


class SemanticIndex(Protocol):
    def available(self, person: str) -> bool: ...

    def search(self, person: str, text: str, limit: int) -> List[SemanticHit]: ...


class NullSemantic:
    def available(self, person: str) -> bool:
        return False

    def search(self, person: str, text: str, limit: int) -> List[SemanticHit]:
        return []


_IMPL: SemanticIndex = NullSemantic()


def register(impl: SemanticIndex) -> None:
    global _IMPL
    _IMPL = impl


def get() -> SemanticIndex:
    return _IMPL
