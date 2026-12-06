# SPDX-License-Identifier: AGPL-3.0-only
"""Interface for per-project e-mail addresses (design section 11.6). Nothing is implemented.

A project may have several addresses, each mapped to an agent (the virtual default or an
extra one) and its own prompt. That builds on the mail profiles of #1105, whose table gets a
nullable ``project_id`` and ``agent_id``; until it merges this module only fixes the shape
and the safe default: no address belongs to any project, and a turn on the ``email`` channel
is never interactive (``policy.decide`` resolves no memory scope for it, even for a sender
who matches a member).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

CHANNEL = "email"


@dataclass(frozen=True)
class ProjectAddress:
    address: str
    project_id: str
    agent_id: str = ""           # empty = the project's virtual default agent
    prompt: str = ""             # per-address prompt override
    reply_mode: str = "draft"    # draft for approval; automatic reply only if the admin allows it


class AddressResolver(Protocol):
    def resolve(self, address: str) -> Optional[ProjectAddress]: ...


class NoProjectAddresses:
    """The default until mail profiles carry a project: no address maps to a project."""

    def resolve(self, address: str) -> Optional[ProjectAddress]:
        return None
