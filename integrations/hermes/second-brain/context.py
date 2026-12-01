# SPDX-License-Identifier: AGPL-3.0-only
"""Formattazione del contesto per il prompt, con tetti duri sui caratteri.

Il budget non e' cosmetico: questo testo entra in OGNI turno, quindi ogni
carattere sprecato e' contesto sottratto alla conversazione.

I testi che legge il MODELLO sono in inglese, come gli altri strumenti generici
del progetto (AGENTS.md): il plugin non sa in che lingua parla chi lo usa.
"""
from typing import Any, Dict, List, Optional

SOUL_HEADER = "## Who you are (agent memory)"
PERSONA_HEADER = "## Who you are talking to"
RECALL_HEADER = "## From the Second Brain, relevant to this question"
LOCATION_HEADER = "## Last known location (NOT the current location)"

# Oltre questa eta' la riga non si scrive proprio.
# PERCHE' 24 ORE: il telefono non traccia in continuo, quindi un punto vecchio e'
# la norma e non un guasto — ma un punto di ieri non dice piu' DOVE SEI, dice dove
# SEI STATO, e il modello non ha modo di pesare la differenza da solo. Fra le due
# forme di errore (tacere una posizione vecchia / far dire all'assistente che sei
# in un posto dove non sei piu') la seconda e' molto piu' costosa: e' esattamente
# il tipo di affermazione sicura e sbagliata che fa perdere fiducia in tutto il
# resto del blocco. Ventiquattro ore e' anche la soglia naturale del "oggi": entro
# la giornata il luogo e' ancora un indizio utile (sei in viaggio, sei a casa),
# oltre diventa cronologia, e la cronologia si chiede al brain con una domanda,
# non la si spinge nel prompt di ogni turno.
LOCATION_MAX_AGE_SECS = 24 * 3600


def _age_text(loc: Dict[str, Any]) -> str:
    """Eta' del punto in forma leggibile, calcolata qui da `age_seconds`.

    Non si usa `age_human` del server: e' localizzato (in italiano), mentre il
    testo per il modello e' in inglese."""
    try:
        secondi = max(0, int(loc.get("age_seconds") or 0))
    except (TypeError, ValueError):
        return "recently"
    if secondi < 90:
        return "moments ago"
    if secondi < 3600:
        return "%d minutes ago" % (secondi // 60)
    # si arrotonda per ECCESSO, non per difetto: fra il dire un punto piu' vecchio
    # di quello che e' e il dirlo piu' fresco, solo il secondo produce un errore
    # pericoloso (l'assistente tratta come attuale una posizione superata)
    ore = max(1, int(secondi / 3600.0 + 0.5))
    return "1 hour ago" if ore == 1 else "%d hours ago" % ore


def _place_text(loc: Dict[str, Any]) -> str:
    """Il nome del posto se c'e', altrimenti le coordinate: `place` puo' essere
    stringa vuota quando il geocoding non ha trovato nulla, e in quel caso le
    coordinate sono comunque meglio del silenzio."""
    posto = str(loc.get("place") or "").strip()
    if posto:
        return posto
    try:
        return ("%.4f, %.4f (raw coordinates, place name not resolved)"
                % (float(loc["lat"]), float(loc["lon"])))
    except (KeyError, TypeError, ValueError):
        return ""


def format_location(loc: Optional[Dict[str, Any]], user_id: str = "") -> str:
    """Una sezione di due righe, o stringa vuota.

    L'eta' sta DENTRO la stessa frase del luogo, prima ancora del punto fermo, e
    il verbo e' al passato: se la mettessimo come nota a margine ("ultimo
    aggiornamento: ...") il modello leggerebbe il luogo e ignorerebbe il resto,
    producendo "sei a X". Qui la frase non e' nemmeno pronunciabile senza l'eta'.
    """
    if not loc:
        return ""
    try:
        eta = max(0, int(loc.get("age_seconds") or 0))
    except (TypeError, ValueError):
        return ""      # senza eta' verificabile non si scrive nulla: vedi sopra
    if eta > LOCATION_MAX_AGE_SECS:
        return ""
    posto = _place_text(loc)
    if not posto:
        return ""
    chi = (user_id or "the user").strip()
    return (LOCATION_HEADER + "\n"
            + "- %s was at %s %s. This is the last GPS point the phone sent, "
              "not a live position: speak of it in the past tense "
              "(\"you were at...\"), never as if they were there now."
              % (chi, posto, _age_text(loc)))


# Il brain scrive anche record di AUDIT come se fossero memorie: decine di trail
# di supersessione su un solo scope personale. Pescando "le piu' recenti" finivano nel prompt
# con dentro gli ID interni ([aaaa1111] -> superseded by [bbbb2222]), mangiando
# mezzo budget. Non sono fatti: vanno esclusi sempre.
#
# AGGIUNTA, misurata: i trail di supersessione sono ora filtrati a
# monte da mem0-api (in /v1/ask e /v1/memories/search/) e infatti non compaiono
# piu'. Ne resta pero' una classe che il filtro a monte NON copre: i **report di
# igiene**, scritti nel layer `journal` di uno scope condiviso. Su query del tutto
# diverse fra loro compare ogni volta lo stesso record — "[<data>] Memory hygiene
# report: DUPLICATE: [aaaa1111] and [bbbb2222]..." — cioe' un hit su dodici bruciato in
# ogni singolo turno per dire all'utente che due suoi record interni sono
# duplicati. Le voci restano qui e non solo a monte perche' questa e' una
# decisione di PRESENTAZIONE: cosa merita di stare nel prompt, non cosa il brain
# deve conservare.
_RUMORE = ("supersession trail", "full-consolidation", "consolidation supersession",
           "memory hygiene report")

# Gli stessi record si riconoscono anche dai tag, che e' il segnale piu' robusto
# quando il testo cambia formulazione.
_TAG_RUMORE = ("supersession", "hygiene")


def _tags_of(item: Dict[str, Any]) -> List[str]:
    """Tag di un record, da qualunque endpoint arrivi.

    ATTENZIONE (verificato su un hit reale): /v1/memories/ li mette in
    `metadata`, ma /v1/ask li mette in **`meta`** —
    `{"layer": "journal", "meta": {"tags": ["hygiene"]}, ...}`. Guardando solo
    `metadata`, il controllo sui tag non scattava MAI sui risultati del recall,
    che sono proprio quelli che entrano in ogni turno.
    """
    for chiave in ("metadata", "meta"):
        m = item.get(chiave)
        if isinstance(m, dict) and isinstance(m.get("tags"), (list, tuple)):
            return [str(x).lower() for x in m["tags"]]
    return []


def is_noise(item: Dict[str, Any]) -> bool:
    t = _text_of(item).lower()
    if not t:
        return True
    if any(k in t[:80] for k in _RUMORE):
        return True
    return any(x in _TAG_RUMORE for x in _tags_of(item))


def _text_of(item: Dict[str, Any]) -> str:
    for k in ("text", "memory", "content"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _bullets(items: List[Dict[str, Any]]) -> List[str]:
    return ["- " + _text_of(i) for i in items if not is_noise(i)]


def _clip(s: str, budget: int) -> str:
    if len(s) <= budget:
        return s
    return s[: max(0, budget - 1)].rstrip() + "…"


def build_prompt_block(soul: List[Dict[str, Any]],
                       persona: List[Dict[str, Any]],
                       budget: int = 1500,
                       location: str = "") -> str:
    """Blocco statico per il system prompt. Il soul precede la persona.

    La posizione si aggiunge in coda ma il suo costo si SOTTRAE PRIMA dal budget.
    Non e' un dettaglio: il blocco misurato in produzione tocca esattamente i 1500
    caratteri, cioe' il taglio scatta gia' oggi. Concatenare e poi tagliare
    avrebbe quindi buttato via proprio la riga della posizione — e in silenzio,
    che e' il modo peggiore. Riservandole lo spazio, a perdere qualche riga e' la
    persona, che e' ridondante e ricostruibile dal recall; la posizione no.
    """
    parts: List[str] = []
    sb = _bullets(soul)
    pb = _bullets(persona)
    if sb:
        parts.append(SOUL_HEADER + "\n" + "\n".join(sb))
    if pb:
        parts.append(PERSONA_HEADER + "\n" + "\n".join(pb))
    if not parts:
        # con la sola posizione un blocco ha comunque senso: e' un'informazione
        # completa in se', non un frammento
        return location
    testa = _clip("\n\n".join(parts), budget - (len(location) + 2 if location else 0))
    return testa + "\n\n" + location if location else testa


def format_recall(hits: List[Dict[str, Any]], budget: int = 2000) -> str:
    """Contesto recuperato per il turno corrente.

    `hits` sono i `results` di /v1/ask: ognuno ha `layer` (memory/document/journal)
    e `text`. L'etichetta del layer resta perche' dice al modello DA DOVE viene
    l'informazione — una memoria personale e un documento non hanno lo stesso peso.

    CORREZIONE 2026-08-01: qui si filtra il rumore con lo STESSO `is_noise` del
    blocco statico. Prima era applicato solo in `_bullets`, cioe' al blocco che si
    calcola una volta per sessione, e non qui — dove serve di piu': questo testo
    entra in OGNI turno ed e' clippato a 2000 caratteri, quindi ogni riga di
    rumore non e' semplicemente inutile, ESPELLE un hit utile. Misurato su
    /v1/ask: 12 hit per query, uno dei quali sistematicamente un report di igiene.
    """
    if not hits:
        return ""
    righe = []
    for h in hits:
        if is_noise(h):
            continue
        t = (h.get("text") or "").strip()
        righe.append("- [%s] %s" % (h.get("layer") or "?", t))
    if not righe:
        return ""
    return _clip(RECALL_HEADER + "\n" + "\n".join(righe), budget)
