# SPDX-License-Identifier: AGPL-3.0-only
"""Coda su disco per le scritture che il brain ha rifiutato.

Rigiocare e' idempotente perche' ogni fatto porta il suo fact_key: il brain
soppianta invece di duplicare. Percio' non serve deduplica qui.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class Spool:
    def __init__(self, path, max_entries: int = 500, max_bytes: int = 5 * 1024 * 1024):
        self.path = Path(path)
        self.max_entries = max_entries
        self.max_bytes = max_bytes

    def _read(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                logger.warning("spool: riga non deserializzabile, ignorata")
        return out

    def _write(self, entries: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not entries:
            if self.path.exists():
                self.path.write_text("", encoding="utf-8")
            return
        body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.path)

    def append(self, payload: Dict[str, Any]) -> None:
        entries = self._read()
        entries.append(payload)
        if len(entries) > self.max_entries:
            entries = entries[-self.max_entries:]
        self._write(entries)
        if self.path.exists() and self.path.stat().st_size > self.max_bytes:
            self._write(entries[len(entries) // 2:])

    # Dopo quanti tentativi falliti di fila una voce smette di essere un
    # contrattempo e diventa un guasto da segnalare. Tre: il caso normale e' il
    # breaker di client.py, che resta aperto 120s dopo 5 fallimenti — un drain
    # che ricapita dentro quella finestra e' atteso, tre di fila non lo sono piu'.
    TENTATIVI_PRIMA_DI_URLARE = 3

    def drain(self, send: Callable[[Dict[str, Any]], Any],
              on_stuck: Optional[Callable[[Dict[str, Any], int, Exception], None]] = None) -> int:
        """Rigioca la coda in ordine, fermandosi alla prima voce che fallisce.

        L'ordine conta (una sessione distillata prima dei fatti che ne derivano),
        quindi al primo errore tutto il resto resta in coda: e' voluto.

        COPIA DIFENSIVA (correzione di un difetto osservato in produzione):
        a `send` si passa una COPIA della voce, mai l'originale. Prima si passava
        l'oggetto vero e la closure in `__init__.py` faceva `entry.pop("kind")`:
        se poi `send` sollevava, la voce tornava in coda **gia' mutata**, senza
        piu' `kind`. Al giro dopo veniva scambiata per una `memory`, `add_memory`
        sollevava `TypeError`, e siccome la prima voce blocca tutte le altre la
        coda non ripartiva **mai piu'**, in silenzio: `['pending_session','memory']`
        -> dopo un solo guasto transitorio `['<SENZA kind>','memory']`, e li'
        restava a ogni giro successivo, senza una riga di traccia.
        La closure ora usa `.get`, ma la copia resta: e' lo spool a possedere la
        coda, e non deve fidarsi di come il chiamante tratta cio' che gli passa.

        Le chiavi che iniziano con `_` sono contabilita' dello spool (il contatore
        dei tentativi) e vengono tolte prima di consegnare: il destinatario riceve
        esattamente il payload che era stato accodato, ne' piu' ne' meno.
        """
        entries = self._read()
        if not entries:
            return 0
        inviati = 0
        restanti: List[Dict[str, Any]] = []
        for e in entries:
            if restanti:
                restanti.append(e)
                continue
            try:
                send({k: v for k, v in e.items() if not k.startswith("_")})
                inviati += 1
            except Exception as exc:
                tentativi = int(e.get("_tentativi") or 0) + 1
                e["_tentativi"] = tentativi
                restanti.append(e)
                if tentativi >= self.TENTATIVI_PRIMA_DI_URLARE:
                    logger.warning("spool: voce bloccata da %d tentativi (%s: %s)",
                                   tentativi, type(exc).__name__, exc)
                    if on_stuck:
                        try:
                            on_stuck(e, tentativi, exc)
                        except Exception:
                            pass    # la segnalazione non puo' peggiorare il guasto
        self._write(restanti)
        return inviati
