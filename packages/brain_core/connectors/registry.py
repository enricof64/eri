# SPDX-License-Identifier: MPL-2.0
"""Connector registry — discovers one file per service, exposes the old API.

Dropping a `.py` file in this folder that defines a `Connector` subclass is the
entire installation procedure. There is no list to keep in sync, because a list
is exactly the thing that gets forgotten in a pull request: the module is found,
imported and indexed by its `key`.

The public functions — `catalog`, `field_map`, `is_secret`, `validate`, `mask`,
`missing_required`, `source_name`, `by_source`, plus the `CONNECTORS` dict and
the two scope constants — are the API of the old `shared/connectors.py`, which
this package replaced: eri-brain-api and eri-brain-ingest switched the import line and
nothing else.

This module imports nothing from the services (no server.py, no ingest.py) and
touches neither network nor database: it is a library, and `test_registry.py`
runs it offline.
"""

import importlib
import importlib.util
import logging
import os
import pkgutil
import re
from pathlib import Path

from .base import (SCOPE_PER_USER, SCOPE_SHARED, Connection, Connector,
                   DocRef, Document, field)

# Sources produced by the Second Brain itself: they appear in the statistics but
# are not configurable, and must not show up among the connectors in the UI.
DERIVED_SOURCES = {"digest", "monica-photo-link"}

# Utility modules of the folder: they are not connectors.
_SKIP = {"base", "registry", "__init__"}

_classes: dict = {}
CONNECTORS: dict = {}


def _discover() -> dict:
    """Import every sibling module and collect the Connector subclasses.

    A module that blows up on import must not be able to take down all the
    other connectors: the error is re-raised with the file name, because a
    connector that vanishes silently is the best way to find out six months
    later, looking at empty statistics.
    """
    found: dict = {}
    package = __package__ or "brain_core.connectors"
    for info in pkgutil.iter_modules([str(Path(__file__).parent)]):
        name = info.name
        if name in _SKIP or name.startswith(("_", "test_")):
            continue
        try:
            module = importlib.import_module(f"{package}.{name}")
        except Exception as e:                                   # pragma: no cover
            raise ImportError(f"connettore '{name}' non importabile: {e}") from e
        for attr in vars(module).values():
            if (isinstance(attr, type) and issubclass(attr, Connector)
                    and attr is not Connector and attr.key
                    # Only classes defined *in that* module: otherwise a
                    # `from .base import Connector` or a reuse across files
                    # would register the same connector twice.
                    and attr.__module__ == module.__name__):
                if attr.key in found and found[attr.key] is not attr:
                    raise ValueError(
                        f"chiave duplicata '{attr.key}': {found[attr.key].__module__} "
                        f"e {attr.__module__}")
                found[attr.key] = attr
    # `order` decides the position in the UI; on a tie, alphabetical order.
    _discover_extra(found)
    return dict(sorted(found.items(), key=lambda kv: (kv[1].order, kv[0])))


def _extra_dirs() -> list:
    """Directories named by ERI_EXTRA_CONNECTORS (colon-separated): where an add-on ships its own
    connector files (one `Connector` subclass per `*.py`; helper modules start with `_`, which discovery
    skips). Missing directories are ignored."""
    raw = os.environ.get("ERI_EXTRA_CONNECTORS", "")
    return [Path(p) for p in raw.split(os.pathsep) if p.strip() and Path(p).is_dir()]


def _discover_extra(found: dict) -> None:
    import sys
    for folder in _extra_dirs():
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))          # so an `module:function` entry of the add-on imports
        for info in pkgutil.iter_modules([str(folder)]):
            name = info.name
            if name.startswith(("_", "test_")):
                continue
            spec = importlib.util.spec_from_file_location(f"_eri_extra_connector_{name}",
                                                          folder / f"{name}.py")
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(module)
            except Exception as e:
                # An add-on's broken file must not take the core's registry (and the ingest) down.
                logging.getLogger("brain_core.connectors").warning(
                    "extra connector %r skipped: %s: %s", name, type(e).__name__, e)
                continue
            for attr in vars(module).values():
                if (isinstance(attr, type) and issubclass(attr, Connector)
                        and attr is not Connector and attr.key
                        and attr.__module__ == module.__name__):
                    if attr.key in found:           # never shadow a built-in or an earlier add-on
                        logging.getLogger("brain_core.connectors").warning(
                            "extra connector %r skipped: key %r already registered", name, attr.key)
                        continue
                    found[attr.key] = attr


def reload() -> dict:
    """Re-run discovery. Useful in tests and after adding a file at runtime."""
    global _classes, CONNECTORS
    _classes = _discover()
    CONNECTORS = {k: c.meta() for k, c in _classes.items()}
    return CONNECTORS


reload()


# ── access to the classes (new part, not in the old module) ─────────────────

# Renamed environment variables: the new name wins, the old one is still read
# so an existing deployment keeps working without touching its env file.
LEGACY_ENV = {"ERI_PUSH_URL": "HERMES_PUSH_URL", "ERI_PUSH_SECRET": "HERMES_PUSH_SECRET"}


def getenv(var: str, environ=None) -> str:
    """Value of a connector's env variable (`env` of the catalog), falling back
    to its legacy name (`LEGACY_ENV`); "" when neither is set."""
    environ = os.environ if environ is None else environ
    return environ.get(var, "") or environ.get(LEGACY_ENV.get(var, ""), "")


def connector(key: str):
    """The Connector subclass for a key, or None."""
    return _classes.get(key)


def instance(key: str):
    """A ready-to-use connector instance, or None. One per call: connectors are
    stateless by contract, so sharing or not sharing them is irrelevant."""
    cls = _classes.get(key)
    return cls() if cls else None


def ingest_sources() -> list:
    """The sources the connectors bring into the ingest cycle, in cycle order.

    `[(source_id, "package.module:function", order, connector_key), ...]`, sorted by `order` (then
    source id). A source id declared twice is a bug in a connector file and raises, because the
    status of one source would silently overwrite the other's."""
    out, seen = [], {}
    for key, cls in _classes.items():
        for entry in getattr(cls, "ingest_sources", ()) or ():
            sid, target, order = entry
            if sid in seen:
                raise ValueError(f"sorgente di ingest duplicata '{sid}': {seen[sid]} e {key}")
            seen[sid] = key
            out.append((sid, target, int(order), key))
    return sorted(out, key=lambda e: (e[2], e[0]))


def known_images() -> dict:
    """{image name: (connector key, container port)} for discovery: built from the connector files, never typed twice."""
    out: dict = {}
    for key, cls in _classes.items():
        for img in getattr(cls, "images", ()) or ():
            out[str(img).lower()] = (key, int(getattr(cls, "default_port", 0) or 0))
    return out


def all_connectors() -> dict:
    """{key: Connector subclass} in catalog order."""
    return dict(_classes)


# ── API of the old shared/connectors.py (same names, same behaviour) ────────

def source_name(key: str) -> str:
    """Name under which the ingest records the source (normally the key itself)."""
    return CONNECTORS.get(key, {}).get("source", key)


def by_source() -> dict:
    """Reverse index source-name → catalog key."""
    return {source_name(k): k for k in CONNECTORS}


def catalog(scope: str = "") -> dict:
    return {k: v for k, v in CONNECTORS.items() if not scope or v["scope"] == scope}


def field_map(service: str) -> dict:
    return {f["key"]: f for f in CONNECTORS.get(service, {}).get("fields", [])}


def is_secret(service: str, key: str) -> bool:
    f = field_map(service).get(key)
    return bool(f and f["secret"])


def validate(service: str, config: dict) -> list:
    """Return a list of human-readable problems; empty means acceptable.

    Unknown keys are rejected rather than ignored: silently dropping a field the
    user typed is how a settings page ends up lying about what it saved."""
    if service not in CONNECTORS:
        return [f"connettore sconosciuto: {service}"]
    fields = field_map(service)
    problems = []
    for k, v in config.items():
        f = fields.get(k)
        if not f:
            problems.append(f"campo non previsto per {service}: {k}")
            continue
        if v in ("", None):
            continue
        if f["type"] == "int":
            try:
                int(str(v))
            except (TypeError, ValueError):
                problems.append(f"{f['label']}: deve essere un numero intero")
        elif f["type"] == "url" and not str(v).startswith(("http://", "https://")):
            problems.append(f"{f['label']}: deve iniziare con http:// o https://")
        elif f["type"] == "bool" and str(v).lower() not in ("0", "1", "true", "false", "si", "no"):
            problems.append(f"{f['label']}: deve essere vero o falso")
    if not problems:
        cls = _classes.get(service)
        if cls is not None:
            problems += list(cls().problems(config) or [])
    return problems


# ── multi-instance connectors (`multi`) ─────────────────────────────────────

INSTANCE_SEP = ":"
_INSTANCE_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def instance_id_ok(iid: str) -> bool:
    """Instance ids: lowercase slug, 1-32 chars (they end up in a database key,
    in a URL and, for e-mail, in the account name the model sees)."""
    return bool(_INSTANCE_RX.match(iid or ""))


def is_multi(service: str) -> bool:
    return bool(CONNECTORS.get(service, {}).get("multi"))


def instance_key(service: str, iid: str) -> str:
    """Registry row key of one instance: `<service>:<id>`."""
    return f"{service}{INSTANCE_SEP}{iid}"


def split_key(row_key: str):
    """(`service`, `instance id` or '') of a registry row key."""
    base, sep, iid = (row_key or "").partition(INSTANCE_SEP)
    return (base, iid) if sep and is_multi(base) else (row_key, "")


def resolve(service: str, config: dict) -> dict:
    """Effective configuration for consumers (see Connector.resolve)."""
    cls = _classes.get(service)
    return cls().resolve(dict(config or {})) if cls is not None else dict(config or {})


_SECRET_NAME_RX = re.compile(r"(^|_)(token|password|passwd|secret|api_?key|apikey|key)$", re.I)


def mask(service: str, config: dict) -> dict:
    """Config safe to hand to a browser: secrets reduced to a recognisable stub.

    At most the first 4 characters, and only of a value of 12 or more: a short
    password must not be half revealed by its "stub". Rows of a connector no
    longer in the catalog (orphans) are masked by field name instead, since
    the catalog cannot say which of their fields are secret."""
    known = service in CONNECTORS
    out = {}
    for k, v in (config or {}).items():
        secret = is_secret(service, k) if known else bool(_SECRET_NAME_RX.search(k or ""))
        if secret and isinstance(v, str) and v:
            out[k] = (v[:4] + "…") if len(v) >= 12 else "…"
        else:
            out[k] = v
    return out


def missing_required(service: str, config: dict) -> list:
    """Required fields with no value — what makes a connector 'incomplete'."""
    return [f["label"] for f in CONNECTORS.get(service, {}).get("fields", [])
            if f["required"] and not (config or {}).get(f["key"])]


__all__ = [
    "CONNECTORS", "DERIVED_SOURCES", "SCOPE_PER_USER", "SCOPE_SHARED",
    "Connection", "Connector", "DocRef", "Document", "field",
    "all_connectors", "by_source", "catalog", "connector", "field_map",
    "instance", "instance_id_ok", "instance_key", "is_multi", "is_secret",
    "mask", "missing_required", "reload", "resolve", "source_name", "split_key",
    "validate",
]
