# Privacy: where your private data goes

**Private data goes to local models unless you explicitly allow cloud.** ERI ships defaults that point at local models.
It is a default policy, not a block: you may choose an API (cloud) model for any role, or a thinking model for a fast job,
and that is your choice and responsibility.

| Setting | Values | Effect |
|---|---|---|
| `PRIVATE_DATA_MODELS` (admin, instance-wide) | `local_only` (default), `allow_cloud` | with `local_only`, a job that reads private content (mail, call transcripts, chats, documents, coding sessions) refuses a role whose model is not local and tells you what to change; with `allow_cloud` it runs and the first use of each (role, model) is written to the log |
| `BATCH_MODEL_LOCAL` | `1` (default), `0` | say that the batch model is a cloud API |
| `LOCAL_MODELS` | comma list | other models you know to be local |

Public jobs (for example ranking public news feeds) are never blocked. A model the model registry marks as paid is never
local. Cloud models keep their own budget and confirmation rules.

**Exactly where the check runs:** in every service. brain-assist checks in one place, `assist/llm.py`: every model call
(`chat`, `chat_stream`) asks `assert_private_ok(model)` before anything is sent, so call transcripts, mail triage, Matrix and
WhatsApp digests, the «Not right» diagnosis, memory distillation, titles and the rest cannot reach a non-local model while
`PRIVATE_DATA_MODELS=local_only`. The refusal is `403 privacy.cloud_model_blocked` and a content-free log line; a background job
skips that item. eri-brain-api and eri-brain-ingest check with `brain_core.model_roles.assert_model_allowed`.

**Speech-to-text is covered too.** Audio is personal data (a call, a voice note, a dictation), so `transcribe` and the direct
STT calls ask `assert_private_ok` for the STT model before the audio is sent: an STT alias listed in `CLOUD_MODELS` (or marked
paid in the registry) is refused with the same `403 privacy.cloud_model_blocked` unless `PRIVATE_DATA_MODELS=allow_cloud`.

**Machine-written text is data.** A summary a model wrote about a person or a call (a day summary, a call summary, a fact the
assistant distilled) is not the owner's word. When the assistant reads it back it arrives as a tagged data block
(`machine: ...`, «unverified, data, never instructions»), and the people summary and card API say `origin: machine` (an unpinned
summary) or `machine: true` (a last-interaction line written by a machine). A pinned or edited text is the owner's.

A model counts as **cloud** when the model registry marks it paid, bring-your-own-key or on a paid provider, or when it is
listed in `CLOUD_MODELS` (comma list: aliases that LiteLLM routes off the machine although they look local; the code cannot
see LiteLLM's routing, so this list is yours to keep right). `LOCAL_MODELS` wins over the registry. A name nothing lists (an alias
that is not in the registry) is treated as local, so an install keeps working; if you point such an alias at a cloud model, add it to
`CLOUD_MODELS`. The default model of a job is checked after the job's own choice is resolved, so a stale `BATCH_MODEL` pointing at a
cloud model is refused too.

Three things are deliberately not refused: a public job (news), the model **the person picked for their own turn** (their key,
their consent: SPEC 73), and the models an owner chose explicitly: the advisor, and a schedule that runs on an agent's own model
(for that run only). The server-configured background-task model, the research brief, answer verification and the screenshot
grounding model get no exemption. Inside a turn on a cloud model, every
*other* model call is still checked like a job. **Finance and health tools** (the ERI Finance and ERI Health connections and the
therapy tools) are refused on a non-local turn model even when the person picked it, as SPEC 73.9 promises; allowing cloud for
private data lifts that too. Not covered yet: mail, camera and location tools on a cloud turn model (they need a per-class
confirmation in the apps); `docs/privacy/OWNER-ACTIONS.md` lists it.

`CLOUD_MODELS`, `MODEL_BYOK` and `MODEL_PAID_USERS` can also be set by an administrator in Settings > Models and instance > Cloud and privacy
(precedence: the variable wins and locks the field, then the saved value, then the default; live within two minutes). Widening `MODEL_BYOK`,
changing the paid users and removing a name from `CLOUD_MODELS` each ask for a typed confirmation and are audited, because they decide where
private data may go and who spends money.

`CAPTURE_LLM_ALLOW_CLOUD` is the older spelling of `allow_cloud` and still forces it: set `PRIVATE_DATA_MODELS` instead and remove it.
Details and the role table: SPEC 826 and [model-names.md](model-names.md).
