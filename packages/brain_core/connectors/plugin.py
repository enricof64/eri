# SPDX-License-Identifier: AGPL-3.0-only
"""The connector plugin interface (design 2026-12-05-business-projects, section 10.4).

A provider (Google Drive, Mastodon, Plausible, ...) implements any subset of four
capabilities; the catalogue shows only what it implements:

    auth      begin(redirect_uri) / complete(code) / refresh / revoke -> sealed account record
    sync      list(account, scope) / fetch(ref) / changes(cursor)      -> documents for the RAG
    stats     collect(account, items, since) -> [(item, metric, value, taken_at)]
    publish   preview(draft) / send(approved_draft) / delete(ref)      -> external id and url

This module is a library: no network, no database. A plugin is NOT a ``Connector`` (the
settings-card kind with fields): plugins that need an OAuth account reuse the one the
installation registered (Google Connect), and no OAuth client id or secret is ever shipped
in the repository (``conformance.check`` fails on a plugin that carries one).

Permission levels (section 10.3), in increasing order of power:

    read            list, read, index, collect statistics            (default)
    draft           read plus prepare drafts inside ERI, nothing leaves
    write_approved  write to the provider after a per-action approval with preview
    write_auto      the owner's own ``trusted`` mark; NOT IMPLEMENTED: refused everywhere

``effective_level`` clamps what a person asks for to the installation ceiling and to what the
connector offers, and never returns ``write_auto``. ``guard_write`` is the check every write
method of every plugin starts with.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple, runtime_checkable

LEVELS: Tuple[str, ...] = ("read", "draft", "write_approved", "write_auto")
#: levels this code base implements; ``write_auto`` is a name in the vocabulary only
IMPLEMENTED: Tuple[str, ...] = ("read", "draft", "write_approved")
CAPABILITIES: Tuple[str, ...] = ("auth", "sync", "stats", "publish")
COST_MODELS: Tuple[str, ...] = ("free", "metered", "paid_plan")
#: the least level a capability may declare
MIN_LEVEL = {"auth": "read", "sync": "read", "stats": "read", "publish": "write_approved"}


class WriteRefused(PermissionError):
    """A write was attempted below ``write_approved`` (or at ``write_auto``)."""


def rank(level: str) -> int:
    try:
        return LEVELS.index(level)
    except ValueError:
        return -1


def refuses_write(level: str) -> bool:
    """True when ``level`` does not allow a write: below ``write_approved``, unknown, or the
    unimplemented ``write_auto``."""
    return level != "write_approved"


def guard_write(granted: str) -> None:
    """Every write method calls this first. ``write_approved`` still needs the per-action
    approval (the caller's job); this only refuses what no approval can fix."""
    if refuses_write(granted):
        raise WriteRefused(f"writes need the write_approved level, got {granted or 'none'}")


def effective_level(requested: str, *, admin_ceiling: str, connector_max: str) -> str:
    """The level in force: the lowest of what is asked, the installation ceiling and what the
    connector offers; unknown values count as ``read``; ``write_auto`` is never returned."""
    def norm(v: str) -> str:
        v = v if v in LEVELS else "read"
        return "write_approved" if v == "write_auto" else v
    return min((norm(requested), norm(admin_ceiling), norm(connector_max)), key=rank)


@dataclass(frozen=True)
class ApprovedDraft:
    """What ``publish.send`` receives: a frozen text, target and time that a person approved.
    ``digest`` binds them, so an edit after approval invalidates it (``verify``)."""
    draft_id: str
    channel: str
    account_id: str
    text: str
    scheduled_at: str
    approved_by: str
    digest: str

    @staticmethod
    def seal(draft_id: str, channel: str, account_id: str, text: str, scheduled_at: str,
             approved_by: str) -> "ApprovedDraft":
        return ApprovedDraft(draft_id, channel, account_id, text, scheduled_at, approved_by,
                             ApprovedDraft._digest(channel, account_id, text, scheduled_at))

    @staticmethod
    def _digest(channel: str, account_id: str, text: str, scheduled_at: str) -> str:
        return hashlib.sha256("\x1f".join((channel, account_id, text, scheduled_at)).encode()).hexdigest()

    def verify(self) -> bool:
        return bool(self.approved_by) and self.digest == self._digest(
            self.channel, self.account_id, self.text, self.scheduled_at)


@dataclass(frozen=True)
class SyncItem:
    ref_id: str                 # stable across cycles: becomes the RAG doc id
    title: str = ""
    version: str = ""           # modifiedTime + checksum or ETag: change detection without a download
    url: str = ""
    source_date: str = ""
    mime: str = ""


@dataclass(frozen=True)
class Info:
    """The declaration every plugin carries (read by the catalogue and the conformance suite)."""
    key: str
    label: str
    capabilities: Tuple[str, ...]
    #: the permission level each capability needs, e.g. {"sync": "read", "publish": "write_approved"}
    levels: Mapping[str, str]
    cost: str = "free"
    #: hosts the plugin may call (https only); every request is checked against it
    hosts: Tuple[str, ...] = ()
    docs: str = ""              # docs/connectors/<provider>.md
    manual_fallback: str = ""   # what works without the provider (design 10.7)


@runtime_checkable
class Plugin(Protocol):
    info: Info


@runtime_checkable
class SyncPlugin(Plugin, Protocol):
    def list(self, account: Mapping[str, Any], scope: Mapping[str, Any]) -> Iterable[SyncItem]: ...
    def fetch(self, account: Mapping[str, Any], ref_id: str) -> Mapping[str, Any]: ...
    def changes(self, account: Mapping[str, Any], cursor: str) -> Mapping[str, Any]: ...


@runtime_checkable
class StatsPlugin(Plugin, Protocol):
    def collect(self, account: Mapping[str, Any], items: Sequence[str], since: str) -> List[Tuple]: ...


@runtime_checkable
class PublishPlugin(Plugin, Protocol):
    def preview(self, draft: Mapping[str, Any]) -> Mapping[str, Any]: ...
    def send(self, account: Mapping[str, Any], approved: ApprovedDraft) -> Mapping[str, Any]: ...
    def delete(self, account: Mapping[str, Any], external_id: str) -> None: ...


@runtime_checkable
class AuthPlugin(Plugin, Protocol):
    def begin(self, redirect_uri: str) -> Mapping[str, Any]: ...
    def complete(self, code: str, state: Mapping[str, Any]) -> Mapping[str, Any]: ...
    def refresh(self, account: Mapping[str, Any]) -> Mapping[str, Any]: ...
    def revoke(self, account: Mapping[str, Any]) -> None: ...


#: capability -> the methods it requires
REQUIRED_METHODS: Dict[str, Tuple[str, ...]] = {
    "auth": ("begin", "complete", "refresh", "revoke"),
    "sync": ("list", "fetch", "changes"),
    "stats": ("collect",),
    "publish": ("preview", "send", "delete"),
}


class Registry:
    """Plugins by key. A key is registered once; the catalogue lists what each implements."""

    def __init__(self) -> None:
        self._p: Dict[str, Plugin] = {}

    def register(self, plugin: Plugin) -> Plugin:
        from . import conformance
        problems = conformance.check(plugin)
        if problems:
            raise ValueError(f"plugin {getattr(plugin.info, 'key', '?')} fails conformance: "
                             + "; ".join(problems))
        if plugin.info.key in self._p:
            raise ValueError(f"plugin key already registered: {plugin.info.key}")
        self._p[plugin.info.key] = plugin
        return plugin

    def get(self, key: str) -> Optional[Plugin]:
        return self._p.get(key)

    def catalog(self) -> List[Dict[str, Any]]:
        return [{"key": p.info.key, "label": p.info.label, "capabilities": list(p.info.capabilities),
                 "levels": dict(p.info.levels), "cost": p.info.cost, "docs": p.info.docs,
                 "manual_fallback": p.info.manual_fallback}
                for p in sorted(self._p.values(), key=lambda x: x.info.key)]


REGISTRY = Registry()
