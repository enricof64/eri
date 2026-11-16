"""Regole sui fatti a valore singolo.

    from brain_core.facts import vincitore, e_datato_dal_fatto
    from brain_core.facts import lineage     # quando una fact_key puo' ritirare altri documenti
"""
from . import lineage
from .supersede import ANNI_FATTO_DATATO, e_datato_dal_fatto, vincitore

__all__ = ["ANNI_FATTO_DATATO", "e_datato_dal_fatto", "lineage", "vincitore"]
