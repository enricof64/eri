## 14. P9 «Memoria di fine conversazione» (2026-10-07, ramo `feat/p9-memoria-fine`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Porta in brain-assist la distillazione del memory provider di Hermes: **un canale,
una via di scrittura**. Codice: `assist/memory_end.py`.

> Nota (2026-11-08): dal 2026-10-08 Hermes è spento e `brain-assist` è l'unico
> harness; i riferimenti a Hermes qui sotto descrivono il passaggio. Per chi usa
> ancora Hermes c'è l'add-on facoltativo `integrations/hermes/`.

- **Trascrizione**: dal §16 è la **cronologia delle conversazioni** (un solo
  archivio). Qui resta solo la contabilità dell'«episodio» da distillare
  (`memory_episodes`: conversazione, `seq` del primo e dell'ultimo messaggio,
  stato); i messaggi si leggono dalla cronologia al momento dell'elaborazione.
  Al modello di estrazione arrivano testo utente, risposta finale, **nomi**
  degli strumenti e fatti passati a `remember`: mai risultati degli strumenti,
  mai immagini (solo l'etichetta), mai corpi di mail (turno con `mail_*` →
  risposta non passata); tutto troncato (1200 car./messaggio, ultimi 40 turni).
  Quanto a lungo resta la trascrizione lo decide la ritenzione della
  cronologia; cancellare una conversazione cancella anche il suo episodio in
  attesa. Una conversazione ripresa dopo l'elaborazione apre un episodio nuovo.
  `MEMORY_END_STORE` non esiste più (il vecchio file si può cancellare).
- **Fine conversazione**: inattività `MEMORY_END_SESSION_IDLE_S` (default 1200 s;
  WhatsApp `MEMORY_END_SESSION_IDLE_WA_S`, default uguale), oppure
  `POST /v1/assist/end` / WS `end_session` («Nuova conversazione» nell'app).
  Sweeper nel processo ogni `MEMORY_END_SESSION_SWEEP_S` (60 s), una
  conversazione alla volta; riavvio: le `processing` tornano `pending`.
  Errore → ritenta, dopo `MEMORY_END_SESSION_MAX_ATTEMPTS` (3) si arrende.
- **Sostanza**: almeno 2 turni utente non banali (un turno che usa solo
  `home_control/home_state/weather/camera_look` o strumenti del telefono non di
  calendario è banale), oppure un'azione `remember/journal_note/task_add/
  task_update/calendar_list/delegate_task` o del calendario sul telefono.
- **Chi**: `user_id` = utente principale del token (owner → alice, partner →
  bob, gruppo di coppia → family). Il **segretario non registra nulla**
  (le sue tracce restano i messaggi di `leave_message`); utenti `agent` o fuori
  registro saltati.
- **Estrazione**: UNA chiamata `MEMORY_END_SESSION_MODEL` (default
  `eri-nothink`, `MEMORY_END_SESSION_MAX_TOKENS` 1500) → JSON
  `{summary, facts:[{text, fact_key|null, category}], people[]}`; il prompt
  riceve le `fact_key` già in uso (`GET /v1/memories/fact-keys`) e i fatti già
  salvati con `remember` («non ripeterli»). Al massimo
  `MEMORY_END_SESSION_MAX_FACTS` (6) fatti.
- **Doppioni**: scartato il fatto simile (difflib ≥ `MEMORY_END_SESSION_DEDUP_TEXT`
  0,85) a uno salvato con `remember` o ai primi 3 risultati di
  `/v1/memories/search/`, o con `score ≥ MEMORY_END_SESSION_DEDUP_SCORE` (0,9) e la
  stessa `fact_key`. Il solo punteggio non basta: la ricerca è ibrida e una
  memoria identica può dare 0,51 (misurato).
- **Scritture** (forma identica al plugin di Hermes, così la supersessione per
  `fact_key` funziona): `POST /v1/memories/` `{messages:[{role:user, content}],
  user_id, infer:false, category, tags:[brain-assist, fine-conversazione],
  metadata:{source_ui:<canale>, fact_key?}}`; `POST /v1/journal/`
  `{text: riassunto + "Persone: …", user_id, date, source_ui:<canale>,
  tags:[assist-chat, <canale>, digest]}`. Canale = `app` | `whatsapp` | `api`.
  Il tag `digest` (disattivabile con `MEMORY_END_SESSION_SKIP_CONSOLIDATION=0`)
  tiene la voce fuori dalla consolidazione delle 03:00, che altrimenti
  ri-estrarrebbe gli stessi fatti senza `fact_key`.
- **Interruttori**: `MEMORY_END_SESSION=on|off` (default on);
  `MEMORY_END_SESSION_MODE=dry_run|live` (default **dry_run**: tutto tranne le
  scritture, log `DRY-RUN memoria …` / `DRY-RUN journal …`). Contatori e ultimi
  esiti in `GET /v1/internal/status` → `memory_end`.
- **Passaggio a `live`** nello stesso momento in cui si spengono, in Hermes,
  `memory.provider: second-brain` e i due cron di sincronizzazione
  (`hermes-brain-sync.py`, `hermes-conversations.py`). I due script sono stati
  rimossi dal repository il 2026-10-13 (old PR 182): erano legati a un'installazione
  precisa e il plugin ne copre la funzione. Il **plugin** invece resta, come
  add-on facoltativo per chi usa Hermes: `integrations/hermes/` (README lì).
  Non duplica questo canale: è un'alternativa per un host diverso, e
  un'istanza che usa brain-assist non ha bisogno di attivarlo.

---

