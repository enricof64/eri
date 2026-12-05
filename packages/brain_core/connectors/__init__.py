# SPDX-License-Identifier: AGPL-3.0-only
"""Connectors package: one file per external service, plus a registry.

    from brain_core.connectors import catalog, validate

The re-export is lazy (PEP 562) for a precise reason: the registry imports all
the sibling modules, and those modules import `.base` through this package.
Doing it on the fly avoids depending on the initialisation order, and whoever
wants only `base` does not pay for the discovery of a dozen modules.
"""


def __getattr__(name):
    import importlib
    registry = importlib.import_module(".registry", __name__)
    try:
        return getattr(registry, name)
    except AttributeError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None


def __dir__():
    import importlib
    return sorted(dir(importlib.import_module(".registry", __name__)))
