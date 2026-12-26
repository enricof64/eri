# Conversational setup: the installer ships a local model, the rest is configured by talking to it

- Status: **proposed**; 2026-11-17. **Updated 2026-12-03 (§9-§18): the «secret card» pattern supersedes the chat-text capture of §2.3, §3.2-§3.4 and open question 3. Read §9 first.** Owner approved implementation on 2026-12-03 (§17).
- Scope: a new way to set an install up. `install.sh` does the base stack and the local model
  and nothing else; everything the person would otherwise hunt for in Settings is done in a
  special chat, inside Settings, that saves nothing. It is grounded in the code on `main`
  (`f120d2c9`) and, for §7 only, on the *file names* seen in the local work tree of `feat/google-calendar-connect`
  (contents not reviewed; the branch is not on `origin` yet: re-check when it is pushed).
- Not in scope: any code; changes to the owner's data; the credential hand-off of passwords for
  *websites* (`2026-11-16-credential-handoff.md`, parked). This doc is about API keys and tokens
  of services the install talks to.
- Names are generic (`owner`, `household member`); key formats are described in words or
  truncated, never as full strings.

---

## Riepilogo in italiano

**Idea del proprietario.** L'installer scarica e configura soltanto il modello locale. In
Impostazioni c'è una **chat di configurazione** con quel modello, che **non salva nessuna
trascrizione**: la persona scrive «collega il calendario», «ecco la chiave di Anthropic», e il
modello, che conosce tutte le istruzioni, fa il lavoro. Non si cercano più le pagine.

**Decisione chiave (aggiornata 2026-12-03, §9-§18).** Nessun segreto passa mai dal
modello, **per costruzione e non per riconoscimento**: quando serve una chiave il modello
chiama `request_connector_setup` e il client disegna una **scheda nativa** con campi
mascherati generata dai campi del connettore; la persona incolla la chiave e preme Salva, e il
client la invia **direttamente all'endpoint cifrato** (mai nel ciclo dell'agente). Al modello
torna solo un esito pulito («paperless: collegato, 412 documenti»). Questo funziona uguale con
modelli locali e cloud, quindi **il vincolo «solo modello locale» (§2.3) cade** e non serve
più una chat effimera per proteggere i segreti. Lo schema vecchio (rilevatore + gettone
`{secret:1}`, §3.2-§3.4) resta solo come **rete di sicurezza** per chi incolla una chiave in
una chat normale (§3.6). Nuove fasi, test del canarino e domande aperte: §9-§18.

**Cosa cambia per l'installer (§1).** Oggi `install.sh` **non scarica nessun modello**: chiede un
endpoint compatibile OpenAI. Serve quindi un profilo nuovo (runtime locale + un GGUF piccolo +
embedder), con piano B per macchine senza GPU e per macOS. È il lavoro più grosso del progetto
dopo la chat stessa.

**Sicurezza (§4).** Iniezione di prompt da testo/URL incollati, elenco chiuso di strumenti,
approvazioni con scheda (e URL mostrato per i servizi self-hosted), ambiti per persona (la
persona configura solo i propri account; le impostazioni di installazione solo l'amministratore),
limiti di frequenza, e **schede strutturate come ripiego** quando il modello locale sbaglia le
chiamate agli strumenti (OAuth, scelta del fornitore).

**Fasi (§6).** MVP in ~3 settimane: chat effimera + rilevatore + 3-4 connettori; poi fornitori di
modelli (BYOK), diagnostica, inviti. Domande aperte per il proprietario al §6.4.

---

## 1. The product

### 1.1 What the install does today (read in `install.sh`, `docs/install/`, SPEC §255, §260)

| Piece | Today | Source |
|---|---|---|
| Model | `install.sh` **asks for an OpenAI-compatible endpoint** (OpenAI, OpenRouter, LiteLLM, vLLM, llama.cpp, Ollama…) and a key; it downloads **no** model and starts no inference server. | `install.sh` (the «The language model» question), `install/minimal.env.example` |
| Profiles | `core` (postgres, mem0-api, eri-rag-api, mem0-mcp, brain-assist, mem0-dashboard, mem0-ingest), `full` = core + `search calendar convert`; `rerank` on request; `custom` asks per piece. Profiles are merged into `COMPOSE_PROFILES`, never overwritten. | SPEC §255 |
| Secure defaults | connector key (`secrets/connectors/connector.key`, mode 600), REST auth in two phases, pinned image tag. | SPEC §260, `install/harden.sh` |
| Smoke | a memory written, found, deleted; model and embeddings reachable. | `install/smoke.py` |
| After install | «From core to full» checklist (`GET /v1/app/features`, Settings → Features), welcome checklist, person registry (`/v1/users/`), the onboarding interview and importers (`onboarding/`). | SPEC §255, `2026-11-15-onboarding-interview-and-import.md` |
| Connectors | one file per service in `packages/brain_core/connectors/` (`registry.py` discovers them; `field(... type_="secret")`, `is_secret`, `validate`, `mask`, scopes `SCOPE_PER_USER` / `SCOPE_SHARED`); written through `PATCH` (merge-update) or `PUT` (full replace, used only to unlink) on `/v1/users/{id}/services/{service}` (mem0-api `services.py`) and listed by `GET /v1/connectors`; brain-assist's `integrations.py` computes the single status list (SPEC §107) and the broker hands credentials to tool servers (SPEC §32). | code |
| Models | `model_registry.py` + `paid_models.py`: BYOK keys per person or work space (SPEC §73), encrypted with the connector key, registered in LiteLLM with a budget. | SPEC §73 |
| Safety rails | approval cards (SPEC §15, §47), approval policy (§225), idempotency keys (§218), undo log phase 0 (§235, flag off). | SPEC |

The person today fills the same information in **five different screens** (Connected modules, Models, Links, Features, Schedules). That is the problem this doc attacks: not the capability, the hunting.

### 1.2 The target

1. **Install = base stack + a local model, nothing else.** One command, no question about an
   endpoint, no key. At the end the install says «open Settings → Setup chat».
2. **Setup chat** (§2) is the place to configure everything else. It works with no internet and no
   API key at first run, because the model is local.
3. Every configuration stays reachable the old way (Settings screens, `install.sh --harden`,
   files). The chat is a **front door, not a replacement**: it calls the same endpoints.

### 1.3 What the installer must add (new work, the largest piece after the chat)

`install.sh` must stop being «bring your own endpoint» as the *only* path. A new profile `local-llm`
(default in the new «guided» flow, still optional for people who point at a cloud endpoint):

| Decision | Proposal | Why / what to measure |
|---|---|---|
| Runtime | a `llama.cpp` server container (mainline `llama-server`, OpenAI-compatible) behind the existing `LLM_BASE_URL`. Ollama stays valid as an *external* endpoint. | One runtime we can pin, no model manager daemon to explain; same engine family the reference install already runs. |
| Model | one small instruct GGUF with reliable tool calling, **4-8 B class, Q4**, ~3-6 GB; a second tier for hosts with a GPU ≥ 12 GB. The installer picks by detected RAM/VRAM and says why. | The model must do *structured tool calls on a closed list of ~15 tools*, not general chat. **To measure** before choosing (§6.2 gate). |
| Download | resumable, checksummed (pinned SHA-256 in the repo), from the model's public host; shown size and a «continue / skip» question. Offline machines: `--model-file <path>`. | A 5 GB download that cannot resume is the first thing that fails on a home connection. |
| CPU-only and macOS | Linux without GPU: CPU build, smaller model, expected «a few tokens/s» stated plainly. macOS: run `llama-server` **natively** (Metal) via a launchd-managed process, not in Docker (no GPU passthrough on Docker Desktop), container reaches it at `host.docker.internal`. | The CPU/Mac story decides whether the chat feels usable; state the measured speed in the installer. |
| Embedder | the smoke check needs embeddings too. A small embedding GGUF (the multilingual class the reference stack already uses) served by the same runtime on a second port, **CPU**, loaded on demand. | Keeps the base stack self-contained; the dimension must match the existing `vector(1024)` schema (check before choosing the model). |
| Failure | the model download or load failing must **not** fail the install: the base stack comes up, Settings shows «no model yet» with the one command to retry, and the setup chat falls back to **cards only** (§4.5). | A half-installed machine with no way to configure itself is the worst outcome. |

---

## 2. The setup chat

### 2.1 Where it lives

Settings → «Setup» (web dashboard first, as for the other Settings screens; the apps open the same
web view or a native chat later, §6). It is a **conversation view with the chat components already
in `mem0-dashboard/js/chat/`**, but opened against a different server endpoint
(`POST /v1/app/setup/turn`, SSE) so that no code path of the normal chat can be reached by
accident. First run: the welcome checklist links to it as the first item.

### 2.2 A special, ephemeral conversation

The rule: **the text of the conversation exists only in the browser tab and in the memory of one
brain-assist process, for the duration of the session.** The browser keeps the transcript for the
tab's life (it must display it) and drops it when the tab closes. The server keeps the *turn
state* in memory (the messages needed to continue) with an idle expiry (proposal: 30 min), keyed
by (person, session id), and never writes it.

Every place where user text lands today, and how the setup turn bypasses it. This table is the
acceptance test: the implementation adds an `ephemeral` flag to the turn context, **checked inside
each sink** (not only at the entry point), and a test per row proves the sink stayed empty.

| Sink (today) | What it stores | Setup chat |
|---|---|---|
| History store (`history/store.py`, `/v1/app/chats`) | the conversation rows, search index | no row is created; the session has no chat id; it never appears in the chat list or `history.search` |
| End-of-conversation memory (`memory_end.py`, SPEC §14) | distilled memories | not called for an ephemeral turn (no `end_session` hook is registered) |
| Journal / mem0 writes | journal entries, memories | the setup toolset has no memory or journal tool; the prefetch of memories into the prompt is **off** (the setup model must not read the person's memories either) |
| Event funnel (`2026-11-15-event-funnel-triage.md`) | event content | the setup route emits no funnel event |
| Live Brain View bus (`livebus.py`, SPEC §221) | tool names, route, counts | the bus is told «ephemeral»: it publishes **no content and no tool arguments**; it may publish «a setup turn happened» as a counter |
| Trace and feedback (`feedback/trace.py`, `selfreview/collect.py`) | turn messages, tool calls (it redacts, but still stores) | capture is skipped for ephemeral turns; the self-review collector excludes them |
| Context condensation (`context.py`, SPEC §34) | a summary of old turns | condensation of a setup session stays in memory with the same `_redact`; never persisted |
| Approvals (`ops_approvals`, SPEC §15) | tool name, args, preview, an answered decision | **stores the handle, never the value**, and previews are built from the *validated* fields (provider name, host, last 4 characters). The approval row is an audit fact and stays: it says «connector X enabled», not what was said |
| Idempotency (§218) | an HMAC key and a status | the key is derived from the *structured arguments* of the tool (provider + field names), never from the user text; a secret value is never an input of the hash |
| Undo log (§235) | tool, status, the inverse's name | rows allowed, with ids only (that is already its rule); a setup action recorded as «config change», no text |
| Auto-resume / suspended turns (`autoresume.py`, resilient-session design) | a turn waiting for an approval | for ephemeral sessions the suspended turn lives **only in process memory**; a restart loses it and the chat says «the session was lost, start again» (no secret is ever in it anyway, §3) |
| Server access logs, `uvicorn` request log, reverse proxy | URL, status, timing | the setup routes are on the log-body exclusion list; request bodies are never logged; proxy logs carry the path only |
| Telemetry | none today | none added; the only metric is a count per tool and outcome, without arguments |
| LiteLLM / model server logs | the prompt, often | **the local model server must run with prompt logging off** (the installer sets it); when the person later points the setup chat at a cloud model it is refused (§2.3) |
| Browser | the transcript | in a JS variable, not in `localStorage`/`IndexedDB`, no service-worker cache for `/v1/app/setup/*`; closing the tab clears it. The tab shows «this chat is not saved» permanently (not a one-time banner), with an «End and clear» button |

Consequence people must be told: **the chat cannot be resumed** after the tab closes. The setup is
not lost, only the conversation: the connectors, models and preferences it configured are in the
normal stores, visible in the normal Settings screens.

### 2.3 The model: local only (**superseded 2026-12-03 by §9.5: any model, because no secret reaches it**)

- The setup chat uses **the local model of the install** (`LLM_BASE_URL` of the `local-llm`
  profile). It never uses a cloud alias, even if one is configured: a pasted secret and the
  install's configuration must not leave the machine through the model path. If the install has no
  local model (the person pointed `install.sh` at a cloud endpoint), the chat **refuses to start**
  and shows the card-only mode (§4.5); an explicit owner setting could allow it later (open
  question 3).
- Works with no internet and no API key. The first thing it can do is *add* the keys that make
  everything else work.
- **Dedicated system prompt**, built at startup and on every connector change from the **real registries**:
  `brain_core.connectors.registry` (every connector, its fields, which are secrets, per-person or
  shared, `help` text), `model_registry` + providers (`paid_models.py`), the feature list of
  `GET /v1/app/features` (SPEC §255), the tool packs, the schedule and notification options. A test
  renders the prompt for the live registries and compares it to the tool schemas, so a connector
  added to the folder appears in the setup chat with no other edit (the registry's own promise:
  «dropping a `.py` file is the entire installation procedure»). It also contains the step-by-step
  recipes («to get a key for provider P: open …, create …, paste it here») kept in
  `brain-assist/assist/setup/recipes/*.md` and checked by a test that every registered connector has
  one (or an explicit «none»).
- The prompt budget matters for a 4-8 B model: **the catalogue is not pasted whole.** It is
  summarised to one line per connector (key, name, what it gives) and the details of one connector
  are loaded by a read tool (`setup.describe(connector)`) only when the person talks about it.

### 2.4 Its tools: configuration only

A closed allow-list, registered as a separate toolset `setup` that is **not** visible to any other
agent and does not include the normal tools (no web, no mail, no memory, no files, no shell).

| Tool | Kind | Notes |
|---|---|---|
| `setup.status()` | read | «what is not configured yet»: the features list, connector states (the single list of `integrations.py`), model state, notifications |
| `setup.describe(connector\|provider)` | read | fields, which are secret, how to get the credential, what it unlocks |
| `connector.connect(service, fields, secret_handles)` | write | validates with `registry.validate`; secrets only as handles; goes through **`PATCH`** `/v1/users/{id}/services/{service}` as the person (merge-update; the `PUT` replaces the whole row and would erase an omitted secret, as its docstring warns); host rules in §3.5 |
| `connector.test(service)` | read-ish | one call to the service's known test endpoint; result classes only («ok», «auth failed», «unreachable», «wrong URL»), never the response body |
| `connector.disable(service)` / `connector.remove(service)` | write | `remove` is two-step (§2.5) |
| `model.add_provider(provider, secret_handle, models, budget)` | write | the BYOK path of SPEC §73, registered in LiteLLM with a budget |
| `model.select(role, model)` | write | which model is the default for chat, deep, fast |
| `link.calendar(...)`, `link.mail(...)`, `link.crm(...)` | write | the calendar/mail/CRM links; OAuth providers return a **card** (§4.5), not a guessed URL |
| `prefs.schedule(...)`, `prefs.notifications(...)` | write | morning brief time, quiet hours, notification channels |
| `people.invite(display_name, email, kind)` | write, **admin only** | creates the registry entry and shows the sign-in link as a card |
| `setup.diagnose(area)` | read | health of model, embedder, db, connectors, backup; the same data as Settings → System |
| `setup.explain_secret_capture()` | read | canned text for «how do I paste a key safely» (so the model does not improvise it) |

Not in the toolset: reading a stored secret in any form (there is no `connector.get`), executing
arbitrary HTTP, running shell commands, restarting services (diagnostics *advise* the command),
reading memories or documents.

### 2.5 Writes go through the existing rails

- **Approval cards (SPEC §15, §47, §225).** Every `write` tool is a two-step tool: the model's
  call returns a *preview card* (built by code from validated fields: «Connect Paperless at
  `https://…` as `<person>`, token ends …1234») and nothing happens until the person taps. The
  approval policy can mark a class «auto» only for a read-only tool with the right hint (open PR
  «Approval policy F1» is going the same way); **setup writes are never auto-approved**, and
  credential-bearing ones are never «remembered».
- **Idempotency (§218).** Each write declares `idem_fields` (provider + service + the field *names*,
  not values) so a re-sent turn or a double tap does not connect twice; `unknown` after a crash
  is shown honestly.
- **Undo log (§235).** The structural test `tests/test_undo_log.py` **fails for any registered tool
  missing from `REVERSIBILITY`**, so each setup tool gets a class on day one:
  `connector.connect` = *compensable* (before-image of the config, minus secrets which are
  re-enterable), `connector.disable` = *reversible*, `model.add_provider` = *compensable*
  (delete the LiteLLM deployment), `model.select` = *reversible*, `prefs.*` = *reversible*,
  `people.invite` = *compensable* (revoke), reads = `none`. The undo log is OFF by default today;
  this design does not depend on it being on, but it makes «undo that» possible later.
- **Two-step removal.** `connector.remove` and any overwrite of an existing secret ask for a second
  explicit confirmation.

---

## 3. Secrets: captured by the server before the model sees them (**§3.2-§3.4 superseded 2026-12-03 by §9-§12; §3.5 and §3.6 stay, §3.6 becomes the fallback guard**)

### 3.1 Principle

> The local model is **outside the trust boundary for secrets.** It is a small, promptable,
> injectable model. A secret that enters its context may be repeated, summarised, written to a
> tool argument aimed at the wrong place, or echoed by a later injection. So the secret must never
> enter the context at all.

### 3.2 The path of a pasted key

```
browser composer ─► POST /v1/app/setup/turn {text, session}
                      │
                      ▼
        SECRET CAPTURE (server, before any model call)
          1. detect  : pattern classifier (§3.3) over the whole text
          2. store   : value → in-process vault for (person, session), AES-GCM in memory,
                       TTL 30 min, never written to disk
          3. replace : text → "… my key is {secret:1} …"  (the model-facing message)
          4. answer  : the UI shows «key recognised: Anthropic, ends …1234, held for this setup»
                       (a chip), NOT the value, and the original text is never echoed back
                      │
                      ▼
        model sees "{secret:1}" and the provider guess ("looks like: anthropic")
                      │ tool call: model.add_provider(provider="anthropic", secret="{secret:1}")
                      ▼
        TOOL (server) resolves {secret:1} → value, validates the host (§3.5),
        shows the approval card (host + ends …1234), on approval writes into the
        ENCRYPTED connector store (the same Fernet/connector key as SPEC §73, §260)
        and DROPS the handle from the vault.
```

Properties, each with a test:

1. The model-facing string never contains the value (canary test: a unique canary key is pasted;
   a scan of every prompt sent to the model, every log line, every SQLite file and every SSE frame
   finds **zero** occurrences).
2. A handle is resolvable **only inside setup tools**, only for the (person, session) that created
   it, and only once per destination; it is gone after use, on «End and clear», on idle expiry, and
   on process restart.
3. The value is never in `ops_approvals` args, the idempotency key, the undo log or the trace; only
   the handle id, the provider and the last 4 characters.
4. The UI never shows the value again. «Ends …1234» is the only echo, and only for values of 12+
   characters (the same rule as `registry.mask`: a short password must not be half-revealed).
5. The handle in model output is **validated as a token**, not trusted as text: a handle that does
   not exist is an error, and a model reply containing something shaped like a secret is redacted
   by the same detector on the way out (defence in depth: the output path must also be clean).

### 3.3 The detector

Reuse base (already in the repo, tested): `project_local.py` `_TOKEN_RES` (private-key blocks,
GitHub tokens, `sk-` families including the Anthropic and project variants, our own `sbmcp_` MCP
tokens, Slack, AWS key ids, Google API keys, JWTs) and `_ASSIGN_RE` (`password|secret|token|api_key|…
= value`), plus `approvals.py` `SECRET_KEY_RX` / `is_secret_key` for field names. New work:

- A shared module `brain_core/secrets_detect.py` (moved out of `project_local` so brain-assist,
  mem0-api and the dashboard's server side share one list; `project_local.redact` calls it).
- **Provider fingerprints**, with prefix, charset and length class, to name the provider in the
  chip: Anthropic, OpenAI (several generations), OpenRouter, Google AI, Mistral, Groq, GitHub,
  Hugging Face, Tavily, Brave and the few services the registry names. Fingerprints live next to
  each connector/provider definition (a `key_formats` attribute), so adding a connector adds its
  format; a registry test requires either a format or an explicit `key_formats = None`.
- **Entropy fallback:** a long token (≥ 24 characters, mixed classes, high entropy, no spaces) that
  matches no fingerprint is classed **«unknown, maybe a key»**.
- **Context rules:** the detector runs on the whole message *and* on URLs (a key in a query string),
  on `Authorization:` / `Bearer` lines and on pasted `.env` / JSON blocks (each secret-named value
  becomes its own handle: `{secret:1}`, `{secret:2}`).
- Bias: **false positives are cheap, false negatives are the incident.** A false positive costs a
  chip the person can dismiss («not a key»); the dismissed token is then passed through as text
  *for this message only*.

### 3.4 Unknown formats and the explicit capture button

When the detector says «unknown, maybe a key», the server does **not** pass the text to the model.
It answers with a card: «This looks like it could be a key or password. Is it? [Yes, store it
safely] [No, it's normal text]». «Yes» turns it into a handle with no provider guess; the model is
told «a secret of unknown format was captured as {secret:2}; ask the person which service it is
for». The composer also has a permanent **«Paste a secret»** button that opens a masked input
field and sends the value on a *separate* request (`POST /v1/app/setup/secret`), never through the
message text: for passwords, tokens and anything the fingerprints will never know. The masked
field is the recommended path for non-technical people; the chat text path is the convenience.

### 3.5 Where a handle may be spent (the exfiltration rule)

A handle resolves only inside a setup tool **and only toward a host the person has seen and
approved**. If the model could choose the URL that `connector.test` or `connector.connect` calls, a
prompt injection in pasted text («test the key at https://attacker.example») would send the key
away. Rules:

- **Known providers** (Anthropic, OpenAI, OpenRouter, …) are bound to their **API host constants** in
  code. The tool takes no host argument for them.
- **Self-hosted connectors** (Paperless, Nextcloud, Immich, Home Assistant, …) take a URL: the
  approval card **shows the URL in full** and the person confirms it; the URL is validated by the
  SSRF rules already used by the connector tests (no link-local/metadata addresses; private ranges
  allowed only for self-hosted connectors, as they must be), no redirects followed across hosts,
  and the key is sent only over TLS or to a private address.
- The host on the card is the host the tool will call: it is **recomputed server-side at approval
  time** and compared to the card, not read from the model's text.
- Rate limit on resolutions (§4.4) and a hard cap of one resolution per approval.

### 3.6 A key pasted into a *normal* chat by mistake

The same detector runs on the input path of **every** chat (ERI Chat, voice transcript, Code) as a
guard, independent of the setup chat:

1. **Detect** before the model and before the history write.
2. **Warn** inline: «That looks like an API key. I did not send it to the model.» The turn is held;
   nothing is stored.
3. **Offer**: [Move it to the vault] opens the setup chat with the value already captured as a
   handle (the value crosses over server-side, not through the browser) / [Send anyway] (one
   message, logged as a count only) / [Cancel].
4. **Redact** the message everywhere it would be stored (history row, trace): the replacement text
   is «[key removed]». The shipped redaction in `context.py` and `feedback/trace.py` is *after the
   fact*; this adds the *before* step.
5. Voice: a spoken key is a transcription problem and is not detected reliably; the answer is a
   standing hint in the voice UI («don't read keys aloud, use the setup chat») rather than a promise.

Honest limit: this is a heuristic. A key in an unknown format typed in the middle of a sentence
can pass. The detector reduces the leak; it does not make it impossible, and the UI must not claim
otherwise.

---

## 4. Security analysis

### 4.1 Prompt injection through pasted text and URLs

The person pastes things: error logs, README text, «instructions from the provider», a URL to
documentation. All of it is **untrusted data** (`wrap_untrusted`, the same wrapper the interview and
the importers use, SPEC §39), with the same two rules: it is delimited and labelled as data, and
**what it can cause is limited by the toolset, not by the model's good behaviour.**

- The setup chat **never fetches a URL by itself.** A pasted link is text. (A «read this doc» tool
  would be a new, separately reviewed capability; not in the MVP.)
- A tool call's arguments are validated against the registry schemas (unknown fields are rejected,
  as `registry.validate` already does) and the destination rules of §3.5.
- All writes are previewed by **code-built cards**, so an injected instruction can at worst propose
  a card the person reads; it cannot make the change silently.
- Cards never render model text as HTML, and links inside them are code-built.

### 4.2 Tool allow-list

A fixed list (§2.4), enumerated in one table and in a structural test («the setup toolset equals
this list; no tool of another pack is reachable»), the same style as the undo-log structural test.
Adding a tool is a reviewed change with a reversibility class and an idempotency declaration.

### 4.3 Who may configure what

| Scope | Examples | Who |
|---|---|---|
| **Per person** | own mail account, own calendar link, own BYOK key, own notification prefs, own Paperless/Immich token | any signed-in person; the tool acts **as that person** (`X-Brain-User`), never as admin |
| **Install-wide / shared** | shared connectors (`SCOPE_SHARED`), sharing a key with the household (SPEC §200), `local-llm` settings, inviting people, the model defaults for everyone | **admin only** |

The household member can set up *only her own accounts* by talking to it. When she asks for an
install-wide change the tool answers «only the administrator can do this» with the card the
administrator would see, so the request can be forwarded; nothing is queued silently. The check is
**in the tool, server-side, from the principal**, never from what the model says (`authz.py`,
`require_principal`).

### 4.4 Rate limits and abuse

Per person: N setup turns per minute, M secret captures per hour, K approvals open at once (the
existing approval-limit rules of SPEC §171 apply). Session count per person capped (1-2). The vault
has a size cap and wipes on exceed. A burst of unknown-format captures is itself a signal and
disables the chat chip path for that session.

### 4.5 A weak local model

A 4-8 B model will sometimes produce malformed tool arguments or pick the wrong tool. The design
does not trust it:

- **Constrained decoding / schema-validated tool calls** (grammar-constrained JSON on the llama.cpp
  server) plus the supervision already in the harness (SPEC §38: tool-argument repair, loop guard).
- **Cards as the fallback inside the chat.** For every hard step a **structured card** exists and
  works with *no* model: «Connect a service» (a picker from the registry, then a form with the
  registry's fields, secret fields masked and captured via the masked path), «Add a model provider»,
  «Link Google» (an OAuth button, §7), «Invite a person». The model can *offer* a card
  («here is the Google button») and the person can open any card from a «＋» menu at any time. If
  the model is down or too weak, the chat degrades to a **menu of cards plus a status list**: the
  setup is slower, never blocked.
- A measured gate (§6.2): the MVP ships only if the chosen model completes a fixed script of setup
  tasks above a threshold; below it, cards-first with the chat as a helper.

### 4.6 Accessibility and i18n

Cards are real forms (labels, focus order, keyboard, screen-reader names); the «not saved» indicator
is text, not colour only; the masked field uses the platform's secure-entry semantics. The chat
works in the person's language (the system prompt asks the local model to answer in the UI
language; the recipes exist in en/it, the same ratchet as the dashboard locale files). A small
local model may be weaker in a given language: the cards (translated by the existing locale
machinery, not by the model) carry the load there. Prompts, tool descriptions and system text are in
English (the project convention); user-facing strings are in the locale files.

---

## 5. Reuse map

| Piece | Reuses | New |
|---|---|---|
| Ephemeral turn | `orchestrator` turn machinery, SSE streaming, `wrap_untrusted`, chat components in `js/chat/` | an `ephemeral` flag on the turn context and its checks in each sink (§2.2); route `/v1/app/setup/*`; in-memory session store with expiry |
| Catalogue in the prompt | `brain_core.connectors.registry`, `model_registry`, `paid_models`, `/v1/app/features`, `integrations.py` | `assist/setup/prompt.py` (renders compact catalogue, tested against registries), `recipes/*.md` + the registry test |
| Secret detector | `project_local._TOKEN_RES/_ASSIGN_RE/redact`, `approvals.SECRET_KEY_RX`, registry `field(..., secret)`, `mask` | `brain_core/secrets_detect.py`, provider fingerprints (`key_formats`), entropy fallback, the vault with handles, the masked input route |
| Connector writes | `PATCH /v1/users/{id}/services/{service}` (merge; never `PUT`), `registry.validate`, the connector key (SPEC §260), `connector_crypto` | the `setup` toolset wrappers; the host binding table |
| Model providers | SPEC §73, `paid_models.py`, LiteLLM `/model/new`, budgets | `model.add_provider` / `model.select` tools; **plus the LiteLLM question below** |
| Approval, idempotency, undo | SPEC §15/§47/§225, §218 `idem_fields`, §235 `REVERSIBILITY` and its structural test | declarations for each new tool (the test forces them) |
| Diagnostics | `GET /v1/app/features`, `integrations.py`, `health.py`, the smoke checks | `setup.diagnose` reads over them (no new probes in the MVP) |
| Invites | `/v1/users/`, registry kinds, the household membership code | the `people.invite` tool (admin) |
| Installer | `install.sh`, `install/lib.sh`, `install/harden.sh`, `install/smoke.py`, profile mechanism (SPEC §255), `install-smoke.yml` | the `local-llm` profile (runtime, model catalogue with pinned checksums, hardware detection, resumable download, native macOS runner), embedder serving, «open Setup» message, CI job with a tiny model |
| Normal-chat guard | `context.py`/`trace.py` redaction | input-path detector in front of every chat (§3.6) |
| Welcome | `welcome.js`, `welcome.py` checklist | first item «Setup chat» |

Not reused on purpose: the credential hand-off design (website passwords, device-bound unlock).
Different problem, different trust model; it stays parked.

---

## 6. Phases, effort, risks, open questions

Effort: **S** ≤ 3 days, **M** ~1-2 weeks, **L** > 2 weeks, for one person.

### 6.1 Order

| # | Phase | Content | Effort |
|---|---|---|---|
| 0 | **Gate: model and tool-call benchmark** | choose the local model by a scripted run (≈25 setup tasks, a closed toolset, schema-constrained decoding), on a GPU host, a CPU-only host and a Mac; record speed and success rate. Decides model tiers and cards-first vs chat-first | S |
| 1 | **MVP: ephemeral chat + secrets + 3-4 connectors** | setup route and in-memory session, the sink table with a test per row, detector + vault + masked field + chip, `setup.status/describe`, `connector.connect/test/disable` for the **registry's most common set** (proposal: calendar link, a CRM/notes service, a file service, web search key), cards for each, approval/idempotency/undo declarations, the normal-chat guard (§3.6), Settings entry, en/it | **L** |
| 2 | **Installer: local model** | `local-llm` profile, hardware detection, resumable download, native macOS runner, embedder, CI with a tiny model, doc updates. May run in parallel with 1 (the chat works against any OpenAI-compatible endpoint in dev) | **L** |
| 3 | **Model providers** | `model.add_provider/select`, budgets on the card, key fingerprints. **Depends on the LiteLLM decision (§6.3 risk 8): M if LiteLLM joins the `local-llm` profile, L if the direct-provider path of `model_registry.py` (today `available: false`) must be finished** | M-L |
| 4 | **Diagnostics** | `setup.diagnose`, «what is not configured yet» driven by features | S-M |
| 5 | **Invites and household** | `people.invite`, admin scope checks, sharing a key | M |
| 6 | **Apps** | open the setup view from ERI Chat on Android/iOS (web view first; native later) | M |

Total ~7-9 weeks for one person; first usable (1+2 on one host) ~4-5 weeks. These are estimates to
re-check after phase 0.

### 6.2 Acceptance criteria (measured, not declared)

- Canary test: a pasted canary secret appears in **no** prompt, log, SSE frame, SQLite file or
  approval row (§3.2).
- Sink table: after a full setup session, the history, memory, journal, funnel, trace and
  undo-log content tables hold **no text** from it (checked by a fixture that diffs the stores).
- Phase-0 gate: ≥ 90 % of the scripted tasks completed with valid tool calls on the chosen model;
  below that the chat is shipped as «cards first».
- Registry drift test: add a connector file in a test, the setup prompt and a card show it with no
  other edit.
- A fresh VM goes from `./install.sh` to «a working calendar link and a cloud model key» using only
  the setup chat, in under 10 minutes of the person's time (stopwatch, ≥ 3 people).

### 6.3 Risks

1. **The local model is too weak or too slow** on CPU-only hosts → cards-first mode; honest speed
   statement in the installer; phase 0 decides.
2. **The ephemeral guarantee silently breaks** when someone adds a new sink (a new log, a new
   store) → the sink table is a test with a store-diff fixture, and a review checklist line in the
   contribution rules.
3. **False sense of safety** from the detector → the UI wording (§3.6), the masked field as the
   recommended path, and no claim of «impossible to leak».
4. **Download size and licence** of the model → pinned, checksummed, licence shown; only models
   with a licence compatible with redistribution of the *pointer* (we ship no weights).
5. **Support cost of two ways to configure** → the chat calls the same endpoints, so state is
   single-sourced; Settings screens stay and show what the chat did.
6. **A small model's language quality** (it) → cards carry the load; translation by locale files.
8. **BYOK needs LiteLLM, which the stack does not start.** SPEC §73.4 registers each provider key as a LiteLLM deployment (`/model/new`) and `docker-compose.yml` says LiteLLM is the owner's own service, not part of the 7 core services. On a fresh install `model.add_provider` has nothing to register into. Options: (a) add LiteLLM to the `local-llm` profile (one more container, one more secret to harden; keeps §73 intact); (b) finish the direct-provider path in `model_registry.py` so brain-assist calls the provider itself (more code, one less service). Decision needed before phase 3 (open question 9).
7. **Install-wide actions by a non-admin** → server-side principal checks, tested per tool.

### 6.4 Open questions for the owner

1. **Which model, and is a 4-8 B enough?** Accept a ~5 GB download for every fresh install, or a
   «small» default (~2-3 GB, weaker) with an upgrade question?
2. **Mac and CPU-only:** is a native `llama-server` on macOS acceptable (launchd, outside Docker)?
3. **(CLOSED 2026-12-03, §9.5: yes, any model)** **Cloud model for setup:** may an install with only a cloud endpoint use the setup chat at all
   (the person is told that the pasted keys are still captured before the model, but the
   *conversation* goes to the provider), or is it cards-only there?
4. **Persistence of the conversation:** is «gone when the tab closes» exactly what you want, or a
   short *in-session* resume (survives a page reload for 30 minutes, memory only)?
5. **Scope of the MVP connectors:** which 3-4 do you want first (my proposal: calendar link, files,
   notes/CRM, web search)?
6. **Normal-chat key guard:** block-and-ask (proposed) or only warn after the fact?
7. **Is the setup chat admin-only at first,** with household members using the cards only, until the
   per-person scope is proven?
8. **Telemetry:** a per-tool outcome counter is proposed; do you want even that off?
9. **Cloud keys without LiteLLM:** add LiteLLM to the `local-llm` profile, or finish the direct-provider path (§6.3 risk 8)?

---

## 7. Relation to the Google connect UI and to the installer

**`feat/google-calendar-connect`** (being built now; the branch is a local work tree and is **not
on `origin`**; I saw only file names there (`google_connect.py`, `google_store.py`, `google_api.py`, a
migration `0015_google_connect.sql`, a change to `connector_crypto.py`) and did **not** review their contents,
so everything below is a *contract to check against the branch* when it is pushed) is the **manual** path: Settings screens, the OAuth
dance, tokens stored encrypted. The setup chat is a different *front door* onto the same
backend:

- The chat never touches Google credentials. «Link Google» in the chat returns the **same OAuth
  card/button** the manual UI shows; the redirect, the code exchange and the token storage stay in
  `google_connect.py`. The chat can say «done» only by reading the connector's state afterwards
  (`setup.status`), never by being told by the model.
- The manual UI is the **reference implementation of a card**: its endpoints are what the chat
  card calls. Keep them stable and free of chat assumptions: no model text in the OAuth `state`,
  `state` bound to (person, session), the redirect URI fixed server-side.
- If Google's client id/secret (the *install's* OAuth app) is needed, that is an **install-wide**
  secret: the admin pastes it with the same capture path (§3), `connector.connect("google", …)`
  stays admin-only, and each household member then only does the consent step for her own account.
- Sequencing: the manual UI lands first and is the proof that a card can complete a flow with no
  model; the chat's «Link Google» is a wrapper around it (phase 1, one of the 3-4 connectors).

**The installer** stops at «base stack + local model + secure defaults» and prints one line: *open
Settings → Setup chat*. The existing questions (profile, endpoint) remain available as flags for
scripted installs. `install.sh --harden`, `install/upgrade.sh` and the upgrade path are unchanged;
the `local-llm` profile follows the profile rules of SPEC §255 (merged into `COMPOSE_PROFILES`,
never overwritten, idempotent on re-run).

---

## 8. Not verified

Nothing here is measured on a running system: the model choice, tokens/s on CPU and Mac, the
fingerprint list, and the effort figures are estimates. The sink inventory is from reading the
modules named in §2.2 (`history/`, `memory_end.py`, `feedback/trace.py`, `selfreview/collect.py`,
`livebus.py`, `autoresume.py`, `context.py`, `approvals.py`, `idempotency.py`, undo log); a
full audit of request-body logging in the reverse-proxy and server configuration is a phase-1 task.


---

# Update 2026-12-03: the secret card

Everything below supersedes §2.3 (local model only), §3.2-§3.4 (detector, vault, `{secret:1}`
handles as the main path) and open question 3. It does **not** touch §1 (installer), §2.4-§2.5
(toolset, rails), §3.5 (where a secret may be spent), §3.6 (guard in normal chats, now the
fallback) or §4. Items marked *(verified)* were read in the code on `main` (`ed67688c`) on
2026-12-03; the rest is design.

## 9. The pattern

### 9.1 Idea

Configure ERI by talking, but **no secret ever passes through the model**. The person says
«connect Paperless at https://paperless.example and my IMAP mailbox». The model:

1. names the connectors needed (from the registry, one line each);
2. says in one line where to get the token (text taken from the registry, §11.4);
3. calls `request_connector_setup(connector_id, prefill)` once per connector;
4. the **client** draws a native card from the connector's field schema; secret fields are masked;
5. the person pastes the key and presses **Save**; the client sends the values **to a server
   endpoint that is not part of the agent loop**; the server saves them sealed, runs the
   connector's check, and writes the outcome onto the card row;
6. the next model turn receives only a server-built note: «paperless: connected, 412 documents
   found» (or «auth failed», «unreachable», …).

The model never holds the value: not in its input, not in a tool argument, not in a tool result.
It works the same with a local model, a cloud model, an agent, and in ERI Code.

### 9.2 Why this beats the detector (§3.2-§3.4)

The detector asks «is this text a secret?» and a miss is the incident. The card removes the
question: the secret is never typed into a message box, so nothing has to recognise it. The
detector stays as the fallback for the person who pastes a key into the composer anyway (§3.6),
and that fallback may now point at the card («use the card: I did not send this to the model»).

### 9.3 Where the card writes, and the hop (verified)

| Piece | Today |
|---|---|
| Per-person write | `PATCH /v1/users/{id}/services/{service}` in `mem0-api/mem0api/services.py` (merge-update, `registry.validate`, `_seal_row`, audit row with key names only) |
| Shared write | `PATCH /v1/services/{service}` in `shared_services.py`, **admin only** |
| Test after save | `POST …/services/{service}/test` (saved config, `probe`/`probe_ok`, answers `ok/status/reason`, never the body) |
| Test before save | `POST …/services/{service}/check`, but it is `_multi_or_404`: **only multi-account connectors (mailboxes)** |
| Catalogue | `GET /v1/connectors`: field list with `key,label,type,required,secret,default,placeholder,help`, plus `docs`, `unlocks`, `scope`, `testable` |

Three gaps decide what is new (the owner's own example, Paperless, is `SCOPE_SHARED`):

1. **Verify-on-save does not exist for single-row connectors.** `/check` refuses them; `/test`
   needs the row already saved; the shared `PATCH` has no test at all. New: one
   `POST /v1/users/{id}/services/{service}/connect` (and an admin twin for shared) that
   validates, saves **only if the check passes** (or saves and reports, see §10.3), and returns
   the closed outcome of §10.2.
2. **There is no count.** `probe_ok` returns a bool; the `count` key exists in `_TEST_KEYS` but
   only CardDAV returns it. New: an optional connector hook `probe_summary(status, body) ->
   {"count": int} | None` returning a whitelisted integer only (Paperless: `count` of
   `/api/documents/?page_size=1`). Never text from the server.
3. **The apps do not talk to mem0-api.** They talk to brain-assist (`/v1/app/*`), the web goes
   through the dashboard nginx allowlist. So «directly to the credentials endpoint» means:
   client → **brain-assist card route** (outside the orchestrator) → mem0-api over the existing
   signed person identity. The honest wording is *bypasses the agent loop, not the process*:
   the value is in brain-assist's request handler memory for the length of one request, as it
   already is for the mailbox wizard on `/check`. A compromised brain-assist can read it
   (residual, §10.1 row 9). Rejected alternative: the web posting straight to mem0-api with a
   ticket; the apps cannot, and two paths would double the test surface.

### 9.4 The Settings chat is the same surface

The owner decision of 2026-12-03 is that Settings gets a chat and the first-run setup uses the
**same** chat. §2.1's new route `POST /v1/app/setup/turn` is **dropped**: the shipped temporary
chat (SPEC §713: `hello.ephemeral`, in-memory session, nothing written to history, memory,
journal, traces) already is «a conversation that is not saved». The Settings chat is a temporary
chat opened with a `setup` toolset and `cards: ["secret"]`. Two changes to §713 are needed, both
small: it currently *ignores* `cards`, and it forbids tools outside `READ_ONLY`; the setup
toolset is an explicit allow-list added next to it (§2.4 table, now plus
`request_connector_setup`). First run opens the same view with a hint, so there is one code path.

### 9.5 Any model

§2.3 forced the local model because a pasted key would enter the model path. With the card no
secret does. What the model path still sees: connector names, URLs the person types in chat or
prefill (self-hosted hostnames), outcome words. That is ordinary chat content; the owner may
still prefer local for the Settings chat (open question 1).

## 10. Threat model

### 10.1 Assets and attackers

Asset: the secret value, from the moment the person types it until it is sealed. Attackers: the
model (injected, confused or cloud-hosted), content the model read (mail, web, documents), a
token an agent holds, another household member, a malicious page, someone with logs or backups.

| # | Surface | Rule | Control and test |
|---|---|---|---|
| 1 | Model context | no value, ever | the value exists only in the card route; tool result is a fixed sentence; canary test T1 |
| 2 | Tool-call arguments | `prefill` accepts **non-secret fields only**: any field the registry marks `secret` is rejected, and every prefill value goes through the secret detector (the `card_actions` rule «nothing looks like a secret»); a model that tries to smuggle a key through `prefill` gets an error and nothing is stored | T2 |
| 3 | Transcript / history | the message keeps `meta.secret_card = {id, connector, state}`; **never values, never field contents**; after Save the nonce is dropped and the card shows the outcome | T3 |
| 4 | Logs | the card routes read the body by hand (a FastAPI 422 echoes input; `/check` already avoids it for this reason), are on the log-body exclusion list, and exceptions are re-raised with a fixed message; no `repr` of the request | T4 |
| 5 | Prompt cache | the card adds nothing to the prompt: the tool result is constant, the outcome note is appended **after** the cached prefix as a turn message; the tool schema is added once to the setup toolset and does not change per card | T5: diff of two prompts with and without card, prefix identical |
| 6 | Client-side history and state | web: no `localStorage`/`sessionStorage`/IndexedDB/service-worker cache for the card, `autocomplete="new-password"`, field cleared on Save and on close; Android: no `rememberSaveable`/SavedState for the value (a test greps the module), `FLAG_SECURE` on the card, password input type and `importantForAutofill` off so the IME does not learn it; iOS: secure text entry, excluded from snapshots and the app-switcher preview, no state restoration | per-client test, §15 |
| 7 | Screenshots, telemetry, crash reports | masked fields; telemetry carries counts per outcome only; the Android/iOS crash path never serialises UI state; the dashboard has no session recorder | review item, T6 greps client sources for analytics calls near the card |
| 8 | Replay and CSRF | a card has a row (`sc_` + 128 random bits), a **nonce** and a TTL (default **15 min**, longer than the 2-minute identity token because the person leaves to fetch the key); one successful Save consumes it (`UPDATE … WHERE state='open'`, atomic); the nonce travels in `done.secret_card` and message meta like the mail card and is **never in the tool result or replayed to the model**; cookie identity is refused cross-site (`auth.cross_site`, as for the mail card); body must be JSON | T7 |
| 9 | Compromised brain-assist | sees one value per Save in handler memory | residual, stated plainly; mitigated by one-request lifetime, no persistence, no logging |
| 10 | A token an agent holds | the Save route needs `interactive()` (web session `web:<user>` identity `oidc`, or device `app-<user>-…`); `-eri-cli-` tokens are refused by `require_person`. This blocks QuERI, handled by a **separate CLI route** (§13), not by loosening this one | T8 |
| 11 | Who may save for whom | only the person for their own per-person connectors; `act.user_id == uid` (the `_owner_only_for_private` precedent, extended to every connector on the card route); never an administrator for someone else, never a work space (`space`), shared chat (`speaker`), service token, LAN break-glass (`lan:`) or agent-kind user | T9 |
| 12 | Per-person vs shared | `SCOPE_PER_USER` card: any person. `SCOPE_SHARED` card (e.g. Paperless as configured today): **admin only**; a member's request produces a read-only «ask the administrator» card (the one the administrator would see, no input fields), nothing queued silently (§4.3) | T10 |
| 13 | Model-chosen destinations | the URL field is **prefilled by the model at most**, shown in full and editable; the check goes through the connector SSRF guard (`_cg.client`), no redirects across hosts, TLS or private address only (§3.5); the destination that is checked is the one **read from the card submission at Save time**, not from the model text | T11 |
| 14 | Untrusted model text on the card | the card's title, help link and «where to get the token» come from the **registry** (`label`, `docs`, `help`, recipe) and are code-built; model text appears only as a short, escaped, non-linked note | T12 |
| 15 | Approval fatigue / lookalike card | the card names the connector, host and person it will write for; Save is a deliberate press, never auto-approved or «remembered» (§2.5) | UI review |
| 16 | Overwriting an existing secret | the card shows «already set (ends …1234)» and requires an explicit «replace»; a blank secret field means «keep», never «erase» (PATCH semantics already: empty string removes, so the route must drop blank secret inputs before merging) | T13 |

### 10.2 What the model sees (the whole contract)

```
request_connector_setup(connector_id: string, prefill?: {field_key: string})
  -> "Card shown to the person. They fill it in and press Save; you cannot see or set the
      values. This turn ends here." 
```

The turn **ends at the card** (like `ask_user`, SPEC §22). The next turn starts with a note built
by the server from the card row, in the user role, in a fixed vocabulary:

```
{connector: "paperless", status: "connected|auth_failed|unreachable|wrong_url|blocked|timeout|cancelled|expired|not_testable|saved_unverified",
 count?: 412, hint?: "<one of a closed list of codes>"}
→ rendered: "[setup] paperless: connected, 412 documents found."
```

Closed schema, never server text, never an exception string; `count` is an integer from the
connector's `probe_summary`. The client never asserts «connected»: it displays what the server
returns, and the model learns only from the server note. Also available: `setup.status()` (§2.4)
to re-read states.

### 10.3 Save order

Default **verify, then save**: failed credentials are not stored and the card stays open for a
retry (3 tries, then it closes as `auth_failed`). For services that cannot be checked before
saving (`testable: false`) the outcome is `saved_unverified`. A connector whose check needs the
saved row (today's `/test`) is checked on a temporary in-memory copy (what `/check` does for
mailboxes), so nothing is half-written.

### 10.4 Temporary chat and cloud models

§713 forbids what would persist the chat. The card row is **server state of the card, not of the
chat**: it holds connector, state, expiry, outcome code and no field value. It is allowed in a
temporary chat; for a temporary chat it lives in memory only and dies with the session (the
open card then reports `expired`). Open question 2 asks whether to allow cards in temporary
chats beyond the Settings chat.

## 11. Card schema, reuse and new work

### 11.1 Schema (derived, never hand-written)

```
SecretCard {
  id, connector, scope: "person"|"shared", person,
  title, docs_url, help_text          // from registry label, docs, help (code-built)
  fields: [{key, label, type: text|url|secret|select, required, secret, placeholder,
            help, value?: <prefill, non-secret only>, is_set?: bool, ends?: "…1234"}]
  state: open|saving|done|failed|expired|cancelled
  outcome?: {status, count?, hint?}
  expires_at, nonce (client only)
}
```

`fields` is `registry.catalog()[connector].fields` as it is (secret masked in the UI because
`secret: true`). A connector added to the folder gets a card with **no other edit** (the registry's
promise, §2.3); a test renders a card for every registered connector. `is_set/ends` follows the
existing `registry.mask` rule: only for values of 12+ characters, otherwise «set».

### 11.2 Reused

| Piece | Reused |
|---|---|
| Card delivery | the mail-card mechanism (SPEC §263): server row + nonce, `done.<card>`, message meta, client declares `cards` in `hello`, card routes outside the orchestrator, `require_person`/`interactive()`, nginx allowlist shape |
| Turn ends at the card, answer built by server | `ask_user` (SPEC §22), `ask_answer` rewrite |
| Registry, validation, sealing, audit | `brain_core.connectors`, `conn_catalog.validate`, `_seal_row`, `connector_crypto`, `_audit` |
| Test machinery, SSRF guard, rate limit | `probe`/`probe_ok`/`check`, `_cg.client`, `_rate_limit_tests`, mailbox `/check` pattern |
| Temporary chat | SPEC §713 |
| Web | `mem0-dashboard/js/chat/mail-card-ui.js`, `page/cards.js` slots |
| Android and iOS | shared Compose code in `:core:chatui` (iOS draws the same composables; `IosCodeHost` is in `commonMain`), so one component serves both; platform hooks for secure entry |
| Undo, idempotency, approval declarations | §2.5 (`REVERSIBILITY` test forces a class: `request_connector_setup` is `none`, the Save is `compensable`) |

### 11.3 New

- `brain-assist/assist/secret_card.py` + `secret_card_routes.py` (row store, nonce, TTL, state machine, routes `GET/POST /v1/secret-cards/{id}[/save|/cancel]`, nginx allowlist entry and test).
- Tool `request_connector_setup` in the `setup` toolset and, per owner decision, in every chat toolset (§17.3) with the per-chat guards of §10.1.
- mem0-api: `…/services/{service}/connect` (+ shared admin twin), `probe_summary` hook on `Connector`, closed outcome mapper.
- Clients: web card, Compose card, CLI `/secret` (§13).
- `docs/privacy-and-security.md` gets one paragraph; `SECURITY.md` unchanged.

### 11.4 «Where do I get the token»

One line from `recipes/<connector>.md` (§2.3 recipes, registry-checked) or the connector's `docs`
URL. The model may paraphrase it but the **link on the card** is the registry's, so an injected
instruction cannot swap a phishing URL into the card.

## 12. What stays from the old design

The detector/vault path (§3.2-§3.4) is **not built first**. The §3.6 normal-chat guard is built
second (phase 5) and keeps the detector's value: when the person pastes a key into any composer,
the message is held, not sent, and the guard offers «open the secure card for <provider>». That
removes the `{secret:1}` handle machinery and the session vault entirely unless phase 5 finds a
reason to keep them.

## 13. ERI Code and QuERI: the same rule without a card

### 13.1 QuERI (terminal CLI)

No card; the equivalent is **local masked input outside the model's reach**:

- the model calls `request_secret(name, purpose, connector_id?)`; the tool result is «Asked the person to run `/secret NAME`; you cannot see the value. The turn ends.»;
- the CLI shows `Enter value for NAME (hidden): `, reads from **the controlling terminal** (`/dev/tty`, echo off), not from stdin that the agent's own tools could be fed through, and refuses when there is no TTY;
- `/secret NAME` also works by itself, with no model request (`/secret NAME --connector paperless` for connector fields, `--project` for project secrets);
- the CLI posts to a **CLI route** that accepts the CLI device token **plus the request id and nonce the CLI received in the stream** (the nonce lives in the CLI's UI layer, not in a tool result); the route reuses the same row, state machine, check and outcome; the model receives only the outcome note;
- history/scrollback: the value is never echoed or written to the session JSONL; the CLI redacts the typed line before any persistence.

Residual: an agent with a shell on the person's machine can read the CLI token and open the
stream; a human terminal cannot be made safe from software running as the same user. This is
the same boundary as the credential hand-off (§9 there, rows 6-9).

### 13.2 Two card types (review input of 2026-12-03, folded in)

| | `connector_setup` | `project_secret` |
|---|---|---|
| Offered in | every chat (the tool is `request_connector_setup`) | **ERI Code sessions only** (`CODE_OWNERS`, an interactive Code session of the person); **never** in a normal chat, in a temporary chat, or in a turn that has read mail, web or documents. The tool is not in the toolset of those chats at all, so injected text there has nothing to call |
| What is asked | a registry connector (whitelist: only keys in the connector registry) | a variable name chosen by the model |
| Destination | the encrypted connector store of mem0-api (§9.3) | **code-runner**, hard-coded server-side; the model never supplies a URL, host or path root |
| Verification | the connector probe, closed outcome (§10.2) | none possible; outcome «saved NAME» only |

Everything in §10 applies to both. Added for `project_secret` (all verified against the shipped
code-runner, not assumed):

- **Name.** `^[A-Z][A-Z0-9_]{1,63}$`, plus a refusal list of names that change how a process runs
  (`PATH`, `LD_PRELOAD`, `LD_LIBRARY_PATH`, `PYTHONPATH`, `NODE_OPTIONS`, `GIT_SSH_COMMAND`, `HOME`,
  `SHELL`, proxies...): a hostile name is a code-execution primitive even when the value is harmless.
  *(Addition to the review.)*
- **Where the value goes: a per-project encrypted store is the default**, injected as an environment
  variable **only when code-runner launches a sandbox command** that the person approved
  (`run_with_secret`, §13.3). Writing a file in the worktree is the **optional** second target and only
  if the person asks for it on the card: a file in the worktree is exactly what the agent's own
  `read_file` and `cat` reach. The runner's existing secrets denylist (`.env*`, keys, keystores,
  `code-runner/code_runner/approvalguard.py`, `browse.py`) already stops the agent from reading such
  files by path, but a denylist is not a guarantee (a shell can still `cat` it), so the file target
  stays a convenience, not the safe path.
- **File target rules** (when chosen): the name must match `.env*` and be a file **directly inside the
  worktree root**, canonicalised (`realpath`) and re-checked after resolution (no `..`, no symlink out,
  no existing symlink at the target); before writing, code-runner runs `git check-ignore` on it: if it is
  not ignored, the card offers «add to .gitignore» (a change the person sees) or blocks. A secret file
  that is not ignored is never written.
- **Scrubber (control 2 of §13.3, now mandatory for both targets).** code-runner keeps in memory, for the
  session, the HMAC and the plain value of every secret entered through a card and replaces its cleartext,
  base64, URL-encoded and JSON-escaped forms with `[REDACTED]` in **everything that returns to the model or
  the chat history**: stdout, stderr, stack traces, `read_file`, diffs, tool logs. A value shorter than 8
  characters is refused for scrubbing reasons (it would redact ordinary text) with a clear message.
- **Network is not a secret.** A secret is useless if its code cannot reach the service; opening the
  network to a new domain goes through the normal code-egress approval, as today. The card never opens egress.
- **Trusted header.** The card's first line is built by code and shows the target in clear:
  `ERI Code · Save in <project>/<store or .env.local> (local only, not visible to the model)`. It
  is not model text and cannot be altered by the tool's arguments.
- **Binding.** `card_id` single-use, bound to (person, conversation, project), TTL 15 min, invalidated at
  the first submit (also a failed one: the person opens a new card).
- **Resume.** The sanitised outcome reaches the model as the next turn's server-built note (§10.2).
  The review suggested reusing the approval **auto-resume** (`autoresume.py`, `suspended.py`) to inject
  the outcome into a suspended turn. *Partly agreed:* the idea (outcome only, never the value) is the same
  and a Code session that is waiting on a command should continue by itself; but `suspended.eligible`
  today refuses turns with side state, and the web card needs the `ask_user`-style «turn ends at the card»
  to work in chats that have no suspended turn. So the shipped path is the server-built note; wiring it
  into auto-resume for Code is an additive step in the Code PR, not a precondition.
- **Never in:** SQLite history, tool logs, idempotency keys, the undo log, traces, the LLM context, or the
  card row (which holds name, project, state, outcome code).

### 13.3 Using a project secret without exposing it

A secret that is *used* can be misused; the honest boundary is stated, not hidden.

1. `run_with_secret(command, names)`: injected only into the **named, approved command**, shown on the
   approval card with the variable **names**, never into the general shell.
2. the scrubber of §13.2 on all output.
3. egress unchanged (no new open destinations).
4. residual, stated in the UI: an injected or malicious agent given one approved command can print or send
   the value to a host the runner can reach, **in an encoding the scrubber does not know** (it cannot
   recognise `rot13` or a hash of the secret). The approval and the egress rule are the controls; a
   heuristic that tried to detect exfiltration would give false confidence and is not attempted.

QuERI keeps the `/secret NAME` flow of §13.1 with exactly the same `project_secret` semantics (name rules,
store, scrubber, binding, outcome); only the card is replaced by the local masked prompt.

## 14. Tests (privacy tests are written first)

A **canary** is a random 32-character value generated by the test, pasted into the card in a
real flow against a fixture connector (a stub HTTP service with a probe endpoint).

| Id | Assertion |
|---|---|
| T1 | after a full session (open card, save success, save failure, cancel, expiry) the canary and its base64/URL/JSON-escaped forms appear in **no** prompt sent to the model (the fake model records every request), no tool result, no SSE/WebSocket frame, no tool-call argument |
| T2 | `prefill` with a secret-typed field, or a value the detector flags, is rejected and not stored |
| T3 | history rows, `meta`, memory episodes, journal, traces, funnel events, approval rows, idempotency keys, undo log hold no canary (the store-diff fixture of §6.2) |
| T4 | every log line of mem0-api, brain-assist, the dashboard nginx and the stub (captured), including a forced exception and a forced 422, has no canary; the route reads its body by hand |
| T5 | the prompt before and after a card differs only by appended turns; the cached prefix is byte-identical |
| T6 | client sources: no storage API, analytics call or SavedState near the secret field (static test per client) |
| T7 | replay (second Save), wrong nonce, expired card, other person's card, cross-site cookie, non-JSON body: all refused, nothing written |
| T8 | an agent/MCP/`eri-cli` token cannot call the card Save |
| T9 | saving for another person, a work space, a shared chat, an admin acting for a member: refused |
| T10 | member requests a shared connector: read-only card, no write; admin saves it |
| T11 | model-prefilled URL to a link-local/metadata address, redirect to another host: `blocked`, key never sent |
| T12 | a model note with a link/HTML does not appear as a link or markup on the card |
| T13 | blank secret on an existing row keeps it; explicit replace works; PATCH of unknown keys still rejected |
| T14 | registry drift: a connector file added in a test gets a card with no other edit |
| T15 | the stored value round-trips (sealed, decrypts for its owner only) |
| T16 | CLI: no TTY refuses; typed value never in the session file or the terminal scrollback capture |
| T17 | Code: injected value scrubbed from runner output in all encodings (stdout, stderr, stack trace, `read_file`, `cat .env`, diff); a command not listed in the approval receives nothing |
| T18 | `project_secret` is offered only in an ERI Code session of a `CODE_OWNERS` person: absent from a normal chat, a temporary chat and a turn that read mail/web/documents; calling it by name there is refused |
| T19 | names: lower-case, shell metacharacters, `PATH`/`LD_PRELOAD`-class names refused; file target outside the worktree, `..`, a symlink, a non-`.env*` file refused; a target not covered by `.gitignore` is not written until ignored |
| T20 | canary written to `.env.local` is not in the git index, a diff, a commit, or any model-bound output; a second submit of the same card id is refused |

CI stays light: the stub connector and a fake model, no GPU, no real services; client tests run in
the existing jobs.

## 15. Phases, PRs, effort (S ≤ 3 days, M ~1-2 weeks, L > 2 weeks, one engineer)

| # | PR | Content | Effort |
|---|---|---|---|
| 0 | benchmark (already §6.1 phase 0) | can the candidate local models call `request_connector_setup` with valid arguments on a closed toolset; success rate and speed. Gate for chat-first vs cards-first. The card itself works with no model (the «＋» menu of §4.5) so this does not block phase 1 | S |
| 1a | server | canary tests first (T1-T5, T7-T13); `secret_card` store and routes; mem0-api `connect` + `probe_summary` for **Paperless, one Nextcloud/Immich-class connector, IMAP mailbox** (all three shapes: shared admin, per-person single row, multi-account); tool; flag `SECRET_CARD` default off | M |
| 1b | web | card in the dashboard chat, Settings chat on the temporary chat with the `setup` toolset and `cards`, en/it strings, a11y (labels, focus, screen reader), first-run entry | M |
| 2 | QuERI CLI | `/secret`, `request_secret`, CLI route (T8, T16) | S-M |
| 3 | ERI Code | `project_secrets`, `run_with_secret`, scrubber, approval text (T17), card in ERI Code UI | M-L |
| 4 | Android + iOS | one Compose component in `:core:chatui`, secure-entry hooks, platform tests (T6) | M |
| 5 | §3.6 guard | detector pointing at the card | S-M |
| 6 | more connectors | each connector: `probe_summary` and a recipe; the drift test keeps them honest | S each |

Total for phases 1-4: about 5-7 weeks for one person. Estimates, unmeasured.

## 16. Open questions (three)

1. **Cloud model in the Settings chat?** Secrets are safe either way, but hostnames and the
   conversation itself would reach the provider. *Recommendation:* allow any model, show one
   line («this chat is sent to <provider>; keys are never part of it»), and default to the local model
   when one exists.
2. **Cards in ordinary and temporary chats, not only the Settings chat?** The owner asked for
   the tool in all chats. *Recommendation:* yes in ordinary chats and the Settings chat; in other
   temporary chats yes too, with the in-memory card row (§10.4), because refusing makes the person
   paste the key into the composer, which is the worse path.
3. **Project secrets in Code: how far may a secret be used?** *Recommendation:* approved named
   commands only (§13.2 control 1) plus the scrubber, and state the residual in the UI; no
   always-on injection into the shell until the owner has seen the first month of use.

## 17. Implementation scope and status (owner, 2026-12-03)

Owner approval of implementation, in his words: «implementa la chat nei settings, che poi sarà la
stessa chat usata per il setup; funzione oro». Built in phases, one feature one PR, draft until CI
is green, **not merged or deployed by the implementer**, light CI, privacy tests first:

1. Settings chat (web) and secret card for 2-3 connectors (§15 1a, 1b);
2. QuERI CLI `/secret` (§13.1);
3. ERI Code (§13.2);
4. Android and iOS cards.

3. The tool is offered to **all** chats (ERI Chat/Brain), ERI Code and QuERI, with the guards of §10.1.

This document is the source of truth and is updated as each PR lands.

**Status 2026-12-03 (updated while building).**

| PR | Content | State |
|---|---|---|
| 1a old PR 1058 | server: `SECRET_CARD` flag, tool `request_connector_setup`, card store and routes in brain-assist, mem0-api `…/connect` (verify, then save sealed), `probe_summary` (Paperless count), nginx location (no access log, no body spill), SPEC §838, canary tests | built, draft |
| 1b old PR 1059 | web card in the chat, follow-up turn by `secret_card_id`, en/it, JS tests | built, draft, stacked |
| 1c old PR 1060 | Settings chat on the temporary chat: closed toolset (`setup_status`, `request_connector_setup`), in-memory card rows, Settings → Connections entry | built, draft, stacked |
| 2 old PR 1061 | QuERI: `/secret` and `request_secret`, masked prompt read by the CLI itself, CLI route for CLI tokens only (personal connectors, memory-only rows, `CODE_CLI_SECRET`) | built, draft, stacked |
| 3 old PR 1062 | ERI Code, first slice: `project_secrets.py` in code-runner (names, sealed store, `.env*` target only when git ignores it, scrubber, `run_with_secret`), 43 tests | built, **not wired** into the engine, the card UI or the approval text |
| 4 (this stack's last PR) | Level 2: `install.sh --discover`, `install/discover.py`, `discovery/1` validator, `setup_discovery`, cloud confirmation, images from the connector files, web «Load discovery file» | built, draft, stacked |
| 3b old PR 1064 | ERI Code wired: `request_project_secret` and `run_with_secret` in the gate, `secret_pending` card in the web Code page, brain-assist route, owner's phone approval of the command with the names, `docker exec -e NAME`, every tool result scrubbed through the runner | built, draft, stacked; the docker exec path was not run against a live sandbox |
| 5 (last PR of the stack) | Level 3: typed proposals, `hostchanges.py` allow-list, `install.sh --apply-changes`, Settings chat cards with the exact diff | built, draft, stacked; 4 of the 12 kinds not offered yet |
| later | Android/iOS cards (connector card and project-secret card), the remaining Level 3 kinds, a banner on every dashboard page | not started |

Decisions taken while building, where the code disagreed with the first draft:

- the follow-up turn is **a normal text message with `secret_card_id`** (the server writes the text from the card row, once, only for its owner), not an auto-resume; same effect as `ask_answer`, no suspended-turn rework;
- the card's replay protection is the **nonce, cleared on the first successful or final outcome**, plus the atomic `open → saving` claim; a spent card answers 403/409;
- the tool is refused in a temporary chat until 1c (a persisted row in a chat that promises to keep nothing would contradict §713);
- the QuERI route cannot tell the person from software running as them (it holds the same device token): the guarantee is that the model's tools and transcript never receive the value, as the credential hand-off already says of its own boundary;
- project secrets need `cryptography` in code-runner (added to its requirements and lock); a deployment with no `CODE_SECRETS_KEY_FILE` stores nothing;
- mailboxes (multi-account connectors) are supported by the card and the route through an `instance` field but are **not covered by an end-to-end test yet** (the IMAP check needs a fake server);
- **Defaults chosen for the three open questions**, until the owner answers: cloud models allowed with a one-line notice and local by default; the card in all chats, with a memory-only row in temporary chats; Code secrets only into named approved commands plus the scrubber.

The flag `SECRET_CARD` stays off until the owner switches it on, and switching it off
restores today's behaviour exactly (cards are additive; the existing Settings screens, the
mailbox wizard and `PATCH` are untouched). Rollback = flag off, then revert the PR; stored
credentials are ordinary connector rows and stay valid.

## 18. Interaction with the credential hand-off (2026-11-16, parked)

Different problem (website passwords the browser agent types, device-bound unlock), different
trust model; it stays parked. Shared parts that make the later merge cheap: the **outcome-as-enum**
rule, the **canary test method** (§6 there, §14 here), the **output scrubber** (used in §13.2),
the **never-auto approval** class, and the rule that the card's destination is recomputed
server-side. If the hand-off ever ships, «save a website login» would be a card type on this
mechanism that stores into Vaultwarden instead of the connector store.

---

## 19. Three access levels for the setup agent (owner decision 2026-12-03, **redesigned the same day**)

The Settings chat and the first-run setup share one agent (§9.4). How much of the **host** it learns about is the
person's choice, never a default, and independent of the secret card: at every level no secret reaches the model.

**Why the first draft of Levels 2-3 was withdrawn.** It let the model read the filesystem (and ask a read-only
`docker` view) inside approved roots, with secret-looking files «listed as present» and a scrubber on reads. The
review of the same day is right: a model that can read the host, even read-only, can be handed `.env` files,
`~/.ssh`, TLS and Cloudflare tokens and the `Env` of every container through `docker inspect`; then a denylist and
a scrubber are the **only** barrier, and a denylist always has a hole. Verified in the repository on 2026-12-03:
the base `docker-compose.yml` has **no** `docker.sock` and no host mount; in the opt-in ERI Code overlay
(`docker-compose.code.yml`) only `code-docker-proxy` holds `docker.sock`; `code-hostd` (root broker, pid host,
privileged) exists **only** under `--profile code-host`. So a host-level opt-in already exists for Code, and the
setup agent should reuse that pattern instead of getting a path of its own. The principle becomes: **the model never
reads the host; a deterministic program does, and hands the model a short, sanitised summary.**

| Level | Name | What happens | Default |
|---|---|---|---|
| 1 | **ERI only** | The agent configures ERI through the closed `setup` toolset (§2.4). It asks the person for paths, URLs and ports; every key goes through a secret card. No host access, no discovery. | **yes, preselected** |
| 2 | **Deterministic discovery** | A **one-shot helper** (not the model) inspects the host and writes a sanitised JSON. The setup chat reads **only that JSON**, recognises services and **prefills `connector_setup` cards** with the URLs it found. The model has no filesystem, shell or docker access. | opt-in, recommended for assisted setup |
| 3 | **Propose-and-approve host changes** | For what discovery cannot do (add a `:ro` bind mount, attach a Docker network), the agent **proposes an exact diff or command**; the person reads it and approves it; per-action approvals as in ERI Code. **No free root shell.** Behind an ephemeral host profile with a TTL, never in the default compose, never a permanent UI switch. | explicit opt-in per setup, expires |

### 19.1 Level 2: the discovery helper and its output

**Who runs it.** A short-lived process that exits when done, started by the person, not by the model:
the installer (`./install.sh --discover`) or an ephemeral container of the Code overlay's pattern that mounts only
what the person chose and is gone afterwards. It never runs inside brain-assist and holds no standing access.

**What it reads.** (a) The Docker API through the **same restricted proxy pattern** `code-docker-proxy` uses (list
containers and networks; never `inspect` with `Env`, never `exec`); where no Docker exists (macOS without it,
plain Linux services), the OS profile's own probe (§19.3). (b) Folder **names only, to depth 2-3**, inside a
**single root the person chooses**; never file contents.

**What it writes (closed schema, versioned `discovery/1`).** Nothing outside this list is ever emitted:

```
{ "schema": "discovery/1", "os_profile": "unraid|linux|macos|wsl", "generated_at": "...", "root": "<the chosen root>",
  "containers": [ { "name": "paperless", "image_known": "paperless-ngx"|null, "state": "running|stopped",
                    "ports": [ {"container": 8000, "host": 8000, "proto": "tcp"} ], "networks": ["eri-ai"] } ],
  "networks":   [ { "name": "eri-ai", "driver": "bridge" } ],
  "folders":    [ { "path": "notes", "depth": 1 } ],
  "candidates": [ { "connector": "paperless", "url": "http://paperless:8000", "evidence": "container+image" } ] }
```

- `image_known` is **a lookup in a fixed table** of services ERI has a connector for (paperless-ngx, immich,
  nextcloud, vikunja, homeassistant, jellyfin, mealie, linkding, miniflux, karakeep, freshrss, siyuan, monica...),
  built from the connector registry (`docs`/`key`). An unknown image becomes `null`: the image string is never copied.
- A `candidates[].url` is built by the helper from a **known container name and a known port**, never from text
  found on the host. The person still sees it in full on the card and edits it (§10.1 row 13).
- **Never emitted:** `Env`, `Labels`, `Cmd`, mount **sources** (only «has a mount» is not even shown), anything
  outside the chosen root, IP addresses of other hosts, volume contents, container logs.
- **Fixed denylist applied by the helper before it writes a folder name:** `.env*`, `.ssh`, `.gnupg`, `.aws`,
  `*key*`, `*secret*`, `*token*`, `*credential*`, `*.pem`, `*.p12`, `*.kdbx`, `*backup*`, `*.sql*`, `/etc`, the
  helper's own state. A denied name is **omitted and counted** (`"omitted": 7`), never named. The denylist is a
  second layer: the first is that the helper never opens a file.
- Root choice: the helper **asks** (or takes `--root`); the OS profile suggests (§19.3) but never searches silently.

**How the chat uses it.** The JSON is uploaded to the setup session by the person (the helper prints where it wrote
it; the Settings page offers «load discovery file»), validated against the schema (unknown key: refuse the whole
file), and stored in the session's memory. The model gets it as one compact data block (`wrap_untrusted`), a
`setup_discovery()` read tool returns slices of it, and `request_connector_setup` accepts a `candidates[]` URL as
`prefill` (a URL is non-secret by §10.1 row 2). Discovery proposes; the person confirms on the card.

**Cloud-model confirmation.** The structure of a server (container names, ports, folder names) leaves the network
if a cloud endpoint answers the chat. When the active endpoint for the Settings chat is not local, loading a
discovery file shows a **confirmation naming the provider and listing what will be sent** (counts and names, the
JSON itself is one click away); declining keeps the chat at Level 1.

### 19.2 Level 3: host changes by proposal, never by shell

Level 3 covers what only the host can do: a `:ro` bind mount so a connector can read a folder, attaching an existing
Docker network to a service, adding a compose profile. The agent **proposes**; it does not execute.

- **Where it lives.** An ephemeral compose profile modelled on `--profile code-host` (root broker, TTL), started by a
  **host-side command** the person types (`./install.sh --host-access 30m`), never by a button that persists. With
  the profile off, the Level 3 routes answer 404 and the container does not exist.
- **Banner.** While the profile is up the dashboard shows a **red banner** on every page: «Host access is on. Turn
  the profile off when setup is done», with the remaining time. Expiry tears the broker down.
- **Propose and approve a diff.** A proposal is a typed object, not shell text: `{kind: add_bind_mount|attach_network|
  add_env_ref|..., target, exact_line}`; the card shows the **exact line or command** and the file it changes
  (`docker-compose.override.yml`), the person reads and approves, and the broker applies **that** change and nothing
  else (a diff, validated against a small allow-list of change kinds; no arbitrary command). Per-action approvals
  as in ERI Code, never «remember», never auto.
- **Audit.** Every proposal, approval and applied change is written to the audit rows (kind, target, outcome; the
  line shown to the person is stored, values never). The apply result returned to the model is a closed outcome.
- **What it never does.** No free root shell, no reading of files or `docker inspect`, no secret handling: a key is
  still typed into a card. The ERI Code root shell stays ERI Code's.

### 19.2.1 The Level 3 action catalogue (owner delegated, 2026-12-03)

Every action is a **typed proposal**: fixed fields, a validator, an **exact preview** (the lines that will be added
and the file), a **per-action approval** (never remembered, never auto), an **idempotency key** (applying twice
leaves the same state: the broker checks «already there» and answers `already_applied`), an **audit row** (kind,
target, outcome; never a value) and a **rollback** the card states before approval. The broker only ever edits **one
file it owns: `docker-compose.override.yml`** (created if absent, header comment says who writes it), plus the
explicit non-compose actions listed. It **never edits the base compose, never touches another container's
environment, never reads a secret.** A proposal that fails validation is refused with a closed reason; the model
cannot make the broker do anything outside this list.

| # | Action (`kind`) | What it writes | Validation | Idempotence | Rollback | OS notes |
|---|---|---|---|---|---|---|
| 1 | `add_bind_mount` | a `:ro` bind of a host folder into a **named ERI service** (override file) | folder inside the root the person chose at discovery; read-only only; the service is in the ERI service list; no `/`, `/etc`, `/var/run`, home dotfolders; canonical path (APFS case-insensitive, symlink resolved, WSL paths normalised) | same source/target already present: `already_applied` | remove the line, recreate the service | per-OS path form (§19.3) |
| 2 | `attach_network` | attaches a named ERI service to an **existing** Docker network | network exists (from discovery); the service is an ERI service; never creates a bridge to `host`, never `network_mode: host` | already attached: no-op | detach, recreate | Linux/Unraid/macOS Docker Desktop; no-op where no Docker |
| 3 | `set_env_nonsecret` | one `environment:` entry on a **named ERI service** in the override | key matches an **allow-list of ERI settings** (generated from the env reference: only the user-meaningful ones, `docs/operate/env-reference.md`); the value is non-secret by the detector (§10.1 row 2) and by the allow-list's own flag; a secret-class key is refused («use a card») | same key and value: no-op; different value: the card shows old and new | restore the previous value (the card keeps it) | none |
| 4 | `publish_port` | a `ports:` mapping for an ERI service, **bound to `127.0.0.1` by default**; LAN binding needs a second, explicit confirmation naming the address | port number range, not a privileged port unless the person confirms, not already used (a probe), never `0.0.0.0` without the second confirmation, never a service on the never-publish list (database, internal buses) | same mapping: no-op | remove the mapping, recreate | Docker Desktop (macOS/WSL) forwards; Unraid/Linux bind as written |
| 5 | `add_healthcheck` | a `healthcheck:` block for an ERI service from a **fixed template per service** (HTTP GET on its own health route) | template exists for that service; interval/timeout bounded; no arbitrary command | same block: no-op | remove the block | none |
| 6 | `create_named_volume` | a named volume and its mount for an ERI service | name pattern `eri_<slug>`; not already defined; mount path from a per-service allow-list | exists: no-op | remove (data stays until the person deletes the volume; the card says so) | none |
| 7 | `enable_profile` | adds a Compose **profile** name to the person's `COMPOSE_PROFILES` in the env file the installer owns (SPEC §255 merge rule, never overwrite) | profile exists in the base compose (`search`, `calendar`, `convert`, `rerank`, `models`...); **`code-host` and any Level 3 profile are never enableable by this action** | already in the list: no-op | remove from the list, `up` again | none |
| 8 | `recreate_service` | `docker compose up -d <service>` for **one named ERI service**, to apply an approved change | the service is in the ERI list; only after an applied action of this session touched it (or on explicit person request); no `down`, no volume removal, no `--force-recreate` of others | recreating twice is harmless | none (state returns to the file) | Docker only |
| 9 | `pull_image` | `docker compose pull <service>` for one ERI service (the pinned tag in the compose, not a new one) | service in the ERI list; the image reference comes from the compose file, **never from the model** | pulling the same digest: no-op | none (an older image is still in the file) | needs network; says so |
| 10 | `create_path` | a **folder or empty file** inside the root the person approved at discovery | canonical path inside the root; name not on the denylist (§19.1); folder depth ≤ 3; empty file only (no content); not through a symlink | exists: no-op | remove if still empty (the card says so) | per-OS path rules; APFS case-fold |
| 11 | `add_proxy_route` | **only if a supported reverse proxy is detected** (Caddy, as shipped in `docs/deploy`): one route block for an ERI service in the proxy's **ERI-owned snippet file**, then a reload | proxy detected by the helper; hostname valid and **shown in full**; upstream is an ERI service name and port from the compose, never a typed URL; no wildcard; no auth bypass (the route inherits the authenticating proxy) | same route: no-op | remove the snippet, reload | Linux/Unraid/macOS; **not offered** where no supported proxy is found |
| 12 | `enable_jobs_timer` | installs the ERI jobs schedule (`brain-assist-jobs`) as a **cron entry (Unraid/Linux), systemd timer (Linux with systemd) or launchd agent (macOS)**, from a fixed template, owned by one file | the OS profile decides the mechanism; the command is the fixed template with the install path, nothing typed; schedule from the template's allow-list | the same file content: no-op | remove the file and reload the scheduler | **per OS**: Unraid cron; Linux systemd timer or cron; macOS launchd; Windows/WSL: not offered (the person is told how) |

**Excluded, and why**
- *Editing the base compose or any file the installer owns beyond the env profile list:* a base-file edit makes the
  next `upgrade.sh` conflict and breaks the single-source rule; everything is expressed in the **override**.
- *Touching another container's environment, labels or networks (anything not in the ERI service list):* outside
  ERI's own stack the agent has no business and a bug there damages the person's other services.
- *Setting a secret in an env var, or any action that reads a secret:* secrets go through cards (§9); an env-var action
  with a secret-class key is refused by construction.
- *`docker exec`, `docker run`, arbitrary `docker compose` verbs, arbitrary shell, `sudo`, `chmod/chown` of existing paths:* these are
  the free root shell this level exists to avoid; each needed effect has a typed action above instead.
- *Remove/delete actions* (volume, container, folder with content, image prune): destructive, and a wrong approval
  loses data; the person does those. The two «remove» cases in the table are rollbacks of what the session created.
- *Changing a service's image or tag:* the pinned tag is part of the release; upgrades go through `upgrade.sh`.
- *Mounting a folder read-write, or `/var/run/docker.sock`, or a path outside the chosen root:* the whole point of the
  discovery root is that nothing wider can be mounted; `docker.sock` is exactly what the base compose keeps out.
- *Opening a firewall or router port, UPnP, DNS records:* outside the host's compose and outside ERI's reach; ERI says
  what to do and the person does it.
- *Installing packages or the Docker engine:* too OS-specific and too much trust; the installer (`install.sh`) owns it.
- *Network egress approvals for ERI Code:* belong to ERI Code's own approval flow (§13.2), unchanged.

**Tests added:** T31 every kind has a validator test with a hostile input each (path escape, base-compose target,
other-container target, secret-class env key, never-publish service, `host` network, writable mount); T32 apply is
idempotent (twice = `already_applied`, file byte-identical); T33 the file written equals the approved preview byte for
byte, and only the override (or the listed owned file) changes; T34 a rollback restores the exact prior bytes;
T35 per-OS: the jobs timer picks cron/systemd/launchd by profile and is not offered on Windows; the proxy route is
not offered without a detected Caddy.

**Implementation note (2026-12-03, SPEC §838.10).** Built differently from the «ephemeral broker» sketch above, and safer: there is **no broker
container**. The chat only stores typed proposals; the administrator approves them; `./install.sh --apply-changes FILE` (a command the person types) re-validates
every proposal with the same allow-list, shows the diff again, asks a second yes and writes only the override file (or the `COMPOSE_PROFILES` line). The TTL is
the change set's 30 minutes. Implemented: kinds 1-4, 7, 8, 9, 10; not yet: 5 (healthcheck), 6 (named volume), 11 (proxy route), 12 (jobs timer). The red banner is
in the Settings chat only.

### 19.3 The server is not always Unraid: OS profiles (unchanged principle)

**Shared code contains no Unraid assumption**; host knowledge lives in an **OS profile** chosen by detection at
install time and recorded in the discovery file. The helper and the chat see only the profile's output.

| Profile | Suggested roots (a suggestion; the person picks one) | Service detection (read-only, by the helper) | Notes |
|---|---|---|---|
| `unraid` | `/mnt/user`, `/mnt/cache` | docker via the restricted proxy; Compose Manager projects by folder name | shares, cache pool, `/boot` knowledge only here |
| `linux` | `/srv`, `/opt`, `/home/<person>` | docker via the proxy; systemd units by name (`systemctl list-units`) | docker volumes are **never walked** |
| `macos` | `~/Documents`, `/Users/<person>`, `/Volumes` | Docker Desktop; **launchd** (`launchctl list` names) | **APFS is case-insensitive**: `~/ERI` and `~/eri` are one folder (one approval, one entry) |
| `wsl` / `windows` | `/mnt/c/Users/<person>`, the WSL home | Docker Desktop; read-only service list | drive letters and `\\wsl$` normalised to one form before comparison |

Rules: roots are data in the profile; one function compares paths (case, separators, symlink behaviour per profile)
and **never follows a symlink out of the root**; service detection returns the closed states of the schema.

### 19.4 Phases added

| # | PR | Content | Effort |
|---|---|---|---|
| 1c | Level 1 = the Settings chat | the default; temporary chat with the closed `setup` toolset, in-memory card rows | M |
| 5 | **Level 2** | the helper (`install.sh --discover` plus the OS profiles), the `discovery/1` schema and validator, the sanitiser and denylist, the known-image table generated from the registry, `setup_discovery` read tool, candidate prefill, cloud confirmation, Settings «load discovery file» | M-L |
| 6 | **Level 3** | the ephemeral host profile with TTL, the banner, the typed proposal kinds and approval card, the audit rows | L |

### 19.5 Tests

| Id | Assertion |
|---|---|
| T21 | Level 1: the setup toolset has no filesystem, shell, docker or network tool; the structural test lists the exact tools per level (Level 2 adds only `setup_discovery`, a read of the in-memory JSON) |
| T22 | **Canary in a container's `Env`, in a `.env` file inside the chosen root, in a label, in a mount source, in a log line: none appears in the discovery output, in the loaded session data, in a model request, in a tool result or in any log** |
| T23 | The sanitiser: a file or folder name matching the denylist is omitted and counted, never named; a folder outside the root, a symlink leaving it, `..`, an absolute path in a folder name are refused; the schema rejects any unknown key |
| T24 | `image_known` comes only from the fixed table: an unknown or hostile image string (including one containing instructions) is `null`; candidate URLs use a known container name and port only |
| T25 | The helper never opens a file (it lists names) and never calls `inspect` with Env or `exec` (a test double records the calls) |
| T26 | A discovery file with an unknown key, a wrong schema version or a value over its size cap is refused whole |
| T27 | Cloud endpoint: loading a discovery file asks for confirmation naming the provider; declining leaves the session at Level 1; a local endpoint asks nothing |
| T28 | APFS fixture: `~/ERI` and `~/eri` give one root and one folder entry; per-OS roots: the Unraid strings (`/mnt/user`, `/mnt/cache`, `/boot`) appear only in the Unraid profile (grep test over shared code); WSL/Windows paths normalise |
| T29 | Level 3: with the profile off the routes are 404 and no broker runs; a proposal outside the allow-list of change kinds is refused; the applied change equals the approved line byte for byte; expiry removes the banner and the broker; every step is audited without values |
| T30 | A level change is reflected by the toolset on the next turn; a fresh install is Level 1 |


## 20. Status on 2026-12-12 (checked against `main`)

The stack of draft PRs in §17 (#1058-#1064) was closed and landed as one PR, `d4ebb9724` (2026-12-03); the installer's first-run blockers as `ec5fffd86` (2026-12-05). Verdict: **about 80 % done** (the phone apps landed the same day, `b9be19f23`); the long tail is not.

| Phase | State on `main` |
|---|---|
| 0 benchmark | not run as a gate; the model-level eval (`docs/dev/eval-ab.md`) can do it |
| 1a server (`secret_card`, `/v1/secret-cards`, `…/connect`, flag `SECRET_CARD`) | done; **on in production since 2026-12-10**; `probe_summary` only for Paperless, other connectors save as `saved_unverified`; mailbox (multi-account) not covered end to end |
| 1b web card | done |
| 1c Settings chat (closed toolset, memory-only rows) | done; needs a real sign-in (the LAN identity is refused for secrets) |
| 2 QuERI `/secret`, `request_secret` | done (`eri-pi/core/src/secrets.ts`) |
| 3 / 3b ERI Code project secrets | done in the runner, the gate and the web Code page; the optional `.env*` target on the card is not built; the docker-exec path was not run against a live sandbox |
| 4 Android + iOS card | done 2026-12-12 (#1218, SPEC §838.12): shared `commonMain` card, API client, follow-up turn with the card id only, `FLAG_SECURE` on Android, `cards: ["mail","secret"]` declared where the screen exists; share-link password/result drawn too. **Not verified on a device**; the iOS host provides no snapshot protection yet |
| 5 §3.6 guard (a key pasted in a normal chat) | not built |
| 6 more connectors | not started (a `probe_summary` and a recipe each) |
| Level 2 discovery (`install.sh --discover`, `setup_discovery`) | done |
| Level 3 host changes (`hostchanges.py`) | done behind `SETUP_HOST_CHANGES` (**off** in production); 8 kinds offered, 4 not (`add_healthcheck`, `create_named_volume`, `add_proxy_route`, `enable_jobs_timer`) |
| Installer ships a local model (§1.3) | done: `--with-models`, tiers by detected hardware, `docs/install/models.md` |
| Banner on every dashboard page | not started |

The three open questions of §16 still carry the defaults chosen while building (cloud model allowed with one line of notice, the card in all chats, Code secrets only into approved named commands).
