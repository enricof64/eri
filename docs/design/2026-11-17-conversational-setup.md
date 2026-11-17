# Conversational setup: the installer ships a local model, the rest is configured by talking to it

- Status: **proposed** (research and design only; no code, config or service is touched); 2026-11-17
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

**Decisione chiave (§3).** Il modello locale **resta fuori dal confine di fiducia dei segreti**:
una chiave incollata viene riconosciuta dal **server prima** che il modello legga il messaggio e
sostituita da un gettone opaco (`{secret:1}`). Il modello vede solo il gettone; gli strumenti lo
risolvono dentro il magazzino cifrato dei connettori, solo verso l'host noto del servizio; alla
persona si mostra «chiave riconosciuta: Anthropic, finisce con …1234, salvata». Mai rimandata
indietro, mai nei prompt, nei log, nella cronologia.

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

### 2.3 The model: local only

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

## 3. Secrets: captured by the server before the model sees them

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
3. **Cloud model for setup:** may an install with only a cloud endpoint use the setup chat at all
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
