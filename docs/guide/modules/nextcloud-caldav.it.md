# Nextcloud, calendario e attività

English: [nextcloud-caldav.md](nextcloud-caldav.md)

Collega il tuo account Nextcloud. Ognuno collega il proprio account, quindi ERI usa solo
i file, il calendario e le attività di quella persona.

## Cosa ci fa ERI

- **File** (`nextcloud`): l'ingest (`mem0-ingest`, `_ingest_nextcloud_one`) importa i tuoi
  file Nextcloud nella memoria. ERI può anche caricare file su Nextcloud
  (`nextcloud_upload` in `brain-assist/assist/attachments.py`).
- **Note**: ERI Note funziona anche offline sulle tue note Nextcloud (`apps/brain-android/README.md`).
- **Calendario** (`caldav`): eventi di un calendario CalDAV, da 45 giorni indietro a 400
  giorni avanti. L'ingest li indicizza come sorgente `calendar`; brain-assist li legge e li
  modifica con `calendar_free`, `calendar_add`, `calendar_move` e `agenda_brief`.
- **Attività** (`tasks`): ERI Task e gli strumenti di ERI salvano i to-do come VTODO nei
  tuoi calendari CalDAV, oppure in Vikunja se lo scegli.

## Cosa ti serve

- L'indirizzo del tuo server Nextcloud.
- Una **password app** di Nextcloud, non la password di accesso. Aiuto del campo: Nextcloud →
  Sicurezza → password applicazione.
- Solo per Vikunja: l'URL del tuo Vikunja e un token API (permessi: task, progetti, etichette).

## Impostazione nella dashboard

1. Apri la dashboard e vai su **Impostazioni → I miei collegamenti**.
2. Scheda **Nextcloud**: compila **URL server** (per esempio `https://nextcloud.example.com`),
   **Utente**, **Password app**. **Cartella radice** vale `/` di default. Premi **Salva**.
3. Scheda **Calendario (CalDAV)**: su Nextcloud lascia vuoto **URL CalDAV**, così riusa le
   credenziali Nextcloud. **Giorni indietro** (predefinito 45) e **Giorni avanti** (predefinito
   400). Premi **Salva**.
4. Scheda **Attività (ERI Task)**: lascia **Archivio** vuoto per CalDAV. Per Vikunja imposta
   **Archivio** su `vikunja`, poi **URL Vikunja** e **Token API Vikunja**. **Lista predefinita**
   è dove finiscono le attività senza lista.

## Variabili d'ambiente (in alternativa)

Da `.env.example`, valgono per l'utente principale: `NEXTCLOUD_URL`, `NEXTCLOUD_USER`,
`NEXTCLOUD_PASSWORD`, `NEXTCLOUD_INGEST_PATH`. Calendario: `CALDAV_OWNER`, `CALDAV_DAYS_BACK`,
`CALDAV_DAYS_FORWARD`. Le attività non hanno un ripiego da ambiente, di proposito.

## Come provarlo

Per queste tre schede non c'è il pulsante **Prova**. Salva, poi chiedi a ERI la tua agenda:
usa `agenda_brief`.

## Limiti

- Le regole per cartella (`NC_USER_RULES`) valgono solo sugli account elencati in
  `NC_SHARED_ACCOUNTS`. Su un account personale ogni file appartiene al suo titolare.
- Come server CalDAV è verificato solo Nextcloud. Un URL che contiene `/dav/` viene usato così
  com'è; un altro URL è trattato come Nextcloud (`brain_core/connectors/caldav.py`).
- I metodi `list()` e `fetch()` del connettore Nextcloud non sono implementati: l'ingest è una
  funzione dedicata in `mem0-ingest`.
- Gli eventi ricorrenti vengono indicizzati solo dove cade un'occorrenza nella finestra.
