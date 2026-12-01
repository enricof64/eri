# SPDX-License-Identifier: AGPL-3.0-only
"""Regole sui fatti a valore singolo.

    from brain_core.facts import vincitore, e_datato_dal_fatto
    from brain_core.facts import classes, policy     # il registro delle classi di fatto e le regole di supersessione
"""
from . import classes, lineage, policy
from .supersede import ANNI_FATTO_DATATO, e_datato_dal_fatto, vincitore

__all__ = ["ANNI_FATTO_DATATO", "classes", "e_datato_dal_fatto", "lineage", "policy", "vincitore"]
