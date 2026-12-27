# SPDX-License-Identifier: MPL-2.0
"""The one switch that turns an ingest source off: `INGEST_SOURCES_OFF`.

`INGEST_SOURCES_OFF=affine,hinotes` (source ids or connector keys, comma separated, read at call time).
A source named there is OFF, whatever credentials are configured and wherever they come from (the saved
connections or the environment): its job body never runs, so nothing is listed, fetched, queued or purged, and
the cycle publishes the status `retired` for it (not a failure, not `complete`). Take the name out to turn it
back on; its documents were never touched, so there is nothing to restore.

`INGEST_SIYUAN=off` is the older spelling of `INGEST_SOURCES_OFF=siyuan` and keeps working as an alias.
`INGEST_PIM` (default `off`) is the opposite switch for one source: `pim` (the contacts of eri-pim, `sources/pim.py`) is OFF
unless `INGEST_PIM=on`, so an install that did not choose it never indexes its address book twice.
`INGEST_EXTERNAL_SOURCES` (see `parity`) is a different thing: the source is ON, run by another engine.
"""
import os

_FALSE = ("off", "0", "false", "no")
_TRUE = ("on", "1", "true", "yes")


def off_names() -> set:
    names = {s.strip().lower() for s in os.getenv("INGEST_SOURCES_OFF", "").split(",") if s.strip()}
    if os.getenv("INGEST_SIYUAN", "on").strip().lower() in _FALSE:
        names.add("siyuan")
    if os.getenv("INGEST_PIM", "off").strip().lower() not in _TRUE:
        names.add("pim")
    return names


def _connector_key(source: str) -> str:
    try:
        from brain_core.connectors import registry
        for sid, _target, _order, key in registry.ingest_sources():
            if sid == source:
                return key
    except Exception:  # noqa: BLE001 - a registry that cannot load must not decide a switch
        pass
    return ""


def is_off(source: str) -> bool:
    """True when the source id, or the connector it belongs to, is named in the switch."""
    names = off_names()
    if not names:
        return False
    source = (source or "").strip().lower()
    return source in names or (_connector_key(source) or "\0") in names
