## 945. Egress redaction: removing secrets, one-time codes and card/IBAN numbers before anything is sent to a cloud model (2026-12-15, branch `docs/cloud-egress-redaction-spec`)

> Number note: 943 (finance budget, PR `bc716bfe0`) and 944 (open any file by reference, PR `2addc29d0`) are taken by open PRs, so this is 945. Docs only: nothing in this document is built yet.

A person may use cloud models with their own key (BYOK, SPEC 73). Everything the model sees on such a turn can hold a secret: the person's own text, a mail body, an OCR'd page, a tool result, a file read. An API key pasted into a chat, an OTP in a bank mail, a card number in a receipt, a bearer token inside a URL, an IBAN in an invoice all travel to a third party today, because **nothing filters the path to a cloud model**. This spec adds one filter, at one place, that removes those few high-risk strings, hands the model a stable placeholder instead, and puts the real value back where it is needed on the way in (the reply, the tool arguments).

The idea (strip keys, codes and card numbers before the cloud, swap back after the reply, treat tool results as untrusted data, keep an action log) comes from the public discussion around other assistants' safety layers. This is a design written from scratch for ERI; no code is taken from any other project.

### 945.1 What exists today (read on `origin/main`, 2026-12-15)

- **The LLM client is `assist/llm.py`.** `chat()` and `chat_stream()` both start with `assert_private_ok(model)` and both send to `settings().litellm_base` (`/chat/completions`). `_is_cloud(model)` (registry says paid / BYOK / paid provider) and `is_local_model(model)` (adds `CLOUD_MODELS` / `LOCAL_MODELS` from the environment) already classify a model. `turn_model(m)` marks the model the person picked for the turn (SPEC 73). This is the privacy gate of SPEC 826.7: it decides **whether** private material may go to a non-local model. It does not look **inside** what goes.
- **Several unrelated local `redact` helpers exist** (`agents/notes.py::redact`, `approvals_pkg/texts.py::redact_params`, `architect.py::redact`, `feedback/trace.py::redact`, `project_local.py::redact`, `tickets/report.py::mask_personal`). Each protects one output (a note, an approval card, a trace, a report). None sits on the model path, their patterns differ, and none is reversible. They stay as they are (see 945.11).
- **Other callers of LiteLLM bypass `chat()`**: `news/rank.py` (embeddings), `tools/image_gen.py` (image generation), `health.py` (a probe), `local_models.py`, `context.py` (`/model/info`, metadata only). The only ones that can carry person text to a provider are embeddings and image generation; 945.2 covers them.
- **Untrusted wrapping exists** (`untrusted.wrap_untrusted(source, text, note)`) and the attachment gate returns bounded extracts already wrapped. Tool output of long turns can be archived by id (SPEC 927).
- **Verified absent:** no code anywhere scans the outgoing `messages` for secrets or substitutes anything.

### 945.2 The egress point

**One choke point: `llm.py`, inside `chat()` and `chat_stream()`, right after `assert_private_ok(model)` and before `_payload(...)`.** A new module `assist/egress.py` exposes:

```
egress.prepare(messages, tools, model, *, person) -> Prepared(messages, tools, vault, report)
egress.restore(text_or_message, vault) -> same shape, placeholders replaced by values
```

`prepare` returns a **copy** of the messages (the caller's list, the stored turn and the trace keep the real text; only the wire copy is masked). `chat()` / `chat_stream()` build the payload from `Prepared.messages` and run `restore` on every reply piece (text, tool-call arguments, reasoning shown to the person). No call site changes signature: the filter is an implementation detail of the two functions, so a new feature cannot forget it, which is the same reason the privacy gate lives there.

**Who is filtered.** Egress policy is a property of the **provider/model**, with three values, `egress_policy`:

| value | meaning | default for |
|---|---|---|
| `exempt` | nothing is touched | local models (`is_local_model` true), the owner's own server models |
| `mask` | detectors run, placeholders substituted | every non-local model, **BYOK included** |
| `strict` | as `mask`, plus the optional broader detector set (945.3, "loose") and `block-with-ask` on a needed item | a provider the person marks so (e.g. a shared key used by several people, SPEC 200) |

The policy is stored per provider row next to its other settings (`model_registry` / `paid_models`), editable on the web Settings > Models page (settings are web-first). The environment switch `EGRESS_REDACTION` = `off | warn | mask | ask` (945.6) is the **install default** for providers that do not set their own. Local models are never touched whatever the switch says: the local path stays byte-identical (a test, 945.9).

**Other paths to a non-local model.** Embeddings and image generation call LiteLLM directly. Image generation sends the person's prompt; it goes through `egress.prepare_text(prompt, model)` when its model is non-local. Embeddings of person data are already local-only through the privacy gate; a cloud embedding model is not supported as a destination for private data and a test pins that (the gate refuses before egress would be consulted). STT/TTS are out of scope: they are not generative text.

### 945.3 Detectors and precision rules

The goal is **high precision on a short list**, not recall on everything that looks secret. A filter that masks ordinary words teaches people to turn it off. Every detector returns `kind`, `span`, `confidence`; only `high` is masked in `mask` mode, `medium` is masked only in `strict`, and `warn`/`block` use both.

| kind | rule (high confidence) |
|---|---|
| `key` | vendor prefixes with a length and charset check: `sk-`, `sk-ant-`, `sk-proj-`, `ghp_`/`gho_`/`ghs_`/`github_pat_`, `glpat-`, `xoxb-`/`xoxp-`, `AKIA`/`ASIA` + 16 upper-alnum, `AIza` + 35, `pk_live_`/`sk_live_`/`rk_live_`, `SG.`, `hf_`, `npm_`, `eyJ`-style JWT (three base64url parts, header decodes to JSON with `alg`). The list is data (`egress_patterns.json`), extendable without code. |
| `private_key` | `-----BEGIN ... PRIVATE KEY-----` through the matching `END` line (or to the end of the text if cut): the whole block is one item. |
| `auth_header` | `Authorization: Bearer|Basic|Token <value>`, `X-Api-Key: <value>`, `Cookie:` / `Set-Cookie:` values: the value is masked, the header name stays so the model still understands the request. |
| `url_token` | a URL whose query or userinfo carries `token`, `access_token`, `api_key`, `apikey`, `key`, `secret`, `sig`, `signature`, `password`, `code` (with 20+ chars of value), or `https://user:pass@host`: only the value is masked, host and path stay. |
| `password` | an assignment `password|passwd|pwd|secret|api[_-]?key|token = value` / `: value` / JSON/YAML/`.env` form, where the value is not a placeholder-looking word (`xxx`, `changeme`, `your_key`, `<...>`, `${...}`, `***`) and is at least 6 characters. Also the natural-language cue «password: ...», «mot de passe : ...», «la password è ...» (EN/FR/IT) followed by one token. |
| `otp` | **only near a cue word** within 60 characters, EN/FR/IT: code, OTP, one-time, verification, security code, 2FA, passcode, «code de vérification», «codice di verifica», «codice monouso», «ne communiquez jamais», «non condividere» ... and the value is 4-8 digits (or `NNN-NNN`), not a year, not part of a longer digit run. A bare 6-digit number is never masked. |
| `card` | 13-19 digits (spaces or dashes allowed between groups of 4) that pass **Luhn**, with a known network prefix range (Visa, Mastercard, Amex, Diners, Discover, CB). The CVV/expiry is masked only when it follows a masked card within 40 characters or carries a cue («CVV», «CVC», «cryptogramme», «scadenza»). |
| `iban` | country code + 2 check digits + BBAN, length matching the country's registry length, **mod-97 = 1**. Spaces/NBSP between groups accepted. |

*Medium (strict only):* long high-entropy strings (>= 32 chars, Shannon entropy over a threshold) next to cue words `key|token|secret`; a bare run of digits after a card cue that fails Luhn (typo).

**Precision rules.**
1. Context first: a pattern that is not self-describing (OTP, password value) needs its cue; a self-describing one (prefix + length, Luhn, mod-97) does not.
2. Validated checksums: Luhn and mod-97 remove almost all order numbers, phone numbers and invoice numbers.
3. Never inside code fences marked as the person's own source when the value is a documented placeholder; never a value equal to a known public example key.
4. Longest-match wins, no overlapping spans, one item per distinct value (the same key twice is one placeholder).
5. Input is capped (2 MB per message part; the rest is passed through un-scanned with a counter, never an unbounded regex run); no nested quantifiers; each detector has a time budget.

**False positives: the per-person list.** Settings > Privacy holds, per person: `never_mask` (exact values or a pattern, e.g. a public test card number they use in demos, their own public key id) and `always_mask` (extra literal strings or regexes, e.g. an internal ticket token format). Both are stored as values the person typed; the lists are matched against the **hash and shape**, and the UI never shows a masked value back in clear in logs. A masked item in a reply is shown to the person as the real value (they own it); the placeholder is what the model saw. A «that was not a secret» button on the audit line (945.7) adds the kind+shape to `never_mask` for that person.

### 945.4 Placeholders and reversible substitution

- **Form:** `‹kind:N›`, e.g. `‹secret:1›`, `‹otp:1›`, `‹card:1›`, `‹iban:1›`, `‹key:2›`. `N` is a per-turn counter by kind, **stable inside the turn**: the same value is always the same placeholder, in every message and tool result of the turn, so the model can refer to it. The characters `‹›` (U+2039/U+203A) are chosen because they are rare in real text; a pre-pass escapes any literal `‹...›` that already occurs in the input so a real string can never be mistaken for a placeholder.
- **Vault:** an in-memory map `{placeholder: value}` created by `prepare`, living in a `ContextVar` of the turn and dropped when the turn ends. It is **never logged, never written to the database, never put in a trace, a stored message, an approval card, a task record or a crash report**. A background task that outlives the request keeps its own vault in memory for the task's life only; if the process restarts, the placeholders in a stored conversation are simply opaque (the stored conversation holds the *real* text anyway, since only the wire copy is masked).
- **Multi-step turns:** the vault is kept across the model steps of one turn, so the second step (after a tool ran) sees the same numbering.
- **Restore in the reply:** every `delta` of the answer, every reasoning piece shown to the person, and the final message go through `restore` before leaving the LLM client. The person reads their real values.
- **Restore in tool arguments (so tools still work):** the tool-call arguments the model emits are restored **before** the tool is dispatched and before the approval card is built, so the tool receives the real value and the person approves the real action. Example: the person pastes `sk-test-XXXX...` and says «save this key in the vault as notes key»; the model sees `‹key:1›`, calls `vault_store(value="‹key:1›")`, the dispatcher restores it, the store gets the real key. The **approval card shows the masked form for the secret itself** (`sk-test-…XXXX`, first 7 and last 4 only when the kind is `key`; fully hidden for `otp`/`password`), never the full value, as the card text can be logged and shown on a second device.
- **A placeholder the model invents** (`‹secret:9›` not in the vault) is left as is and counted; a tool that receives an unrestored placeholder is told «unknown placeholder» rather than run with a literal string.
- **Placeholders in text the model writes for a third party** (a mail draft, a note): restored when the draft is stored for the person to review, so what the person sends is real. The mail/draft card shows the draft with kinds visibly flagged («contains a masked card number») before send.

### 945.5 Tool results, attachments, OCR, streaming, cost

- **Tool results** go through `prepare` like any message: they are part of `messages`. Results are additionally wrapped as untrusted data as today (`wrap_untrusted`); egress redaction happens **after** wrapping on the final text, so an instruction hidden in a result cannot ask the filter to reveal anything (the filter has no instruction input).
- **Attachments and OCR text** that reach the model as text go through the same pass; the attachment gate's bounded extracts are masked on the way out, not at the gate (the gate stays a security component, not a privacy one). **Images** sent to a vision model are not scanned in this spec (see 945.11): an image of a card goes as pixels. A person who needs that uses a local vision model; the privacy gate already refuses private images to non-local models by default.
- **Streaming.** The reply is restored incrementally. A placeholder can be split across chunks (`‹sec` / `ret:1›`): `restore_stream` keeps a small tail buffer (at most the longest possible placeholder, 16 characters) only while the tail could still be the start of a `‹` ... `›` token, and flushes it at end of stream or when it cannot match. No other latency is added to streaming. Tool-call argument fragments are restored once reassembled, before dispatch.
- **Token cost.** A placeholder is 3-5 tokens, usually shorter than the value it replaces (a key is 20-40 tokens), so masking is neutral or cheaper. The restore step costs nothing on the wire. A turn with no detections adds only the scan time.
- **Latency budget.** Scan budget **< 15 ms per 10 KB** of outgoing text and **< 150 ms per turn** on the server CPU, measured in the test plan; the scan is a single pass with prefilters (a cheap character-class test discards a text before any regex runs). Over budget: stop scanning, pass the rest through, count `egress.scan_truncated`, and in `ask`/`strict` modes fail **closed** for that turn (945.6) rather than silently send unscanned text.
- **Prompt caching** (SPEC 373): masking is deterministic inside a turn and the numbering is first-appearance order, so a stable prefix stays byte-identical between steps of the same turn. Across turns the vault is new, so a placeholder number can differ for the same value; this only matters for a secret that stays in the history, and costs one cache miss on those turns. Accepted.

### 945.6 Modes

`EGRESS_REDACTION` (install default) and `egress_policy` per provider (945.2); the effective mode is the provider's, else the install's:

| mode | behaviour |
|---|---|
| `off` | nothing is scanned. Allowed only for `exempt` providers by default; selecting it for a BYOK provider needs the person to confirm once in Settings («secrets will be sent to this provider») and is recorded. |
| `warn` | scan, send unchanged, show the person a notice «this turn contains 1 key and 1 card number, not masked» and write the audit line. For people who want to see before trusting. |
| `mask` | scan, substitute, send, restore. **Default for BYOK and every non-local model.** |
| `ask` (block-with-ask) | as `mask`, but when the **task needs the value itself in the model's hands** (a tool whose schema marks the argument `reveal: true`, or the model asks for the raw value: «I need the actual code to continue»), the loop stops and an approval card asks the person «Send this card number to <provider>?» with kind, last 4 characters and the provider; the answer is remembered for the turn only. A «no» continues with the placeholder. |

Because tool arguments are restored locally (945.4), `ask` is needed **only** when the model must *read* the value, which is rare (reading an OTP aloud to a person does not need the model to see it: it receives `‹otp:1›` and the reply is restored). Fail-closed rule: in `mask`/`ask`/`strict`, if the filter raises, times out, or its pattern file cannot be loaded, **the call is refused with `egress.filter_unavailable`** and the person is told; it never sends the unscanned text. In `warn` and `off` a filter error is logged and the call goes.

### 945.7 Auditing without leaking

One line per turn that had at least one detection, in the existing audit log: `{ts, person, turn_id, model, provider, mode, counts: {key: 1, card: 2}, restored: n, unknown_placeholders: n, truncated: bool}`. **Never** the value, never a hash of the value, never the surrounding text, never the placeholder-to-value map. Counts and kinds only. A dashboard line «3 secrets kept off the cloud this week» is built from these counts. `feedback/trace.py` and the turn trace record the **masked** wire messages when they record the model input at all (they already redact their own way); a trace never contains the vault.

### 945.8 Interplay

- **Approval cards.** Cards show the masked form of a secret (945.4). The card for an `ask` decision (945.6) is an ordinary approval card, with no new card type: kind, count, provider, last 4 characters. `approvals_pkg/texts.py::redact_params` keeps masking card text; egress reuses its card layout, not its patterns.
- **SPEC 927 (tool-output archive).** The archive stores the tool output **as the tool produced it** (real values, server-side) and the stub carries only the id. When `read_tool_result` returns the archived text to the model it goes through `prepare` again like any tool result. Placeholder numbering is stable across the archive because the vault is the turn's. The archive must never be written from wire (masked) text, otherwise a later read would return placeholders that no vault can restore: a test pins this.
- **Attachment gate.** Unchanged (945.5). The gate's «bounded extract, untrusted» contract stays; masking happens at the LLM client.
- **TOOL_PACKS (SPEC 180.9).** Pack loading changes the `tools` array; tool **schemas** are not scanned (no person data), tool **descriptions** are static. Argument restore applies to dispatched calls in all `TOOL_PACKS` modes (off, dispatch, native) because it is in the loop before dispatch, not in the pack code. A tool marked `reveal: true` in its schema is the only way to have `ask` triggered by a tool; packs need no change otherwise.
- **Privacy gate (826.7) and `sensitive_tool` (73.9).** Untouched and upstream: finance and health tools stay refused on non-local models unless the install allowed cloud. Egress redaction is the second line **after** the gate allowed the call, never a replacement for it: a person who allowed cloud for private data still gets secrets stripped.
- **Identity.** See 945.10.

### 945.9 Tests

- **Corpus of invented secrets** `tests/fixtures/egress_corpus/`: hundreds of generated positives per kind (fake keys with the real prefixes and shapes, `sk-test-XXXX...`, Luhn-valid test card numbers from the public test ranges, IBANs generated with valid mod-97 for several countries, OTP sentences in EN/FR/IT, JWTs with an invented payload, PEM blocks of a throw-away invented key, URLs with tokens, `.env` fragments) and a **negatives** set of the same size: order and invoice numbers, phone numbers, dates, years, 6-digit zip+codes without a cue, version strings, UUIDs, git SHAs, hashes, sample code with placeholder values, prose that says «password» without a value. Everything is invented; no real secret and no personal data in the repository.
- **Targets** (a CI gate on the corpus): recall >= 0.98 for `key`, `private_key`, `auth_header`, `card`, `iban`; >= 0.90 for `otp` and `password` (cue-dependent, a stated trade-off); **precision >= 0.995** on the negatives overall, no kind below 0.99. A change that lowers either fails CI.
- **Round trip:** for every positive, `restore(prepare(x)) == x` byte for byte, including repeated values, overlapping candidates, a value inside JSON inside a tool result, and non-ASCII text.
- **Fuzz:** random strings and mutations of the positives (split, concatenated, wrapped in markdown/HTML/JSON, with zero-width characters and NBSP) must never raise and never exceed the time budget; 1 MB pathological inputs complete in a bounded time; a literal `‹secret:1›` in the input survives untouched.
- **Streaming:** the same reply cut at every byte offset (and at UTF-8 boundaries) restores identically to the unsplit one.
- **«Nothing leaves» test.** The HTTP layer used by `llm.py` is replaced by a recorder. A scripted turn feeds the corpus through every entry (user text, a tool result, an attachment extract, an OCR'd page, a reasoning step on the second model call) with a non-local model and a `mask` policy; the test asserts that **no byte of any invented secret appears anywhere in the recorded outgoing request(s)** (all steps, headers and body), that the same turn on a local model is **byte-identical to today's request**, that a tool called with a placeholder reached the tool with the real value, that the audit line contains no value, and that a forced detector exception in `mask` mode makes the call fail with `egress.filter_unavailable` and records **no** request.
- **Unit tests** per detector with its positive/negative table; per-person allow/never lists; the `ask` card flow; the two non-`chat()` paths (image prompt, embeddings refused).
- **Not verifiable in CI, to do by hand before the default flips:** a real BYOK turn against one provider with a deliberately fake key, reading the provider-side log if it offers one.

### 945.10 What is NOT masked on purpose, and the identity question

**This is a secrets filter, not an anonymiser.** Names, e-mail addresses, postal addresses, phone numbers, dates of birth, employers, health words, amounts, places are **not** masked. A model that cannot see «Marie» cannot help write a mail to Marie, and reliable PII detection across EN/FR/IT is a different, much noisier problem. A person who does not want their identity to reach a provider uses a local model for that turn or work; the privacy gate and `sensitive_tool` already steer finance and health that way.

**Relation to pseudonymisation (the open identity question).** The vault and the placeholder machinery are deliberately generic: a later slice could add a `person`/`address` kind with the same swap-back, which would be a pseudonymiser. It is **not** part of this spec because (1) the cost of a wrong guess is high (a name turned into a placeholder in a legal text changes its meaning), (2) swap-back of names is only safe where the model's output is a draft the person reviews, and (3) the risk it addresses differs: secrets give an attacker access; identity gives the provider context. If the owner wants it, it is its own SPEC reusing `egress.prepare` as the hook, with its own per-kind modes. Nothing here blocks it and nothing here pretends to be it.

Also not masked: the person's e-mail in `From`/`To` headers; private IP addresses and hostnames; file paths; amounts and transaction descriptions; the last 4 digits of a card on a statement when no full number is present; public API key ids that carry no secret (`AKIA` is masked, a bare account id is not).

### 945.11 Not done on purpose

- **No PII/NER anonymisation** (945.10).
- **No image scanning.** Pixels with a card on them are not read; the answer is a local vision model (945.5).
- **No replacement of the local `redact` helpers.** They protect different outputs (notes, cards, traces, tickets) and have their own tests. A later clean-up may make them call the shared pattern file; it is not part of these slices (a refactor with no user gain, risky to behaviour).
- **No masking for `exempt` providers**, and no server-side proxy filter in LiteLLM: ERI owns the policy, the vault and the person; LiteLLM never sees the vault.
- **No persistence of the vault and no recovery of masked values after a restart.**
- **No secret *storage* feature.** This only keeps secrets off the wire; where a person keeps secrets (Infisical, the vault tool) is unchanged.
- **No rule that a masked reply is «safe»**: if the model's reply itself contains a new secret it invented, nothing is done.
- **No filtering of what the *provider* returns beyond restore**; model output is untrusted as always (SPEC 927 / `wrap_untrusted` already treat tool results so).

### 945.12 Slices

Each slice is a small, independently mergeable PR; flags off by default except the pure code that is not reachable from any call.

1. **`egress.py` core + corpus**: detectors, patterns file, `prepare`/`restore`/`restore_stream`, the corpus fixtures and the recall/precision CI gate. Not wired anywhere; no flag (unreachable). Safe to merge on its own.
2. **Wire into `llm.chat`/`chat_stream`** behind `EGRESS_REDACTION` (default `off`; `warn` available) and the `exempt` rule for local models; the «nothing leaves» recorder test; the local-path byte-identical test; the audit line (counts only).
3. **Tool-argument restore and the vault life-cycle**: restore before dispatch and before the approval card, card masking rule, unknown-placeholder handling, the 927 archive guard test. Same flag.
4. **Modes `mask` / `ask` / fail-closed**, `reveal` marker in tool schemas, the `ask` approval card; the install default flips to `mask` **only for BYOK providers** (the person's own consent to a provider already exists there) and stays `off` elsewhere until slice 6.
5. **Settings UI** (web): per-provider `egress_policy`, per-person `never_mask` / `always_mask`, the «not a secret» button, the weekly counter. Clients show the notice of `warn`.
6. **Other paths and flip**: image-generation prompt, `strict` set (medium detectors), owner review of the first weeks of counts; then the install default becomes `mask` for every non-local model.

### 945.13 Owner decisions (2026-12-15: the owner accepted ALL three recommended defaults below)

1. **BYOK default: `mask` straight away, or `warn` for the first weeks?** Recommended: `mask` from slice 4 for BYOK (the whole point is that nobody has to opt in), `warn` available in Settings for people who want to see first.
2. **Does the person see the real value in the reply, or the placeholder?** Recommended: the real value (they own it, the model never needed to), with a small «masked before sending» badge on the turn so the filter is visible, not magic.
3. **OTP recall vs precision.** Recommended: cue-word only (precision first, 945.3), and accept that an OTP pasted with no cue travels; revisit with the counters after slice 6 rather than widening now.

### 945.14 Related pending item: «voice in noise» (to verify, not designed here)

Speaker verification already exists on Android (`SherpaSpeakerVerifier`, `apps/brain-android/androidApp/.../assist/voice/speaker/`, used by `SpeakerVoice.kt`). Before designing anything, verify:

1. Is the verifier on **every** voice path: the side-button Assist, the in-app mic, the wake word, **Android Auto** (ERI Chat), and the server-side voice WebSocket, or only some?
2. What happens on a **reject**: dropped silently, a spoken «not recognised», a fallback to a typed confirmation? Is it different when the phone is locked or in the car?
3. **Thresholds**: where the cosine threshold lives, whether it is per person or global, whether it was ever measured with road/kitchen/TV noise and with a second family voice, and the false-accept/false-reject numbers.
4. **Enrolment UX**: how many seconds, in what noise, can it be redone, is the embedding stored only on the device, can a person delete it, what a household with two people does.
5. The **model licence** (the sherpa-onnx speaker model: its licence and the terms of its training data) against the AGPL/MPL position of the repository and the app stores.
6. Whether noise is a problem of **verification** or of **transcription** (STT on a noisy turn): measure which one fails before choosing a fix; this spec does not pick.

### 945.15 Extension of the secret card (owner request, 2026-12-15)

The «secret card» pattern already exists (SPEC 838 §9-§18; `assist/secret_card.py`, the `secretcard` panels in the shared Kotlin `chatui` and the web chat): the person types a secret into a card whose field goes straight to the host's secret store, **never through the model, the history or the logs**. This section makes egress redaction an **extension of that pattern**, not a parallel mechanism:

1. **Pasted secrets in the text box.** When a detector of §945.3 (high-precision classes only: vendor key prefixes, private keys, bearer tokens, JWT) fires on the person's OWN message **before** it is sent, the client (ERI Chat, ERI Code, QuERI, web) offers the secret-card flow: «This looks like a secret. Keep it safely instead of sending it?». Accepting moves the value into the card's field (nothing is stored by the client), removes it from the draft and inserts the stable placeholder; declining sends the text as typed, and the egress filter of §945.2 still masks it for non-local models.
2. **Never in the history.** The conversation stores the placeholder, never the value, in both cases where the card is used; the value reaches only the secret store (or, for a one-off use in a tool call, the turn's in-memory vault of §945.4).
3. **One detector set, one corpus.** The client-side prompt and the server-side filter use the same detector definitions and the same invented-secrets corpus (§945.9), generated into the Kotlin and web clients the way the other shared contracts are; the client prompt is advisory, the server filter is the guarantee.
4. **Check before building (not verified here):** in which surfaces the secret card exists today (ERI Chat Android/iOS/web, ERI Code, QuERI) and whether a pasted secret already triggers it or only the agent's own `request_connector_setup` does. The slice that wires the draft prompt (new slice 5b, after slice 5) starts with that inventory and fills the gaps surface by surface.
