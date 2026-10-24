"""Regole sui fatti a valore singolo.

    from brain_core.facts import vincitore, e_datato_dal_fatto
"""
from .supersede import ANNI_FATTO_DATATO, e_datato_dal_fatto, vincitore

__all__ = ["ANNI_FATTO_DATATO", "e_datato_dal_fatto", "vincitore"]
