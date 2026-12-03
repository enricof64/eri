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

**Exactly where the check runs today:** coding-session summaries, document distillation, triage and auto-tagging
(mem0-ingest), and graph extraction. The remaining background jobs are being classified; until then they use the role's model
without the check. Details and the role table: SPEC 826 and [model-names.md](model-names.md).
