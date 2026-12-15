# SPDX-License-Identifier: MPL-2.0
"""Identità e deduplica degli insight: la chiave stabile derivata dal contenuto.

Vive qui, accanto a `supersede.py`, per la stessa ragione di quello: dentro
`eri-brain-api/server.py` non sarebbe collaudabile (importarlo tira su FastAPI, mem0
e psycopg2), e dentro `scripts/insights.py` sarebbe collaudabile solo con un LLM
e un database a portata di mano. Sono invece le regole che sbagliano in
silenzio: un errore qui non si vede il giorno del rilascio, si vede fra tre
settimane quando la stessa segnalazione «ignorata» ricompare ogni mattina.

PERCHE' LA CHIAVE E' UNA `fact_key`, NON UN HASH DEL TESTO
----------------------------------------------------------
Il progetto ha già questo problema risolto per le memorie a valore singolo. Una
`fact_key` (`salary_net_monthly`, `home_address`) nomina **il fatto**, non le
memorie che lo asseriscono: è per questo che la supersessione continua a
funzionare quando arriva la busta paga del mese dopo, mentre un hash del testo
avrebbe prodotto un gruppo nuovo ogni volta.

Un insight ha esattamente la stessa forma: `contradiction:salary_net_monthly` è
*la* contraddizione su quel fatto, e resta la stessa domani anche se il modello
la riformula con altre parole o se nel frattempo è arrivata una quindicesima
memoria che la alimenta. Quindi:

    chiave = "<tipo>:<soggetto normalizzato come una fact_key>"
    id     = sha256(user_id \\x00 chiave)  — deterministico, non casuale

Da cui la proprietà che serve a «Ignora»: il generatore di domani ricalcola lo
stesso id, la riga di `insight_dismissals` lo copre ancora, e la segnalazione
resta nascosta. Un `uuid4()` all'inserimento — la scelta ovvia — avrebbe fatto
riapparire ogni mattina tutto ciò che l'utente aveva scartato.

Il prezzo di questa scelta va detto, perché è reale e non è mitigabile qui: gli
`evidence_ids` **non** entrano nella chiave. Se domani nasce una contraddizione
diversa sullo stesso soggetto, resta nascosta dall'«Ignora» di ieri. È il verso
giusto in cui sbagliare — §4.3 del piano di refactoring è esplicito sul fatto
che una segnalazione falsa mostrata ogni mattina costa più di una segnalazione
vera non mostrata — ma è un compromesso, non una vittoria.

L'`user_id` entra nell'id e non nella chiave leggibile: due persone possono
avere la stessa contraddizione sullo stesso soggetto senza condividerne
l'«Ignora», che è personale.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

# I tre tipi che la card in home sa disegnare e che il generatore sa produrre.
# Un tipo inventato dal modello non è un errore da segnalare: è un insight da
# buttare, come qualunque altro campo che non rispetti lo schema.
INSIGHT_TYPES = ("contradiction", "novelty", "suggestion")

# Le azioni che l'interfaccia sa eseguire — oggi una sola. `action_kind` vuoto è
# legittimo e vuol dire «solo da leggere»; un `kind` che l'interfaccia non
# conosce sarebbe un bottone che non fa niente, quindi si normalizza a vuoto.
#
# La colonna `action_kind` resta generica come la vuole §4.3 del piano, ma
# l'elenco di ciò che si accetta è corto di proposito: ogni `kind` in più è un
# payload in più che il modello deve inventare correttamente, ed è esattamente
# lì che un modello locale sbaglia. Se ne aggiunge uno quando l'interfaccia sa
# davvero eseguirlo, non prima.
ACTION_KINDS = ("open_memory",)

# La normalizzazione è quella che `eri-brain-ingest/ingest.py` applica alla
# `fact_key` che il modello restituisce (`re.sub(r"[^a-z0-9_]", "", …)`), e il
# risultato rispetta il validatore di `eri-brain-api/server.py`
# (`[a-z0-9][a-z0-9._-]{0,63}`). Stessa regola, scritta una volta sola in un
# posto che ha dei test: le due copie in linea in quei file restano dove sono
# finché qualcuno non le unifica — non è questo il cambiamento che deve toccare
# il percorso di ingestione.
_KEY_STRIP = re.compile(r"[^a-z0-9_]")
KEY_MAX = 60

# Le chiavi ombrello che ingest.py già rifiuta per le memorie. Qui il danno è
# diverso ma della stessa famiglia: `finance_info` accorpa sotto un solo
# «Ignora» segnalazioni che non hanno niente a che vedere fra loro, e un
# «Ignora» troppo largo spegne in silenzio una funzione che l'utente crede
# accesa.
UMBRELLA_KEY = re.compile(r"(_terms|_details|_info|_conditions|_clauses|_data|_settings)$")


def normalise_key(raw: Any) -> str:
    """Un soggetto qualsiasi → uno slug stabile, o "" se non ne resta niente.

    Deliberatamente identica al trattamento della `fact_key` in ingestione:
    minuscolo, spazi in underscore, tutto il resto via, taglio a 60 caratteri.
    Il taglio è parte della chiave: due soggetti che differiscono solo dopo il
    sessantesimo carattere diventano lo stesso insight, ed è preferibile a una
    chiave illimitata prodotta da un modello che a volte scrive una frase al
    posto di uno slug.
    """
    slug = _KEY_STRIP.sub("", str(raw or "").strip().lower().replace(" ", "_").replace("-", "_"))
    slug = re.sub(r"_+", "_", slug).strip("_")[:KEY_MAX].strip("_")
    return slug


def insight_key(type_: Any, subject: Any) -> str:
    """`"contradiction:salary_net_monthly"`, o "" se il tipo o il soggetto non reggono."""
    t = str(type_ or "").strip().lower()
    if t not in INSIGHT_TYPES:
        return ""
    subj = normalise_key(subject)
    # Uno slug di due caratteri non nomina niente ("x", "ok"): è quasi sempre il
    # modello che ha risposto a caso, e produrrebbe collisioni fra insight
    # diversi — cioè un «Ignora» che ne nasconde un altro.
    if len(subj) < 3 or UMBRELLA_KEY.search(subj):
        return ""
    return f"{t}:{subj}"


def insight_id(user_id: Any, key: str) -> str:
    """L'id di riga: deterministico, stabile fra esecuzioni, per utente.

    Trentadue esadecimali di SHA-256 — la stessa funzione con cui il progetto
    già indicizza i token (`hashlib.sha256(token.encode())`). Non è un segreto e
    non deve esserlo: serve solo che due esecuzioni dello stesso generatore, su
    macchine diverse e a distanza di mesi, producano la stessa stringa.
    """
    u = str(user_id or "").strip().lower()
    return hashlib.sha256(f"{u}\x00{key}".encode()).hexdigest()[:32]


def build_insight(user_id: Any, type_: Any, subject: Any, text: Any,
                  evidence_ids: Sequence[Any],
                  action_kind: Any = "", model: str = "",
                  generated_at: str = "") -> Optional[Dict[str, Any]]:
    """Un insight validato e con la sua chiave, oppure `None`.

    `None` non è un errore da registrare: è il caso normale. Un modello locale
    che risponde a una domanda difficile sbaglia campi in continuazione, e
    l'unico comportamento accettabile in home è **non mostrare**. Le condizioni
    per sopravvivere sono tutte necessarie:

      · tipo fra quelli previsti e soggetto che produce uno slug utilizzabile;
      · un testo che dica qualcosa (tre caratteri non sono una segnalazione);
      · **almeno un `evidence_id`**. È il vincolo che rende la card verificabile
        invece che oracolare: un insight senza prove non si può controllare, e
        uno che non si può controllare non si può nemmeno smentire.

    Il payload dell'azione non è un parametro: si costruisce qui dalle prove
    già risolte, perché è l'unica versione di cui si sappia che punta a
    qualcosa di esistente.
    """
    key = insight_key(type_, subject)
    if not key:
        return None
    txt = " ".join(str(text or "").split())[:400]
    if len(txt) < 4:
        return None
    ev = []
    for e in evidence_ids or ():
        s = str(e or "").strip()
        if s and s not in ev:
            ev.append(s)
    if not ev:
        return None
    kind = str(action_kind or "").strip().lower()
    if kind not in ACTION_KINDS:
        kind = ""
    # Il payload NON viene dal modello, nemmeno quando il modello lo propone:
    # `open_memory` deve puntare a una memoria che esiste, e le uniche che si
    # sanno esistenti sono quelle già risolte in `evidence_ids`. Un payload
    # inventato produrrebbe un bottone che apre una scheda vuota — un guasto
    # peggiore dell'assenza del bottone, perché sembra colpa dei dati.
    payload = {"id": ev[0]} if kind == "open_memory" else {}
    return {
        "id": insight_id(user_id, key),
        "user_id": str(user_id or "").strip().lower(),
        "type": key.split(":", 1)[0],
        "insight_key": key,
        "text": txt,
        "action_kind": kind,
        "action_payload": payload,
        "evidence_ids": ev[:12],
        "generated_at": generated_at,
        "model": model,
    }


def dedupe(insights: Iterable[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Un insight per chiave e per utente, il primo che si è visto.

    Serve **dentro** una singola esecuzione, ed è la metà che si dimentica: la
    deduplica fra esecuzioni la fa già l'indice unico `(user_id, insight_key)`
    sulla tabella, quella dentro l'esecuzione no. Un modello a cui si danno 200
    memorie emette con regolarità la stessa contraddizione due volte, con due
    formulazioni diverse e due sottoinsiemi di prove; senza questo passaggio
    l'`INSERT` batch fallirebbe sul vincolo, oppure — peggio, con un
    `ON CONFLICT DO UPDATE` — l'ultima copia sovrascriverebbe la prima e il
    risultato dipenderebbe dall'ordine in cui il modello ha scritto.

    «Il primo vince» e non «l'ultimo» perché il prompt chiede di ordinare per
    importanza: la prima copia è quella che il modello considera più solida.
    """
    seen: Dict[tuple, Dict[str, Any]] = {}
    for ins in insights:
        if not ins:
            continue
        k = (ins.get("user_id") or "", ins.get("insight_key") or "")
        if not k[1] or k in seen:
            continue
        seen[k] = ins
    return list(seen.values())


def from_llm_items(items: Iterable[Any], memory_ids: Sequence[str], user_id: str,
                   model: str = "", generated_at: str = "") -> List[Dict[str, Any]]:
    """Gli oggetti JSON del modello → insight validati e deduplicati.

    Le prove arrivano come **indici** nell'elenco numerato che il modello ha
    davanti (`"i": [3, 17]`), non come id: un id di memoria è un UUID, e un
    modello locale che deve ricopiarne quattro ne inventa uno. Un indice fuori
    intervallo è invece riconoscibile a colpo sicuro, e l'insight che lo porta
    si butta qui — prima di scrivere, prima di mostrare. È il primo dei due
    filtri contro il falso positivo silenzioso; il secondo è la risoluzione
    delle prove in lettura (`GET /v1/insights`), che coglie il caso in cui la
    memoria esisteva quando è stato generato l'insight ed è stata cancellata
    dopo.
    """
    out = []
    for it in items or ():
        if not isinstance(it, dict):
            continue
        raw_idx = it.get("i")
        if isinstance(raw_idx, (int, str)):
            raw_idx = [raw_idx]
        ids, bad = [], False
        for x in raw_idx or ():
            try:
                pos = int(x)
            except (TypeError, ValueError):
                bad = True
                break
            if not 0 <= pos < len(memory_ids):
                bad = True
                break
            ids.append(memory_ids[pos])
        if bad:
            continue
        # Del blocco `action` si legge solo il `kind`: il payload che il modello
        # propone si scarta senza guardarlo, perché `build_insight` lo ricostruisce
        # dalle prove — le uniche memorie di cui si sappia che esistono.
        action = it.get("action") if isinstance(it.get("action"), dict) else {}
        out.append(build_insight(
            user_id, it.get("type"), it.get("subject"), it.get("text"), ids,
            action_kind=action.get("kind"),
            model=model, generated_at=generated_at))
    return dedupe(out)
