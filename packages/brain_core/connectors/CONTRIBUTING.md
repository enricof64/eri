# Aggiungere un connettore

Un connettore è **un solo file** in questa cartella. Nessun elenco da
aggiornare, nessun compose da toccare, nessun file della UI da modificare: il
registry scopre da solo i moduli fratelli e indicizza le sottoclassi di
`Connector`. Una pull request che aggiunge un servizio è un file nuovo più, se
serve, un test.

```
packages/brain_core/connectors/
├── base.py            Connector, DocRef, Document, Connection, field()
├── registry.py        scoperta automatica + catalog/validate/mask/…
├── nextcloud.py       ┐
├── paperless.py       ├─ un file per servizio esterno
├── …                  ┘
├── test_registry.py   test offline (niente rete, niente database)
└── CONTRIBUTING.md    questo file
```

## In tre passi

1. Copia il modello qui sotto in `<servizio>.py`.
2. Compila i metadati e implementa `list()`, `fetch()`, e `owner()` se il
   servizio è condiviso.
3. Esegui i test:
   ```bash
   python3 packages/brain_core/connectors/test_registry.py
   ```

Il connettore compare nelle impostazioni al riavvio del servizio. Non serve una
migrazione: le credenziali sono righe con la chiave del connettore.

## Esempio completo e commentato

```python
"""Readeck — articoli salvati per la lettura differita."""

import hashlib

import httpx

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Readeck(Connector):
    # ── identità ────────────────────────────────────────────────────────────
    # `key` finisce nel database e negli URL dell'API: sceglila una volta e non
    # cambiarla più. Minuscola, senza spazi. Il nome del file può differire
    # (hermes_push.py → chiave "hermes-push"): comanda `key`.
    key = "readeck"
    label = "Readeck"           # come appare nelle impostazioni
    icon = "🔖"                  # un carattere, non un'immagine: niente asset
    category = "note"           # raggruppa le schede nella UI
    summary = "Articoli salvati e loro contenuto testuale."
    docs = "https://readeck.org/"        # link al servizio, opzionale
    order = 130                 # posizione nel catalogo; omettila e finisci in fondo

    # per_user  = ognuno ha il proprio account, e possiede ciò che importa
    # shared    = un'istanza per tutti, e l'attribuzione avviene per regola
    scope = SCOPE_PER_USER

    # ── configurazione ──────────────────────────────────────────────────────
    # L'ordine dei campi è l'ordine del form. Tipi: text · url · secret · int · bool.
    # `secret` non torna mai in chiaro dall'API: viene mascherato in lettura.
    # Metti `required=True` solo su ciò senza cui il connettore non può girare:
    # è quello che lo fa apparire «incompleto» all'utente.
    fields = [
        field("url", "URL istanza", "url", required=True,
              placeholder="http://readeck:8000"),
        field("token", "API token", "secret", required=True,
              help="Readeck → Profilo → Token API."),
        field("days", "Giorni da importare", "int", default="90"),
    ]

    # Mappa campo → variabile d'ambiente storica. Serve solo a chi migra da una
    # configurazione via compose: il registry vince, l'ambiente è il ripiego.
    # Un connettore nuovo può lasciarla vuota.
    env = {"url": "READECK_URL", "token": "READECK_TOKEN"}

    # Chi legge questo connettore. Puramente informativo (documenta il catalogo).
    consumers = ["mem0-ingest"]

    # Solo se la sorgente registrata differisce dalla chiave, come `caldav` che
    # scrive `calendar`. Nel dubbio, non metterlo.
    # source = "readeck"

    # ── esecuzione ──────────────────────────────────────────────────────────
    async def list(self, conn: Connection) -> list:
        """Cosa esiste alla sorgente, nel modo più economico possibile.

        Regole che pagano:
        - `ref_id` STABILE fra un giro e l'altro: diventa il doc_id nel RAG, e
          un id che cambia produce duplicati invece di aggiornamenti.
        - riempi `version` con qualunque cosa la sorgente offra per accorgersi
          di un cambiamento senza scaricare (ETag, updated_at, hash). È ciò che
          rende il ciclo incrementale: senza, si riscarica tutto ogni volta.
        - `source_date` è la data DEL DOCUMENTO, non di oggi. Il distillatore la
          usa per `valid_from`: senza, un contratto del 2019 risulta valido da
          oggi.
        - una chiamata paginata, non una per elemento.
        """
        days = conn.int_("days", 90)      # int_ non esplode su un valore sporco
        async with httpx.AsyncClient(
                base_url=conn.get("url"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            r = await c.get("/api/bookmarks", params={"limit": 500})
            r.raise_for_status()
            return [DocRef(ref_id=f"readeck-{b['id']}",
                           title=b.get("title") or b["id"],
                           version=b.get("updated") or "",
                           source_date=(b.get("created") or "")[:10],
                           url=b.get("url") or "")
                    for b in r.json().get("items", [])]

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """Il contenuto di UN riferimento. È l'unico passo caro, e viene chiamato
        solo per ciò che è davvero cambiato.

        Restituire `text=""` è legittimo — una nota vuota, un'immagine senza
        testo — e significa «niente da indicizzare»: la pipeline registra
        comunque la versione, così il file non viene riscaricato al giro dopo.
        """
        async with httpx.AsyncClient(
                base_url=conn.get("url"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            r = await c.get(f"/api/bookmarks/{ref.ref_id.removeprefix('readeck-')}/article")
            r.raise_for_status()
            text = r.text.strip()
        return Document(ref_id=ref.ref_id, title=ref.title, text=text,
                        file_type="text", source_date=ref.source_date,
                        content_hash=hashlib.md5(text.encode()).hexdigest(),
                        metadata={"url": ref.url})

    # `owner()` va sovrascritto SOLO nei connettori shared, per applicare la
    # regola di instradamento (cartella, tag, workspace, taccuino). In un
    # connettore per-utente il default è già giusto: chi possiede le credenziali
    # possiede i documenti.
```

## Cosa NON va nel connettore

La tentazione è di scriverci dentro tutto il ciclo, come faceva `ingest.py`. Il
motivo per cui questa cartella esiste è che quella pipeline sia scritta una
volta sola. Restano **fuori** dal connettore:

- finestra incrementale e `full scan` periodico;
- confronto con l'indice esistente e salto di ciò che non è cambiato;
- rilevamento degli obsoleti e cancellazione;
- specchio markdown, accodamento al RAG, auto-tag, distillazione in memorie;
- retry, logging, cache delle connessioni.

Il connettore risponde a tre domande — *cosa c'è*, *cos'è*, *di chi è* — e a
nient'altro.

## Condivisione fra utenti

Una connessione ha un proprietario e una lista `shared_with`: un Nextcloud di
famiglia si configura una volta e si condivide, invece di far incollare la
stessa password a tutti. Usa `conn.readers` (proprietario per primo, minuscoli,
deduplicati) quando devi sapere chi può leggere; `conn.owner` resta il
proprietario di ciò che viene importato.

## Regole della casa

- **Nessuna dipendenza nuova.** Libreria standard più `httpx`, che c'è già.
  Un SDK ufficiale in più per un connettore è un aggiornamento in più che può
  rompere l'intero ingest.
- **Commenti in italiano, docstring in inglese.**
- Commenta il *perché*, non il *cosa*. Le trappole vinte a caro prezzo — un
  parametro che l'API omette se non lo chiedi, un `Depth: infinity` che i server
  WebDAV troncano — vanno scritte accanto al codice che le evita, altrimenti
  qualcuno le «semplificherà» via.
- **Niente segreti nei log**, e niente `print`.
- **Nessun import dai servizi.** Questa è una libreria: se ti serve qualcosa da
  `server.py` o `ingest.py`, va spostato in `brain_core`, non importato.
- I test devono girare **senza rete e senza database**. Se il tuo connettore
  merita un test suo, chiamalo `test_<servizio>.py` e passa risposte finte.
