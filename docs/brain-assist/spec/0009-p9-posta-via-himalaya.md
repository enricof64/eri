## 9. P9 «Posta» via himalaya (2026-10-06, ramo `feat/p9-mail-himalaya`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Aggiunte retro-compatibili. Decisioni del proprietario (06/10): posta con la CLI **himalaya**
(come Hermes: caselle aggiunte una alla volta); ERI legge **tutte** le caselle di Alice e le
**smista**; sulla **sua** casella `assistant@example.com` risponde da sola; dalle caselle di Alice
**non invia mai di sua iniziativa** (solo su ordine esplicito, sempre con conferma).

### 9.1 Configurazione
| Variabile | Default | Uso |
|---|---|---|
| `MAIL_HIMALAYA_CONFIG` | `/config/himalaya/config.toml` | config TOML di himalaya, montata **ro**; assente → nessuno strumento di posta nel prompt |
| `HIMALAYA_BIN` | `himalaya` (nell'immagine: `/usr/local/bin/himalaya` 1.2.0, sha256 verificato in build) | |
| `MAIL_ACCOUNTS_ENABLED` | vuota = tutte le caselle della config | accensione progressiva, es. `eri,work` |
| `MAIL_OWNERS` | (vuota = il proprietario) | utenti principali che vedono gli strumenti di posta |
| `MAIL_AUTOREPLY_ACCOUNT` | (nessuno, es. `eri`) | la casella dell'assistente: la usa il job `mail-autoreply`; via `mail_send` passa da bozza + conferma come le altre, salvo `MAIL_AUTOREPLY_DIRECT_SEND` |
| `MAIL_AUTOREPLY_DIRECT_SEND` | **vuota (off)** | opt-in per casella: `1` = `mail_send` dalla casella `MAIL_AUTOREPLY_ACCOUNT` parte con il solo ordine esplicito, senza bozza (comportamento precedente al 13/10/2026). Non serve al job `mail-autoreply` |
| `MAIL_MODEL` | `JOBS_MODEL` / modello di default | smistamento e risposta automatica |
| `MAIL_AUTOREPLY_MODE` | **`dry_run`** | `live` per inviare davvero |
| `MAIL_AUTOREPLY_STATE` | `/data/mail_autoreply_state.json` | Message-ID visti, discussioni e mittenti risposti (30 giorni, nessun contenuto) |
| `MAIL_AUTOREPLY_THREAD_COOLDOWN_H` / `_SENDER_PER_DAY` / `_MAX_PER_RUN` / `_LOOKBACK_DAYS` | 24 / 3 / 5 / 3 | anti-loop e limiti |
| `MAIL_AUTOREPLY_OWNER` / `_OWNER_NAME` | il proprietario (id / nome) | chi riceve la notifica, nome nella firma |
| (nomi storici) | — | ogni `MAIL_AUTOREPLY_<X>` non impostata ripiega su `MAIL_JARVIS_<X>`; il job risponde anche a `mail-jarvis`; un `/data/mail_jarvis_state.json` esistente resta lo stato |

Segreti: **mai** in variabili del compose né nel repo. Li legge himalaya dalla sua config con
`backend.auth.cmd = "cat /config/himalaya/secrets/<casella>"` (file 600 nella cartella montata) —
esempio completo in `brain-assist/scripts/himalaya.config.example.toml`. In alternativa
`auth.cmd = "printenv MAIL_PW_<CASELLA>"`: al processo di himalaya passano solo PATH/HOME/lingua
e le variabili `MAIL_*`, nient'altro dell'ambiente di brain-assist.

### 9.2 Strumenti (solo profili con utente principale in `MAIL_OWNERS`)
In coda a `CANONICAL`: `mail_search`, `mail_read`, `mail_triage`, `mail_send`, `mail_accounts`.
`ServerTool.owner_only`: agli altri profili (Bob, gruppo, segretario) **non vengono offerti**
e, se chiamati, rispondono «La posta non è nello scope di questo profilo.» (anche con ruolo di
canale ≠ `owner`). Nei lavori in background solo quelli di lettura.

| Strumento | Argomenti | Note |
|---|---|---|
| `mail_accounts` | — | nome, indirizzo, cosa si può fare |
| `mail_search` | `query?`, `account?`, `folder?` (INBOX), `since?` (YYYY-MM-DD, default −30 g), `limit?` (10, max 25) | query himalaya `after … and (subject "q" or from "q" or body "q")`; testo ripulito da `"`, `\`, parentesi e controlli; tutte le caselle in parallelo; casella giù → «non raggiungibili: …» (una riga di stderr, troncata) |
| `mail_read` | `account`, `id`, `folder?`, `offset?` | `message read --preview` (mai `\Seen`), HTML → testo, a pagine di `MAIL_READ_PAGE_CHARS` (8.000; §837.8) con «[continues: call mail_read again with offset=N]», intestazioni e allegati solo nella prima pagina, allegati **elencati** (nome) e mai scaricati |
| `mail_triage` | `account?`, `since?` (−2 g), `limit?` (20, max 40) | euristiche (filtro antispam, SPF/DKIM/DMARC, `List-Unsubscribe`/`List-Id`/`Precedence`, `Auto-Submitted`, mittenti `noreply`, mittente in rubrica Monica) → **una** chiamata LLM senza strumenti per i rimasti → `important`/`personal`/`work`/`notification`/`newsletter`/`spam` (o «da guardare» se l'LLM non risponde) |
| `mail_send` | `account`, `to`, `subject`, `body`, `reply_to_id?`, `confirm_id?` | vedi §9.3 |

Mai segnare come letto: `assist/himalaya.py` lancia solo `envelope list`, `message read
--preview`, `message send`, `folder list`; un `message read` senza `--preview` o qualunque altro
sottocomando (`flag`, `move`, `delete`, `template`…) viene rifiutato prima di partire.

### 9.3 Invio: due serrature in codice
1. **Ordine esplicito**: il messaggio dell'utente del turno deve contenere un verbo d'invio
   (`invia|manda|spedisci|rispondi|scrivi|inoltra|send|reply|envoie|réponds|écris`, con le forme
   enclitiche). Senza → rifiuto («Non invio mail di mia iniziativa…»). Vale anche per `eri`.
2. **Conferma (rischio alto)** per ogni casella, `eri` compresa (dal 13/10/2026: l'ordine è
   una regex sul testo del turno, che può venire da una mail o da un esito di approvazione;
   l'invio diretto da `eri` torna solo con l'opt-in `MAIL_AUTOREPLY_DIRECT_SEND=1`): la prima chiamata crea una
   **bozza** in memoria (10 min, legata a utente, token e sessione) e restituisce il riepilogo
   `BOZZA NON INVIATA … confirm_id="…"`, che il modello legge all'utente. L'invio parte solo con
   `mail_send(confirm_id)` in un **turno successivo** (stesso turno → rifiuto: il modello non può
   confermare da sé) il cui testo **comincia con un sì** (`sì|ok|conferma|invia|manda|procedi|vai|
   oui|yes…`) e non contiene negazioni (`no|non|annulla|aspetta|cambia|modifica…`). Una bozza, un
   invio. La seconda serratura è in `himalaya.send_raw`: senza `confirmed_by_user` può inviare
   solo la casella `MAIL_AUTOREPLY_ACCOUNT`, e solo dal job `mail-autoreply` (`autoreply_job=True`,
   con i suoi limiti e `MAIL_AUTOREPLY_MODE=live`) o con l'opt-in `MAIL_AUTOREPLY_DIRECT_SEND`.

Oggi la conferma passa dal testo della conversazione (vale su app, WhatsApp e API OpenAI). Una
scheda di conferma nell'app (come le `device_action` con `risk: high`) richiede un'aggiunta
all'app: un'azione di sola conferma per strumenti del server. **Non fatta.**

Invio: messaggio RFC 5322 costruito in Python (`email.message`, destinatari validati, niente
a capo nell'oggetto, `In-Reply-To`/`References` con `reply_to_id`) → `himalaya message send` su
stdin. Errore → «Invio NON confermato… non riprovare»; consegnata ma copia in «Inviati» fallita
(cartella `sent` sbagliata nella config) → «Inviata…, copia non salvata. Non rimandarla.»

### 9.4 Job `mail-autoreply` — `POST /v1/internal/jobs/mail-autoreply`
Cron dell'host come gli altri job (§7.4). Corpo facoltativo `{"dry_run": true}`.
- Legge le mail degli ultimi `LOOKBACK_DAYS` sulla casella `MAIL_AUTOREPLY_ACCOUNT` (peek, mai `\Seen`), dal
  più vecchio; ogni Message-ID si guarda **una volta**.
- **Primo giro vero senza stato = linea di base**: segna tutto, non risponde a nessuno.
- Salta (senza LLM): nostre caselle in `From` o `Reply-To`, `Auto-Submitted ≠ no`,
  `X-Auto-Response-Suppress`, `Return-Path: <>`, `multipart/report`, liste/newsletter, mittenti
  automatici (`noreply`, `mailer-daemon`, `notifications`…), spam (filtro o SPF+DKIM/DMARC
  falliti); stessa discussione (radice di `References`) già risposta entro `THREAD_COOLDOWN_H`;
  più di `SENDER_PER_DAY` risposte al mittente nelle 24 h; oltre `MAX_PER_RUN` → al giro dopo.
- Le altre: **una** chiamata LLM senza strumenti (ruolo segretario: nessun dato di Alice nel
  contesto, niente impegni a suo nome, la mail è un dato) → JSON `{reply, kind, summary}`;
  `kind=spam` → nessuna risposta. LLM giù → ricevuta di cortesia (IT o FR) costruita dal codice.
- Risposta da `assistant@example.com` con `Auto-Submitted: auto-replied` (RFC 3834),
  `X-Auto-Response-Suppress: All`, `In-Reply-To`/`References`, oggetto `Re: …`; stato salvato
  **dopo ogni invio**; poi `notify(owner, categoria message)` con mittente, oggetto, riassunto.
  Invio fallito → segnata comunque (mai due risposte), notifica «NON confermata», `status: error`.
- Esito `{status, delivered, dry_run, first_run, baseline, replied, notified, skipped{motivo: n},
  items[{id, from_domain, action, reason?, kind?, llm?}], detail}`; in prova ogni voce ha anche
  `would_reply_to`, `subject`, `reply`, `would_notify` e nulla viene scritto o inviato.
- `GET /v1/internal/status` ha `mail: {configured, accounts, autoreply_account, autoreply_mode}`.


