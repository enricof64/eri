# SPDX-License-Identifier: AGPL-3.0-only
"""Lettura della configurazione del plugin.

PERCHE' ESISTE (scoperto in attivazione, 2026-07-30): il file `.env` di Hermes
**non viene esportato in `os.environ`**. Hermes lo carica nel proprio "secret
scope" interno, quindi un plugin che fa `os.environ.get("SECOND_BRAIN_TOKEN")`
legge stringa vuota anche con la variabile scritta correttamente nel `.env`.
Sintomo osservato: `is_available()` False e mappa degli scope a 0 voci, con il
provider regolarmente scoperto e caricato — cioe' un guasto totalmente silenzioso.

Ordine di risoluzione: prima `os.environ` (cosi' il compose o un test possono
sovrascrivere), poi `$HERMES_HOME/.env`. Il file si legge una volta e si tiene
in cache: sta sul percorso di `initialize()`.
"""
import logging
import os
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# Una cache per HERMES_HOME: Hermes puo' servire piu' profili dallo stesso
# processo, e il `.env` del primo non deve rispondere per il secondo.
_cache: Dict[str, Dict[str, str]] = {}


def default_home() -> str:
    """La HERMES_HOME quando Hermes non la passa (es. `is_available()`, che gira
    prima di `initialize()`). Si chiede a Hermes stesso; fuori da Hermes vale
    `$HERMES_HOME`, poi `~/.hermes`. Nessun percorso legato a un'installazione."""
    try:
        from hermes_constants import get_hermes_home  # dentro Hermes
        return str(get_hermes_home())
    except Exception:
        pass
    return os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes")


def _parse(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        testo = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.info("second-brain: %s non leggibile (%s)", path, e)
        return out
    for riga in testo.splitlines():
        riga = riga.strip()
        if not riga or riga.startswith("#") or "=" not in riga:
            continue
        k, _, v = riga.partition("=")
        v = v.strip()
        # togli gli apici se il valore e' quotato
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        out[k.strip()] = v
    return out


def load(hermes_home: Optional[str] = None, force: bool = False) -> Dict[str, str]:
    """Carica e mette in cache il .env del profilo indicato."""
    home = hermes_home or default_home()
    if home in _cache and not force:
        return _cache[home]
    _cache[home] = _parse(Path(home) / ".env")
    if _cache[home]:
        logger.info("second-brain: %d variabili lette da %s/.env", len(_cache[home]), home)
    return _cache[home]


def get(name: str, default: str = "", hermes_home: Optional[str] = None) -> str:
    """Valore di configurazione: os.environ ha precedenza, poi il .env."""
    v = os.environ.get(name)
    if v:
        return v
    return load(hermes_home).get(name, default)
