## 866. Google Workspace through Google's MCP servers, read only: `GOOGLE_ACCESS` (2026-12-11, branch `feat/google-mcp-access`)

Google announced on 2026-11-24 that from **2027-02-01** AI agents and similar tools must reach Workspace data through Google's official remote
MCP servers (or the Workspace CLI) instead of calling the REST APIs directly, and that REST calls made by agents fall under Standard-tier quotas
(about 5,000 requests per day per project per product), with paid tiers from **2027-04-01**. This section gives the agent-facing Google tools a
second road to the same data, switchable by one env, and changes nothing else: same OAuth connection (§824, §862), same read-only promise, same
text for the model.

### 866.1 Contract

- **`GOOGLE_ACCESS` = `rest` | `mcp` | `auto`** (brain-assist, default `rest`). `rest`: exactly the behaviour before this section. `mcp`: Google's MCP
  server only; a failure is told to the person and there is no REST fallback. `auto`: MCP first; on a connection failure, a 401/403 or an
  «API / MCP service not enabled» answer, one WARNING line (`google-access: drive over MCP failed (mcp.auth: ...): falling back to REST`) and the REST client.
  `auto` can therefore be switched on before the owner has finished the Cloud steps: it costs one failed call per operation until they are done.
- **Who uses it:** `drive_search`, `drive_read` (§862) and, on a Google-connected mailbox (§824), `mail_search` / `mail_read` (the
  `GmailApiBackend.envelopes` and `.read` calls). Nothing else changes road: attachment bytes (`mail_save_attachments`), `history.list`, the peeks used to
  draft a reply, and the bulk metadata scans of mail triage stay REST (the Gmail MCP has no attachment download, and a triage scan is one request per
  message). The background Drive indexing of mem0-ingest is a separate switch (866.5).
- **Endpoints** (Streamable HTTP, OAuth 2.0 Bearer access token on `tools/call`; `tools/list` answers without a token): Drive
  `https://drivemcp.googleapis.com/mcp/v1self`, Gmail `https://gmailmcp.googleapis.com/mcp/v1self`. `v1self` is Google's endpoint for hosts WITHOUT form
  elicitation, which is what ERI is; `GOOGLE_MCP_VARIANT=v1` selects the primary endpoint (it may show more shared items, and then asks for approvals ERI declines).
- **The token** is the SAME per-person access token the REST clients already get from mem0-api (`/v1/internal/google/{drive,mail}/<user>/<account>/token`),
  sent only in the `Authorization` header. Never logged, never in an error text, never given to the model. A 401/403 from MCP renews it once.
  The OAuth client must be a user-delegated client marked «Use this client for an AI-powered agent» (docs/operate/google-drive.md); no Dynamic Client Registration is involved.
- **Read only, enforced twice.** The tools that can be called are an allow-list (`google_mcp.READ_TOOLS`): Drive `search_files`, `read_file_content`, `get_file_metadata`;
  Gmail `search_threads`, `get_thread`, `get_message`, `list_labels` (all `readOnlyHint` in Google's own `tools/list`). A name outside it is refused before the network.
  A test fails if a write tool name (create, send, label, trash, share, filter...) appears in the modules.
- **Approvals.** The client does not declare the elicitation capability. If a server asks for a human approval anyway, the request is **declined**, the call fails
  with «Google asked for a human approval for this action: ERI cannot give it, nothing was done», and in `auto` it is **not** retried over REST: the gate is Google's.
- **Mapping, so the model-facing text does not change.** Drive: MCP `title/viewUrl/ownerName/fileSize` → the REST dict `tools/drive.py` already formats; `drive_read` keeps
  its rule (text only for Google-native files and `text/*`/JSON/XML; PDFs and Office files show details and the link), though over MCP the text of a Sheet is
  Google's natural-language rendering, not CSV. Gmail: `search_threads` (`THREAD_VIEW_MINIMAL`) → `himalaya.Envelope` per message, newest first; `get_message`
  (`PLAIN_TEXT`) → `himalaya.Message`. The attachment flag in a list comes from the thread view when Google fills it. A folder becomes search words (`in:inbox`,
  `label:"..."`, quotes and backslashes stripped: a label name cannot add operators). Tool results are somebody's data: the tools wrap them as untrusted as before.
- **The client** (`assist/google_mcp_client.py`) is a minimal JSON-RPC 2.0 client over httpx (the `mcp` SDK is not a dependency; the §19 client of user-connected servers
  drops the 401/403 body and serves arbitrary hosts). HTTPS only, hosts `drivemcp.googleapis.com` / `gmailmcp.googleapis.com`, paths `/mcp/v1` and `/mcp/v1self`; no redirect is
  followed; 30 s timeout; the body is read as a stream and dropped past 8 MB; JSON and SSE answers; a session id is kept and the server is initialised once if it asks.
  A file's text is clipped at 1,000,000 characters, a mail body at 200,000.

### 866.2 Errors

`McpUnavailable` (connection, timeout, 429, 5xx, redirect, malformed or oversized answer), `McpAuthError` (401/403: no token, scope missing, or the client is not marked
«AI-powered agent»), `McpNotEnabled` (403 `SERVICE_DISABLED` or «API has not been used in project»), `McpToolError`, `McpApprovalRefused`, `McpToolNotAllowed`.
`auto` falls back on the first three only. In `mcp` mode they reach the person as the tool's usual error (`DriveError` / `GmailError`) with what to fix.

### 866.3 Diagnostic

`GET /v1/google/access[?probe=false]` (administrators): `access_mode`, `variant`, and per product the endpoint, whether `tools/list` answers (it needs no token: it only proves
the endpoint is up), the allow-listed tools Google does not list, the last MCP outcome since the process started, and (with `probe`) ONE authenticated read of the caller's own account
(`search_files` with one result; `list_labels`). That probe is what shows the MCP service is enabled and the client is marked as an agent. `first_error` holds the first failure. No token and
no Google body is returned.

### 866.4 The 2027 quota and the open question

Google says «AI agents and similar tools». ERI's chat tools are an agent without doubt. Whether mem0-ingest's six-hourly indexing of linked Drive folders into the RAG counts is **not
settled by anything Google published that was found**; an indexer that feeds an LLM-backed search may be read as one. Rough REST maths for a household, per project and product (estimates,
not measurements): the indexer asks `files.list` once per 200 children plus one per sub-folder, 4 cycles a day: a Drive of 2,000 files in 60 folders is about 70 requests a cycle, ~300 a day
when nothing changed (6% of 5,000). Changed files cost about 2 requests each (version + export), and a first import of N files costs about 2N once (2,000 files: ~4,000, i.e. most of one
day's quota, which the 150-files-per-folder-per-cycle cap spreads over several days). Agent calls add about 2 per use. A household stays well below 5,000 a day in steady state; a big first
import and bulk Gmail triage scans (one `messages.get` per message, up to 2,000 per scan) are what can touch the cap. If Google counts the indexer, the options are the MCP road (866.5), paid tier,
or fewer/smaller linked folders.

### 866.5 Background indexing: `GOOGLE_INGEST_ACCESS`

mem0-ingest reads `GOOGLE_INGEST_ACCESS` (`rest` default). `mcp` and `auto` are accepted and logged, **and the indexer stays on REST**, because the MCP road is not implemented there. The Drive MCP can
list folder children (`parentId = '<id>'`, `'<id>' in ancestors`, paginated) and read the text of Docs, Sheets, Slides, PDF and Office files, so it is feasible, but missing today: a shared MCP client for
the ingest container (the client lives in brain-assist); a per-file version (REST gives `headRevisionId`/`md5`; MCP gives `modifiedTime` only, so unchanged-detection would change); a documented guarantee that a
recursive listing is complete (Google notes recently moved files can take a while to appear); and a decision on whether the 2,000-file / 20-level bounds still apply. Until the owner decides the open question the indexer is not touched.

### 866.6 Tests

`brain-assist/tests/test_google_mcp.py`: a fake Streamable-HTTP MCP server (httpx `MockTransport`): list and call, JSON and SSE answers, session retry, auth / not-enabled / outage, `auto` fallback with the log line,
`mcp` mode with no fallback, redirects refused, oversized answers dropped and clipped, only allow-listed tools callable, approvals declined and not retried, bad ids never sent, tokens absent from logs and errors,
folder words cannot inject operators, the diagnostic, and a scan that no write tool name exists in the modules. **Not verified:** any live call with a real Google account: it needs the owner's Cloud steps first.
