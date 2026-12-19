# SPDX-License-Identifier: MPL-2.0
"""The `TaskBackend` interface: what ERI needs from a task store.

Adapters: `caldav.CalDavBackend` (default), `vikunja.VikunjaBackend`
(optional integration: a person who already uses Vikunja links their own). A new store
(Todoist, Microsoft To Do…) is one more adapter file with these methods and a
module-level `STORE = StoreSpec(...)` (`registry.py`); resolve, routes, tools
and the brief do not change.

Error contract (ApiError codes the app and the tools rely on):
`tasks.not_found` 404, `tasks.conflict` 412 (carries `current`),
`tasks.read_only` 403, `tasks.provider_error` 502, `tasks.timeout` 504,
`tasks.unsupported` 501 (a capability the adapter lacks), `tasks.invalid` 422.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol

from ..errors import ApiError
from .model import Task, TaskList


@dataclass
class Capabilities:
    """What a store can do beyond the common core. A flag that is False means the routes, the tools and
    the routes answer in words (`unsupported`, 501) and the status says so, never fail with a provider error.

    `sharing`: shared lists between two people of one server (CalDAV: Nextcloud's `oc:share`).
    `attribution`: who changed a to-do in a shared list from another app (CalDAV: Nextcloud's OCS Activity)."""
    sharing: bool = False
    subtasks: bool = True
    recurrence: bool = True
    reminders: bool = True
    labels: bool = True
    positions: bool = True
    attribution: bool = False

    def to_json(self) -> Dict[str, bool]:
        return dict(self.__dict__)


@dataclass
class Share:
    principal: str                 # adapter's id of the person (CalDAV: Nextcloud user)
    display: str = ""
    write: bool = False
    user_id: Optional[str] = None  # Second Brain user, when known

    def to_json(self) -> Dict[str, Any]:
        return dict(self.__dict__)


class ConflictError(ApiError):
    """412: the task changed on the server since the client read it."""

    def __init__(self, current: Optional[Task]):
        super().__init__(412, "tasks.conflict", "the task changed on the server meanwhile")
        self.current = current


class TaskBackend(Protocol):
    name: str                      # the store slug (see registry.py)
    capabilities: Capabilities

    async def lists(self) -> List[TaskList]: ...
    async def create_list(self, name: str, color: Optional[str] = None) -> TaskList: ...
    async def update_list(self, list_id: str, *, name: Optional[str] = None,
                          color: Optional[str] = None) -> TaskList: ...
    async def tasks(self, list_id: str) -> List[Task]: ...
    async def get(self, list_id: str, task_id: str) -> Task: ...
    async def create(self, list_id: str, task: Task) -> Task: ...
    async def update(self, list_id: str, task_id: str, changes: Dict[str, Any],
                     if_match: Optional[str] = None) -> Task: ...
    async def delete(self, list_id: str, task_id: str, if_match: Optional[str] = None) -> None: ...
    async def shares(self, list_id: str) -> List[Share]: ...
    async def share(self, list_id: str, principal: str, write: bool) -> None: ...
    async def unshare(self, list_id: str, principal: str) -> None: ...


def can_share(backend: Optional[object]) -> bool:
    """Whether a store has shared lists: `Capabilities.sharing`, not its name.
    (The share code also reads `origin`/`user` off the adapter, via getattr;
    a future store with sharing but no such account would need its own flag.)"""
    caps = getattr(backend, "capabilities", None)
    return bool(getattr(caps, "sharing", False))


def unsupported(what: str) -> ApiError:
    return ApiError(501, "tasks.unsupported", f"this task store does not support {what}")


SHARING_UNSUPPORTED = ("this task server has no shared lists (that is a Nextcloud extension): "
                       "lists stay personal here")
