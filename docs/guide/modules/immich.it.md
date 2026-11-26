# Immich (metadati delle foto)

English: [immich.md](immich.md)

ERI legge i **metadati** delle tue foto Immich, giorno per giorno. Le foto in sé non vengono indicizzate.

## Cosa ci fa ERI

- L'ingest (`ingest_immich` in `mem0-ingest/ingest_core/sources/immich.py`) chiede a Immich le foto scattate negli ultimi
  *Giorni da importare* giorni (`POST /api/search/metadata`, con `x-api-key`). Scrive un documento per
  giorno, `immich-AAAA-MM-GG`, con luoghi, persone e didascalie.
- L'app mostra le miniature passando da un proxy sul server (`GET /v1/app/photos/thumb/{asset_id}`,
  SPEC). La chiave API resta sul server.

## Cosa ti serve

- L'indirizzo della tua istanza Immich.
- Una **API key** da Immich → Account → API Keys (lo dice anche l'aiuto del campo).
- Il repository non elenca i permessi che la chiave deve avere ancora. Dai alla chiave
  il permesso più stretto che consente la ricerca dei metadati, poi controlla con una prova.

## Impostazione nella dashboard

1. Vai su **Impostazioni → I miei collegamenti** e apri la scheda **Immich**.
2. **URL istanza**: l'indirizzo della tua istanza, per esempio `https://immich.example.com`.
3. **API key**: incolla la chiave. Dopo il salvataggio si vede mascherata (solo le prime 4 lettere, se è lunga 12 o più).
4. **Giorni da importare**: predefinito 45. Premi **Salva**.

## Variabili d'ambiente (in alternativa)

Da `.env.example`, per l'utente principale: `IMMICH_URL`, `IMMICH_API_KEY`, `IMMICH_DAYS` (finestra in giorni).
`IMMICH_OWNER` indica a chi appartengono quelle credenziali.

## Come provarlo

La scheda Immich non ha il pulsante **Prova**. Dopo la prossima esecuzione dell'ingest, controlla il log:
un URL o una chiave sbagliati compaiono come `Immich search page <n>: HTTP <codice>` (avviso in `mem0-ingest`).

## Limiti

- Solo metadati: i file delle foto non vengono indicizzati.
- Si scandiscono solo gli ultimi *Giorni da importare* giorni. I giorni più vecchi non vengono importati.
- Un documento per giorno, non uno per foto.
- I risultati arrivano a pagine da 1000 elementi. L'ingest se ne occupa.
- I metodi `list()` e `fetch()` del connettore non sono implementati: il lavoro lo fa `ingest_immich`.
