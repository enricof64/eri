## 3. Fasi e criteri di accettazione (misurati, non dichiarati)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

| Fase | Server | App | Fatto quando |
|---|---|---|---|
| **P0** | REST `/v1/assist` testo + strumenti server, `/v1/me`, `/v1/app/*` base | progetto KMP che compila in CI, login con token, schermata Oggi | `curl` → risposta corretta **< 3 s** al primo turno usando la memoria; APK installabile che mostra "Oggi" del profilo |
| **P1** | WebSocket, STT, TTS a frasi in streaming, `cancel` | overlay Assist (tasto laterale), VAD, conversazione continua, barge-in | primo audio **< 3 s** senza uscire dall'app corrente |
| **P2** | proxy `device_action`, audit | Device Agent + conferme | "timer di 3 minuti" < 1,5 s; "manda a Bob che arrivo" → conferma → SMS |
| **P3** | visione | testo schermo + screenshot opt-in, foto, lista app escluse | "di cosa parla questa pagina?" funziona; app escluse bloccate |
| **P4** | `/v1/app/offline-pack` | modello locale scaricabile (LiteRT-LM Gemma E2B/E4B), router locale, Brain in tasca offline | comandi semplici < 1 s in modalità aereo; domande sul Brain in cache offline |
| **P5** | delega in background, WhatsApp | app Brain completa (memorie, diario, task, contatti, mappa, documenti), multi-profilo | — |
| **P9** | **brain-assist unico harness**: `/v1/chat/completions` OpenAI-compatibile (LiteLLM `eri`, dashboard, OWI), canale WhatsApp con sidecar `wa-bridge`, `notify` + `/v1/internal/push/{rotta}` compatibile coi webhook di Hermes, job da cron host + `hc-run`, strumento `stato_server` sul broker `hermes-ops`, riassunto e distillazione con `fact_key` a fine sessione; poi dismissione di Hermes | — (usa le notifiche e i profili esistenti) | ogni consumatore di Hermes spostato e provato con una richiesta vera; WhatsApp stabile 14 giorni con allarme sul silenzio provato; Hermes spento senza chiamate rifiutate nei 7 giorni dopo |

Regola del progetto: **"compila" non significa "funziona"**. Ogni fase si
chiude solo con una prova eseguita (curl, test, emulatore o telefono) e i
numeri annotati nel registro di avanzamento.

### 3.1 P9 — brain-assist unico harness (progetto, 2026-10-06)

> **Superato dai fatti (2026-10-08, §14):** P9 è chiusa, `brain-assist` è
> l'unico harness e Hermes **non** è più un componente dello stack: è
> un'integrazione facoltativa per chi lo usa già (`integrations/hermes/`). Le
> righe qui sotto che parlano di «consumatori di Hermes» o di «formato di
> Hermes» descrivono la migrazione, non un servizio da installare.
Documento completo (inventario di Hermes, progetto, piano, rischi):
le note di progetto P9 (private, fuori dal repo: contengono
percorsi e dettagli della macchina). Punti di contratto che toccano questo file:
- **Canale OpenAI**: `GET /v1/models` (`eri`, `eri-high`), `POST /v1/chat/completions`
  (SSE `chat.completion.chunk`; keep-alive con commenti SSE durante gli strumenti;
  cronologia presa dal client; un `system` del client va nel messaggio utente,
  **mai** nel prompt di sistema; `tools` del client ignorati). Auth `sbmcp_*`,
  un token per consumatore (`litellm-eri`, `dashboard-eri`).
- **Identità di canale** = un token `sbmcp_*` dedicato (WhatsApp DM Alice, DM
  Bob, gruppo di famiglia solo con menzione); mittente ignoto → scartato e
  contato, mai un ripiego.
- **Notifiche server**: `notify(user_id, payload)` su UnifiedPush e/o WhatsApp
  con esito `delivered`; `POST /v1/internal/push/{rotta}` accetta il formato dei
  webhook di Hermes (`{"message"}`, `X-Hub-Signature-256`) e risponde 200 solo se
  ha consegnato.
- **Job**: `POST /v1/internal/jobs/{nome}` (§7.4, `assist/internal.py`; il
  progetto diceva `/v1/jobs/run/{job}`, mai implementato) chiamato da cron dell'host con `hc-run`;
  al massimo una chiamata LLM **senza strumenti** per job.
- **Ops**: strumento unico `stato_server(verbo, argomento?)`, enum dei soli verbi
  di lettura del broker `hermes-ops`, via SSH forced command con chiave dedicata;
  niente shell; solo per i token abilitati.
- **Cache**: insieme di strumenti fisso per profilo e canale, nuovi strumenti in
  coda a `CANONICAL`; lo stile del canale va nel blocco di contesto del turno.

---

