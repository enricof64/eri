## 11. Archivio delle notifiche — sezione «Notifiche» (2026-10-07, ramo `feat/notifiche-archivio`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Prima, una notifica viveva solo nel cassetto di Android: il briefing del mattino
o il resoconto di un lavoro sparivano appena scorsi via, e se nessun canale
consegnava non restava traccia. Ora **ogni** `notify()` (§7.1) archivia.

### 11.1 Archivio (`assist/inbox.py`)
- sqlite `NOTIFY_INBOX_STORE` (default `/data/notifications.sqlite`), una riga per
  notifica: `id, user_id, category, title, body` (**intero**, il push resta a 1000
  caratteri), `deep_link` (solo `brain://`), `source`, `created_at`, `status`
  (`pending` → `delivered` | `undelivered`), `channels` (esito per canale),
  `error`, `read_at`.
- Scritta **prima** di provare i canali: anche una notifica non consegnata (o un
  processo morto a metà) resta leggibile nell'app. Un archivio rotto non blocca la
  consegna (log `ARCHIVIO NOTIFICHE: scrittura fallita`).
- Ritenzione `NOTIFY_INBOX_RETENTION_DAYS` (default 90), pulizia al più una volta
  l'ora durante le scritture.
- `source`: `job:briefing`, `job:compleanni`, `push:<rotta>` (rotte Hermes e
  script), `delegate_task`, `calls`, `location`, `secretary`, `wa-bridge`,
  `mail-autoreply`; default `server` (o `payload.source`).
- Il payload UnifiedPush porta `notification_id` (§4.A, campo facoltativo).

### 11.2 API dell'app (sempre e solo le notifiche dell'utente del token)
| | |
|---|---|
| `GET /v1/app/notifications?unread=&category=&before=&limit=` | → `{results[{id, category, title, body, deep_link, source, created_at, status, channels, error, read, read_at}], next_before, unread}`; più recenti prima; `before` = `next_before` della pagina precedente (secondi epoch); `limit` 1–200 (50); categoria sconosciuta → 422 |
| `GET /v1/app/notifications/unread-count` | → `{unread}` |
| `POST /v1/app/notifications/{id}/read` | → `{notification, unread}` |
| `POST /v1/app/notifications/read-all` | → `{marked, unread: 0}` |
| `DELETE /v1/app/notifications/{id}` | → `{deleted, unread}` |

Notifica di un altro utente → **404** (non 403: non se ne conferma l'esistenza).

### 11.3 App
- Sezione **Notifiche** (sotto «Altro»; nel rail sui due schermi larghi;
  campanella nella barra in alto di Oggi/ERI sul telefono), badge delle non lette
  su campanella, «Altro», tessera e voce del rail.
- Elenco per giorno, icona e colore per categoria, testo intero espandibile, tocco
  → deep link + letta; scorrimento verso sinistra → elimina; «segna tutte come
  lette»; filtri (da leggere, categoria); trascina per aggiornare; «carica le
  precedenti».
- Push in arrivo → badge e sezione aperta si aggiornano. Tocco sulla notifica del
  cassetto → letta nell'archivio; se non ha deep link apre
  `brain://notifications/<id>` (testo intero).
- Offline: ultima pagina senza filtri (max 100) in cache per profilo, con avviso.

### 11.4 Date per il modello (`assist/dates.py`)
Gli strumenti che passano date al modello (casa/allarme, calendario, posizione,
posta) scrivono il giorno della settimana calcolato nel codice nel fuso
`ASSIST_TZ`: «domenica 4 ottobre alle 17:59», «oggi alle …», «ieri alle …»
(anno solo se diverso). Prima davano «04/10 17:59» e il modello inventava il
giorno («giovedì», era domenica). L'allarme dice «almeno da …»: `last_changed`
di Home Assistant si azzera a ogni riavvio di HA.

