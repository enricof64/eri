## 10. P7 «Chiamate» — scheda del chiamante e registrazioni → Brain (2026-10-07, ramo `feat/p7-chiamate`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Decisioni (requisiti del 06/10, linee guida §5.7): numero da PHONE_STATE +
READ_CALL_LOG, **non** CallScreeningService (ruolo unico, lo usa SpamBlocker);
l'app **non registra**: registra ShizuCallRecorder (GPL-3, nessun suo codice
qui), l'app carica i file di `/sdcard/CallRecording/` letti via SAF.

**Numeri.** E.164 per mostrarli, **ultime 9 cifre** (`key`) per abbinarli —
stessa chiave di `wa-analisi/corpus.py`. Normalizzazione identica su server
(`assist/calls.py`) e app (`shared/calls/PhoneNumbers.kt`): `+…`/`00…` hanno il
prefisso; 10 cifre con lo `0` = nazionale del paese di default
(`CALLS_DEFAULT_CC`, 33); 11–15 cifre senza `+` = prefisso già dentro; il resto
non ha E.164 (si abbina solo con la chiave).

**Nomi dei file** (ShizuCallRecorder): `AAAAMMGG_HHMMSS[.mmm][±HHMM]_{in|out}_<numero>.<ext>`,
es. `20260101_120000.000+0100_out_+33639980001.ogg` → `started_at`
`2026-01-01T12:00:00.000+01:00`, direzione, numero (vuoto = nascosto).

### 10.1 Scheda del chiamante (P7a)

| Metodo | Percorso | Note |
|---|---|---|
| GET | `/v1/app/caller/index?user_id=&refresh=` | indice per il telefono: `{user_id, generated_at, version, default_cc, entries:[{key, e164, contact_id, name, relation, birthday, excluded}]}`; cache 30 min (`CALLS_INDEX_TTL_S`). **503 `caller.index_unavailable`** finché mem0-api non ha `GET /v1/crm/phone-index` |
| GET | `/v1/app/caller?number=&user_id=` | `{number, e164, key, known, contact, candidates, hits}`. `contact`: relazione, TUTTE le note (senza HTML), attività, promemoria, compleanno (`birthday`, `birthday_in_days`, `age`), `open_tasks` (Vikunja, solo se il profilo vede i task; task che nominano il contatto), `last_talk` (`call` → ultima chiamata riassunta, altrimenti attività o nota più recente), `excluded`. Numero sconosciuto: `hits` = documenti (RAG, UNA ricerca col numero E.164, ~4,6 s) il cui testo contiene davvero le cifre |
| POST | `/v1/app/caller/contact` | `{number, first_name, last_name?, user_id?}` → contatto Monica col telefono; invalida l'indice |

`user_id` passa sempre da `principal.ensure()` (403 `scope.denied` fuori
scope, e mem0-api non viene nemmeno interpellato). Contatti esclusi: tag Monica
in `CALLS_EXCLUDE_TAGS` (default `chiamate-escluse,privato`) → `excluded:true`
nell'indice (l'app non carica) e sul server (non si trascrive, audio cancellato). Il server rilegge l'indice fresco prima di ogni chiamata (un tag messo da un minuto vale subito), e eri-pim rifiuta con `403 pim.never_record` ogni voce di cronologia che nasce da una chiamata (`call_note`, `call_transcript`) per una persona con uno di quei tag.

### 10.2 Registrazioni (P7b)

| Metodo | Percorso | Note |
|---|---|---|
| POST | `/v1/calls` | multipart: `file` + `filename`, `direction` (`in`/`out`), `number`, `timestamp` (ISO-8601), `duration_s?`; ciò che manca si ricava dal nome del file. **202** in coda; **200 `duplicate:true`** se lo stesso utente ha già caricato quel nome (idempotenza per nome file; un `failed` ricaricato torna in coda). 413 oltre `CALLS_MAX_BYTES` (150 MB) |
| GET | `/v1/calls?limit=&number=` | storico del principale (mai di altri), più recente prima |
| GET | `/v1/calls/{id}` | come sopra + `transcript` e `undo` |
| POST | `/v1/calls/{id}/undo` | toglie l'attività Monica e la voce di diario; `status:"undone"`, la trascrizione resta. 409 se non `done`; 502 `calls.undo_partial` se un pezzo non si cancella (si può riprovare) |
| DELETE | `/v1/calls/{id}` | cancella record, trascrizione e audio (Monica NON si tocca) |

Record: `{id, filename, direction, number, e164, started_at, duration_s, status,
error, contact_id, contact_name, summary, transcript_chars, audio_deleted,
saved:{monica_activity, journal}, undone, duplicate, deep_link}`; `status` ∈
`queued|processing|done|empty|excluded|failed|undone`. Le chiamate di un
utente sono visibili solo a lui (404 agli altri).

Elaborazione (coda sqlite `CALLS_STORE` in `/data`, un lavoro per volta,
ripresa dopo un riavvio): contatto per chiave → **STT** `eri-orecchie`
senza lingua forzata (IT o FR), a pezzi WAV 16 kHz da `CALLS_CHUNK_S` (300 s)
se l'audio è più lungo (PyAV; senza PyAV il file va intero) → audio
**cancellato** (`CALLS_KEEP_AUDIO=1` per tenerlo) → **riassunto** `eri-nothink`
(`CALLS_MODEL`) in JSON validato: `{summary, topics, commitments:[{who:"io"|"altro"|"", what, due}],
dates:[{date, what}], amounts:[{amount, what}], follow_ups, tasks:[{title, due}]}`
(2 tentativi, poi riassunto di ripiego `error:"summary_fallback"`) → attività
Monica sul contatto (`CALLS_MONICA=0` per spegnerla) + voce di diario
(tag `chiamata`) → `notify()` «Chiamata con X salvata in Monica», deep link
`brain://calls/{id}` (l'app ci aggiunge «Annulla»). I `tasks` sono **proposte**:
l'app li crea solo al tocco, con `POST /v1/app/tasks`. Un errore prima della
trascrizione rimette in coda (fino a `CALLS_MAX_ATTEMPTS`=3, attesa 5 min ×
tentativo), poi `failed` + notifica.

mem0-api (aggiunte): `GET /v1/crm/phone-index` (Monica `with=contactfields`,
una richiesta per 100 contatti), `DELETE /v1/crm/notes/{id}`,
`DELETE /v1/crm/activities/{id}`.

Legale (Francia, art. 226-1 c.p.): registrare richiede il consenso
dell'interlocutore; uso personale. L'app lo mostra una volta prima di attivare
l'importazione.
---

