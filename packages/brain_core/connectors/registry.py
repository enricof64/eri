# SPDX-License-Identifier: AGPL-3.0-only
"""Connector registry — discovers one file per service, exposes the old API.

Dropping a `.py` file in this folder that defines a `Connector` subclass is the
entire installation procedure. There is no list to keep in sync, because a list
is exactly the thing that gets forgotten in a pull request: the module is found,
imported and indexed by its `key`.

The public functions — `catalog`, `field_map`, `is_secret`, `validate`, `mask`,
`missing_required`, `source_name`, `by_source`, plus the `CONNECTORS` dict and
the two scope constants — are the API of the old `shared/connectors.py`, which
this package replaced: mem0-api and mem0-ingest switched the import line and
nothing else.

This module imports nothing from the services (no server.py, no ingest.py) and
touches neither network nor database: it is a library, and `test_registry.py`
runs it offline.
"""

import importlib
import os
import pkgutil
import re
from pathlib import Path

from .base import (SCOPE_PER_USER, SCOPE_SHARED, Connection, Connector,
                   DocRef, Document, field)

# Sorgenti prodotte dal Second Brain stesso: compaiono nelle statistiche ma non
# sono configurabili, e non devono finire fra i connettori nella UI.
DERIVED_SOURCES = {"digest", "monica-photo-link"}

# Moduli di servizio della cartella: non sono connettori.
_SKIP = {"base", "registry", "__init__"}

_classes: dict = {}
CONNECTORS: dict = {}


def _discover() -> dict:
    """Import every sibling module and collect the Connector subclasses.

    Un modulo che esplode all'import non deve poter spegnere tutti gli altri
    connettori: l'errore viene rilanciato con il nome del file, perché un
    connettore che sparisce in silenzio è il modo migliore per accorgersene
    sei mesi dopo, guardando statistiche vuote.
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
                    # Solo le classi definite *in quel* modulo: altrimenti un
                    # `from .base import Connector` o un riuso fra file
                    # registrerebbe lo stesso connettore due volte.
                    and attr.__module__ == module.__name__):
                if attr.key in found and found[attr.key] is not attr:
                    raise ValueError(
                        f"chiave duplicata '{attr.key}': {found[attr.key].__module__} "
                        f"e {attr.__module__}")
                found[attr.key] = attr
    # `order` decide la posizione nella UI; a parità, ordine alfabetico.
    return dict(sorted(found.items(), key=lambda kv: (kv[1].order, kv[0])))


def reload() -> dict:
    """Re-run discovery. Useful in tests and after adding a file at runtime."""
    global _classes, CONNECTORS
    _classes = _discover()
    CONNECTORS = {k: c.meta() for k, c in _classes.items()}
    return CONNECTORS


reload()


# ── accesso alle classi (parte nuova, non c'era nel modulo vecchio) ──────────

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


# ── API del vecchio shared/connectors.py (stessi nomi, stesso comportamento) ─

def source_name(key: str) -> str:
    """Nome con cui l'ingest registra la sorgente (di norma la chiave stessa)."""
    return CONNECTORS.get(key, {}).get("source", key)


def by_source() -> dict:
    """Indice inverso nome-sorgente → chiave di catalogo."""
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


# ── connettori a più istanze (`multi`) ──────────────────────────────────────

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
