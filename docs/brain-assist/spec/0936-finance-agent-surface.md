## 936. ERI Finance: the agent surface for the bank side (2026-12-14, branch `feat/finance-agent-surface`)

Slice A of the native-migration program. Gives the Finance agent (in chat) the things the owner's own token can do today only through the hidden routes of SPEC §919/§920 and the
statement upload of the apps: list providers and banks, start and finish a bank link, adopt an existing bank session, add an account by hand, import a statement the person attached to
the chat, sync now, and write the household split. Every write is a phone card of the existing kind `finance_write`; the reads need no approval. Works in **both modes**
(native and wrapper): the tools need only the native store of the finance service, never the person's mode; for a person whose bank data comes from the external workflow the status says so (and points to `conti_bancari`), sync-now says ERI cannot trigger it, and the link tool says to adopt that session instead of asking a second consent (it can end the workflow's session on some banks). **Off by default**: the writes follow `FINANCE_WRITES_ENABLED`
(and `FINANCE_VIEW_ENABLED`); nothing was deployed and no bank, provider or finance service was called while writing it.

### 936.1 Tools (brain-assist, `assist/finance_agent_tools.py`, registered from `main.py`)

Each tool validates, takes the person from the signed session, and puts a `finance_write` card (frozen arguments, the same nonce / biometric / expiry flow, never auto, never batched,
`FINANCE_WRITES_PER_HOUR` shared with the apps) in front of them, then **ends with a sentence that nothing was done yet**. A spaces or unrestricted token, a secretary or a channel token
gets nothing. The tools are outside `CANONICAL` and the packs: they are offered through the agent's tool allow-list (slice E, SPEC §937). On a non-local model they are refused like every finance tool (SPEC 73.9, `llm._SENSITIVE_TOOL`).

| Tool | Card op | What it does |
|---|---|---|
| `finance_link_start(institution_id, country, provider?)` | `start_link` | link a bank; the consent address is never given to the model (read once by the person's own client, §919) |
| `finance_link_complete(callback_url? / state, code, connection_id)` | `complete_link` | finish a link from what the bank sent the person back with; the code is not echoed |
| `finance_adopt_session(session_id, institution_id?, provider?)` | `adopt_session` | take over an existing bank authorisation, no new consent (SPEC §932/§933) |
| `finance_add_account(name, kind?, currency?, balance?)` | `add_account` | an account with no feed |
| `finance_import_statement(account, attachment?, format?)` | `import_statement` | statement from a chat attachment (936.2) |
| `finance_sync_now(account?)` | `sync_now` (new) | fetch the latest bank movements through the call guard (936.3) |
| `finance_split_write(action, ...)` | `split_write` (new) | `propose_rule`, `agree`, `set_income`, `add_expense`, `remove_expense`, `settle`, `reopen` (936.4) |

Read side, **OpenAPI GETs of the finance service** (operation ids for the agent's allow-list, `oapi__finance__…`): `native_status` (mode, providers, bank connections with state and consent end,
accounts with their **Id**, freshness and, for a bank feed, today's call budget and when it may run again) and `native_institutions(country, provider?, q?)` (the Ids the link tool needs).
Counts, names and dates only: no account number, uid, mask, address, code or payload. They are marked connector-optional, so a person without Wealthfolio can use them.
They are registered on the app itself (`status_routes.install`), not through `include_router`: the connector-optional marker is derived from the app's own routes.
`native_parity` of the plan is **not** here: it belongs to the history slice (SPEC §934).

### 936.2 The attachment bridge (`assist/attachment_bridge.py`)

A chat attachment reaches the finance service as its **original bytes**, never re-typed by the model: the session's copy (ten minutes), else the stored copy of this conversation. The reference is `#n`, an
id prefix or a file name (nothing when only one file is attached). Only csv/tsv/txt/ofx/qfx/qif and other text files up to 5 MB; a picture or a PDF is refused with what to ask the person for.
The bytes take the existing path of the apps: the finance service reads them read-only (`statement/check`), the file is staged 0600 with its sha256, the card shows the rows and date range, and the
executor sends the file back with that sha256 (a different file under the same card is refused). Statements are not run through the attachment gate here, exactly as the apps' upload (the person's own file).

### 936.3 Sync now (finance-agent `view/sync_routes.py`, hidden)

`POST /app/view/v1/native/sync/check` is a **dry run** (no bank call, nothing written) and `POST /app/view/v1/native/sync` the run; both call `native.sync.sync_all` with the call ledger of SPEC §932, so a run
is refused or trimmed exactly as the daily job would, a second run the same day is a no-op, a 429 keeps the connection blocked, and no request ever carries a PSU header. The tool asks `check` first: when
the guard would make **no** call it answers in plain words (`blocked`, `daily_budget`, `already_synced_today`, `external_consumer`, `endpoint_not_allowed`, `ledger_unavailable`, `min_interval`, `rate_limited`,
`consent_expired`) with the time it may run again, and asks **no card**. No ledger = no bank call. `account` syncs that account's whole connection (a provider session covers all its accounts) and the card says so;
a manual account is a clear 422; with the native store off the tool says the data comes from the external workflow that ERI cannot trigger (wrapper). The raw ledger is fed as the daily job does it.

### 936.4 The split writes need cards (conflict with SPEC §920)

§920 says its writes need no approval (they move no money and act on the caller only). The owner's decision for this slice is that **every agent write is a card**, so the agent's split writes ask one; the screens'
direct routes (§920) are unchanged. `agree` and `settle` read the current rule `rev` / balance `id` **on the server** at the moment of the request and freeze them on the card (the model's own value is ignored), so a rule
or balance that changed meanwhile is refused by the finance service instead of being approved blind; the card for `settle` lists who pays whom.

### 936.5 Interface notes for the other slices

- **Slice E (SPEC §937)**: the tool names above and the operation ids `native_status`, `native_institutions` are the contract for the allow-list, the prompt and the routing evals; three registry lists were extended
  (`test_idempotency_declarations`, `test_eval_coverage`, `undo_log.NO_EFFECT`), E's tools join the same lists. A read-only setup tool is not in `llm._SENSITIVE_TOOL`; the finance writes here are.
- **Slice B (`finance_writes.py`)**: the ops `sync_now` and `split_write` live in `finance_agent_tools.execute_approved`, which re-registers as the `finance_write` executor and hands every other op back to
  `finance_writes.execute_approved`; once both slices are merged they can be folded into one table of ops (the module is imported by `main.py` after `finance_writes`, so the order is fixed).
- **Slice F** (`budget.budget_status`, `sync_all`, `ConnectionPolicy`) is used as it is; nothing in it changed.

### 936.6 Tests and what is verified

`finance-agent tests/test_native_agent_surface.py` (13, run on both write backends) and `brain-assist tests/test_finance_agent_tools.py` (27) with fake transports, a memory store and ledger and invented data: the status and
listing, the connector-optional marker, the guard on every deferral code, one run then `already_synced_today`, the 429 block, no ledger, foreign / manual accounts; each tool's card payload, nothing before the approval,
executor routing, forged or foreign cards, switched-off writes, the attachment bridge (live copy, stored copy and refusals), wrapper-mode use, and that no model-facing result holds an address, a code or a card id.
**Not verified**: any live call (Enable Banking, Powens, a bank, Wealthfolio, the finance-agent or brain-assist containers), the card as rendered in a client, the raw-ledger branch of
sync-now against a real store. **Open, first**: a link started from the chat cannot be finished from it. After the approved `start_link` card the address waits under the approval id (15 minutes) and only `GET /v1/finance/view/link/{approval_id}` reads it,
and the web Data tab asks only for the links it started itself. So `finance_link_start` tells the model to say plainly that the person must link the bank from ERI Finance, Data tab; the client change that closes it is small
(after an approved inline `finance_write` card with verb `start_link`, GET `link/{approval_id}` once and open the address). Also open: a pasted callback address keeps its one-time code in the chat history (it is blanked only from the approval row);
the PDF/screenshot statement is not imported.
Known from the stacked base: running `test_native_budget.py` then `test_native_provider_per_connection.py` fails the two `adopt ... 501` tests (F's module now exists, so B's "operation absent" case no longer holds): a base issue, not touched here.
Follow-ups: the ledger schema is created lazily from a GET; a connection with no bank name would show its session id in a sync line; a card approved after the daily job already ran says «Synced» with 0 new movements.
