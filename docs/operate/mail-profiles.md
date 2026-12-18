[Index](README.md)

# Mail profiles: what each assistant address is for

An install can give the assistant several mail addresses, each with its own **profile**: a purpose, a prompt, a short list of read-only tools,
a reply mode and a set of triage actions. Everything is configuration, edited in *Settings → Services → Mail profiles* (and, per project, on the
project page). The repository contains no address: `brain-assist/presets/mail-profiles.example.json` uses `example.org`.

Design and contract: [SPEC §845](../brain-assist/spec/0845-mail-profiles.md). Safety knobs of the underlying job:
[mailbox-connect.md](mailbox-connect.md#assistant-mailbox-auto-reply-safety-knobs). Attachment handling: the sandbox design (SPEC §844).

## Turning it on

1. Operator, in the environment (or, as an administrator, in Settings > Connections > mail profiles > Assistant mailboxes, which lists only the
   mailboxes of the host's own config and asks for a confirmation on every change; a variable set in the environment wins and locks that block):
   `MAIL_AUTOREPLY_ACCOUNTS=assistant,assistant-docs` (names in the himalaya config; `MAIL_AUTOREPLY_ACCOUNT` still works for
   one). The web page can only *choose among these*: it can never point the unattended sender at a person's mailbox.
2. An owner (`MAIL_PROFILES_OWNERS`, else `MAIL_OWNERS`/`OPS_OWNERS`, else the primary user) signs in with their own session and adds profiles. Tokens,
   agents, MCP clients and the LAN break-glass cannot edit them. The profiles hold no secret.
3. The master switch stays `MAIL_AUTOREPLY_MODE`: anything but `live` is a dry run that sends and writes nothing, whatever the profiles say.
   While no profile exists the job behaves exactly as before.

## What a profile has

| Field | Meaning |
|---|---|
| `preset` | `repo_support`, `collaboration`, `inbox_archive` or `custom`: the ceiling of tools and actions, and the defaults |
| `address`, `account` | the address served and the assistant mailbox it arrives in |
| `project_id` | optional: the project this address belongs to (see below) |
| `prompt` | extra instructions, up to 2000 characters. They are **added** to the fixed base prompt, which is placed first and restated after them. A prompt that tries to drop the signature, add recipients or override the rules is refused when saved |
| `tools` | allowlist of read-only tools: `repo_search`, `code_graph`, `faq_spec` (within the preset's ceiling) |
| `reply_mode` | `draft` (the owner approves), `auto`, `notify_only` |
| `limits` | per day, per hour, per sender per day, hours between replies in one thread |
| `triage` | switches for each action the preset offers |
| `use_allow_list` | answer only senders on the allowed list |

The signature «AI assistant» is not a setting: the code adds it to every reply, draft included.

## Who the sender is

- **Blocked** always wins, over trusted and allowed.
- **Allowed** (optional, per profile): when a profile uses it, only those senders are answered.
- **Trusted**: authenticated senders you vouch for. Their attachments skip the *opening* sandbox but are **always antivirus-scanned**; a scanner without an
  antivirus-only mode runs the full pipeline for them, and a verdict without a scan is never accepted. Trust changes nothing else (no extra tools,
  no other recipient).
- **Spam**: a header score threshold (`X-Spam-Score`), a link-count threshold and an optional model verdict. Every discard is logged with reason and sender
  *domain* only, and the owner gets one daily summary.
- Sender authentication is fail-closed, as for the single-address job.

## Which profile a mail gets

By the mailbox it arrived in. If several profiles share one mailbox, by the **topmost** `Delivered-To` / `X-Original-To` stamped by your own MX.
A `To:` header is written by the sender and is never used. A mail that matches none is held (logged as `profile ambiguous`), never given the more
capable profile. The simplest safe setup is one mailbox per address.

## Presets and triage actions

Actions are run by the server from the model's JSON verdict. The model cannot call them and cannot call any tool outside the allowlist.

**repo_support** (read-only: repository search, code graph, FAQ/spec)
- *answer_technical*: answer a technical question on the merits, citing files.
- *ack_bug*: acknowledge a serious bug report; say so if the assistant could confirm it, and thank the reporter.
- *create_task*: create a task in the configured work space and project with a **sanitised summary** (no URLs, addresses or phone numbers, capped; sender
  domain only; the raw mail is never copied).
- *notify_owner*, and *request_code_plan* (below).

**collaboration**: *qualify* (follow-up questions to the sender), *notify_owner*, *notify_now* (at once when the proposal is already clear).

**inbox_archive**: *archive_attachments*: a file the sandbox accepted is filed into the documents with provenance (profile, sender domain, hash,
mailbox, message). From a trusted sender at once; from anyone else it waits for the owner (`/v1/mail/profiles-archive/{id}/confirm`), and the
file goes through the whole pipeline again, because confirming does not make a file safe.

**In doubt**: if the model is unsure, the code runs only `ask_owner`: a notification with the question. No reply, no task, no archive.

### ERI Code planning from a task (contract)

With *request_code_plan* the job creates the ticket with the label `eri-plan-requested` and tells the owner to choose «Prepare a plan» on it. That
action (`tickets/eri_work`) opens a separate ERI Code session on the project's repository, from the owner's own client and code permission, and
comments the strategy in the ticket. The job never opens a session itself: a background job must not bypass that permission.

## Projects

A profile can be tied to a project (`project_id`); several profiles (several addresses, different prompts and tools) can share one project. A bound
profile reaches **only that project's material**: the scope is read from the profile by the server and passed to every retrieval backend as a keyword
the model cannot set; any `project_id` the model puts in a tool call is dropped. There is no tool for memories, notes, personal documents, tasks or
mail, so nothing personal of a project member is reachable from a mail run. The default repository backend resolves a bound profile to *its project's*
checkout only (`MAIL_PROFILES_PROJECT_ROOTS`, a JSON map `{project_id: path}`); an unknown project gets nothing, not the global checkout. Profiles without a
project use `MAIL_PROFILES_REPO_ROOT`. Tests: `brain-assist/tests/test_mail_profile_run.py` (project scope, two profiles/two projects).

## Example

```json
{"profiles": {"support": {"preset": "repo_support", "enabled": true, "address": "support@example.org", "account": "assistant",
  "project_id": "example-project", "reply_mode": "draft", "tools": ["repo_search", "faq_spec"],
  "prompt": "Answer in the sender's language and link the documentation page.",
  "triage": {"answer_technical": true, "ack_bug": true, "create_task": true, "notify_owner": true},
  "ticket": {"space_id": "space-1", "project_id": "example-project"}}},
 "lists": {"trusted": ["partner@example.org"], "blocked": ["spam.example.net"], "allowed": []}}
```

## Audit and where things live

- Store `MAIL_PROFILES_STORE` (default `/data/mail_profiles.json`), state `MAIL_PROFILES_STATE`, audit `MAIL_PROFILES_AUDIT` (JSON lines: profile changes,
  discards, drafts, replies, tool calls and refusals, tasks, archives, notifications; never a subject or a body).
- API: `GET/PUT/DELETE /v1/mail/profiles[/{id}]`, `PUT /v1/mail/profiles-lists`, `PUT /v1/mail/profiles-spam`, `GET /v1/mail/profiles-audit`,
  drafts under `/v1/mail/profiles-drafts`.
- Rollback: delete the store file; the job returns to the single-address behaviour.

## Not built yet

- Himalaya lists attachment *names*; nothing downloads their bytes, so the default source reports every attachment `not_opened` and nothing is archived.
  Plug an `AttachmentSource` (and, for the sandbox, the `attachment_gate` adapter) to enable it.
- A documents adapter for `ArchiveSink` (the default stores nothing and says so).
- The default tool backend is a plain read-only checkout search; swap in the code-graph service through the `ToolBackend` interface.
