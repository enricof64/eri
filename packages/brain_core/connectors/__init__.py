# SPDX-License-Identifier: AGPL-3.0-only
"""Connectors package: one file per external service, plus a registry.

    from brain_core.connectors import catalog, validate

Il re-export è pigro (PEP 562) per un motivo preciso: il registry importa tutti
i moduli fratelli, e quei moduli importano `.base` attraverso questo package.
Farlo al volo evita di dipendere dall'ordine di inizializzazione, e chi vuole
solo `base` non paga la scoperta di dodici moduli.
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
