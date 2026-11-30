## 10-bis. Posizione — strumento `location` (2026-10-07, ramo `feat/posizione`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

> Numerazione (2026-11-08): questa sezione era un secondo «§10», nato in parallelo
> con §10 «Chiamate». Rinominata §10-bis per togliere il doppione; i riferimenti
> alla posizione nel repo sono stati aggiornati.

Chiesto dal proprietario: «dove sono?», «dov'è Bob adesso?». Codice:
`assist/location.py` (consenso, credenziali, Dawarich, Photon, API) e
`assist/tools/location.py` (lo strumento).

### 10-bis.1 Strumento `location(person?, at?, day?)`
- `person`: vuoto / `io` / `me` = chi scrive; altrimenti user_id o nome di una
  **persona** del registro (`kind: human`). Gruppi e agenti non hanno posizione.
- Senza `at`/`day`: ultimo punto Dawarich (`/api/v1/points?order=desc&per_page=2`)
  → «Bob: ultima posizione 5 minuti fa (alle 14:32) — luogo. Precisione ~25 m ·
  batteria 64% (in carica) · in movimento, ~30 km/h». Il nome del luogo è quello
  di Dawarich (`geodata`); se il punto non è ancora geocodificato si chiede a
  Photon (`PHOTON_URL`, default `https://photon.komoot.io`, vuota = spento; cache 24 h).
  Velocità dal campo `velocity` (m/s), detta solo se il punto ha ≤ 15 min.
- **Età onesta**: «real time» = ultimo punto mandato dal telefono. Oltre 30 min
  il testo per il modello aggiunge «ATTENZIONE … non dire che è lì adesso».
- `at=HH:MM` (+ `day` opzionale): dov'era a quell'ora (ultimo punto non
  successivo, finestra −3 h/+30 min). `day=oggi|ieri|YYYY-MM-DD`: tappe del
  giorno (luogo/via + città, soste < 10 min fuse, max 10 righe).
- In `CANONICAL` (in coda) e in `COUPLE_TOOLS`; parole del router: «dove sono»,
  «dov'è», «posizione», «dove si trova»…

### 10-bis.2 Chi può chiedere cosa
| Ruolo | Sé stesso | Un'altra persona |
|---|---|---|
| app / `owner` / `partner` (DM) | sempre | solo col suo consenso |
| `couple_group` | il mittente (`channel.sender_user`, dalle identità del canale) | solo col consenso; mittente sconosciuto = **nessuno** (fuori da ogni pubblico) |
| conversazione condivisa (app) | chi scrive (`principal.speaker`) | come l'app |

Dal 2026-10-11 (audit multi-utente, finding 12) i controlli su un'altra persona
sono tre: **consenso** alla posizione attuale (`share_with`), **consenso a parte
per lo storico** (`share_history`: `at`, `day`, punti della mappa) e
**pubblico** (chi chiede dev'essere membro, nel registro, di un gruppo in
`share_with`; altrimenti `denied_audience`). Valgono anche per le rotte dell'app
`GET /v1/app/location/current|points?user_id=…` (prima `user_id=family` passava
senza consenso: ora un gruppo o un agente → 403 `location.not_personal`; un'altra
persona → 403 `location.denied_*`, lettura registrata e notificata come dal
tool) e il meteo dell'app non legge mai la posizione di un altro profilo.
| `secretary` | **mai** (non offerto; lo handler rifiuta comunque) | **mai** |
Il consenso vale anche per un token `all`/amministratore: nessuna eccezione.
Ordine dei controlli: segretario → persona → **consenso** → connettore →
Dawarich. Senza consenso non si rivela nemmeno se l'altra persona ha Dawarich.

### 10-bis.3 Consenso — `GET/PUT /v1/app/location/sharing`
- Per persona: `{share_with: ["family"] | [], share_history: bool, notify_on_lookup: bool}`,
  file `LOCATION_SHARING_STORE` (default `/data/location_sharing.json`).
- Default: **spento per tutti** (opt-in, dal 2026-10-11; prima era acceso per
  l'utente principale). `LOCATION_SHARE_DEFAULT_USERS` può accendere di default
  la sola posizione attuale per alcuni utenti; `share_history` è sempre una
  scelta esplicita e vale solo insieme a `share_with`. `notify_on_lookup` default `true`.
- `GET` → impostazione effettiva + `explicit`, `dawarich_connected`,
  `recent_lookups` (ultime 10 letture della MIA posizione: chi, quando, esito).
- `PUT {share_with?, share_history?, notify_on_lookup?, user_id?}`: solo per sé; `user_id` di un
  altro solo per l'amministratore (`is_admin` nel registro o token `all`) e la
  persona riceve una notifica («Alice ha attivato la condivisione…»). Profili
  di gruppo → 403. Valori diversi da `family` → 422.
- App: scheda «Condividi la mia posizione con la famiglia» nel foglio Profili
  (`LocationSharingCard`), con il secondo interruttore «Avvisami quando ERI
  mostra la mia posizione».

### 10-bis.4 Registro e notifica
- Ogni lettura della posizione di un **altro** (anche rifiutata) → riga JSONL in
  `LOCATION_LOOKUP_LOG` (default `/data/location_lookups.jsonl`) e riga di log
  `LOCATION_LOOKUP requester=… target=… outcome=shown|denied_consent|denied_history|denied_audience|no_connector|error:…`.
  **Mai coordinate né luoghi.**
- `outcome=shown` + `notify_on_lookup` → `notify(persona, «ERI ha mostrato la tua
  posizione ad Alice.», categoria message)`, al massimo una ogni 15 min per
  coppia chi-chiede/chi-è-cercato (le letture si registrano tutte).

### 10-bis.5 Credenziali
Account Dawarich **della persona**: connettore per-utente `dawarich` del
registro, letto da `GET /v1/internal/connections/dawarich` di mem0-api col token
di servizio (cache 60 s; campi `url`, `token`, `host`). Nessun ripiego sull'account
di un altro. Il token va in query a Dawarich: non compare mai negli errori.

### 10-bis.6 Messa in produzione / Bob
1. Deploy di brain-assist (immagine nuova); nessuna variabile obbligatoria.
   `/data` deve restare un volume (consenso e registro stanno lì).
2. **Bob collega Dawarich**: nell'app Dawarich (o `https://dawarich…` →
   Account) copia la propria **API key**; poi dashboard di ERI →
   Impostazioni → Connettori → Dawarich **col suo login** (URL istanza, API key,
   Host header se dietro proxy — gli stessi valori di Alice tranne la chiave).
   In alternativa l'amministratore:
   `PUT /v1/users/bob/services/dawarich` su mem0-api con
   `{"config": {"url": "…", "token": "<API key di Bob>", "host": "…"}}`.
   Il suo account Dawarich deve essere suo (non quello di Alice).
3. **Bob attiva il consenso**: app → Profili → «Condividi la mia posizione con
   la famiglia». Finché non lo fa, ERI risponde «Bob non condivide la posizione».
4. Verifica: `GET /v1/app/location/sharing` col token di Bob →
   `dawarich_connected: true`, `share_with: ["family"]`.

