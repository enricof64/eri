## 81. Attached files by reference: explicit truncation, artifacts from attachments, `convert_file`, a loop guard that says why (2026-10-16, branch `fix/attachments-by-reference`)

**What happened.** In the chat app a user attached a 411-line HTML page and asked for «a PDF I can
download here in chat» (local Qwen, `eri-nothink`). The attachment's text reached the model cut at
`FILE_TEXT_CHARS` = 8 000 characters (about a third of the file) with only «(troncato)» after the title.
The model had no tool that worked on the file itself, so it *retyped* the page into `artifact
create`, inventing most of it. It then repeated `artifact` until the loop guard ended the turn with
«riformula la richiesta», and when asked whether it saw all 411 lines it said the content was cut but
still claimed it had copied it faithfully. Four fixes, one per cause.

### 81.1 What the model sees of an attached file
Code: `brain-assist/assist/attachments.py`, `orchestrator.start_turn`.

- **Budget.** The text shown in a turn is at most `FILE_TEXT_CHARS` (default **48 000**, was 8 000),
  never more than `FILE_TEXT_WINDOW_SHARE` (0.35) × the model's context window × 3 characters per
  token (`context.window_for`). With a 121k window, 48 000 is the binding cap; with 8k, ~8 600. The
  budget is split between the turn's text files; what a small file does not use goes to the others.
  Extraction keeps up to `FILE_TEXT_KEEP_CHARS` (200 000) per file, with lines as they are (no
  blank-line folding), and counts the lines of the WHOLE file.
- **Ids.** Every file in the list has its `id` (`«Cv3.html» (id 1a2b3c4d, text/html, 24 KB, 411 righe)`).
- **Complete vs cut.** A file shown whole is headed `(completo)`. A cut file is marked before and after
  its text with `[troncato: righe 1–N di T]` (PDF: `[troncato: circa pagine 1–N di T, … caratteri
  mostrati]`; unknown line count: `[troncato: primi N caratteri]`), followed by the rule: *you saw only
  this part; never say you read, copied or reproduced the whole file, never invent the rest; use the
  tools with `attachment_id` or tell the user.*
- **By reference.** Every file block carries the constant rule: to show, save or convert a file use
  its id (`artifact` `from_attachment`, `convert_file`); never retype a file into a tool call.
- **The turn after.** The «still available» line now says the content is NOT in this message
  (do not quote it from memory, do not claim to have read it) and repeats the by-reference rule.
- Unchanged: bytes in memory only, `ATTACH_TTL_S` (600 s), the content inside the §39 data block.

### 81.2 `artifact` action `from_attachment`
`artifact(action="from_attachment", attachment_id, title?)` makes an artifact from the attachment's
**original bytes** (`attachment_id` is the id, or the exact file name). Type by file: HTML → `html`
(the §18.3 sandboxed render is the live preview), Markdown → `markdown`, `.svg` → `svg`, `.mmd` →
`mermaid`, other text/code/CSV/JSON → `code` with the language from the extension, PDF → a binary
`pdf` artifact (§81.3) with the bytes unchanged. Over `ARTIFACT_MAX_BYTES` or an unsupported type
(images, office documents) the model is told to use `convert_file`. No file (expired after
`ATTACH_TTL_S`, another session, a restart): «ask the user to attach it again; do NOT rewrite it from
memory».

Also in `artifact`: an identical `create` (same type, title, language, content) a second time in the
same turn returns the first artifact's id instead of a duplicate, and says not to call again.

### 81.3 Binary artifacts: type `pdf`
- `FILE_TYPES = ("pdf",)` next to the §18 `TYPES`; the model cannot `create` one (`normalise_type`
  refuses `pdf`): only a server tool makes them, from real bytes. They cannot be `update`d («convert
  again»), and are never replayed into the context (a fake «create pdf» call would be imitated).
- Store: new nullable column `artifact_versions.data BLOB` (added in place, no migration step);
  `content` is a short summary in the server's language («PDF (48 KB, 2 pages) converted from
  «Cv3.html» with Gotenberg.»), `size` is the byte count. `ARTIFACT_MAX_FILE_BYTES` (20 MB).
- API (§18.2): `GET /v1/artifacts/{id}` adds `"binary": true` (`mime: application/pdf`,
  `filename: ….pdf`); `/download` returns the bytes (`Content-Type: application/pdf`, attachment);
  `/render` returns a static card (no script) with title, size, summary and «Use Download to save
  the PDF» in the viewer's `lang` (it/en/fr). Visibility and work spaces (§54.5: `space_id` of the
  turn's principal) exactly as for every artifact.
- **Clients should treat any version with `binary: true` as a file** (fetch `/download`, no source
  view), not only `pdf`. Web: `pdf` type label and icon, no Preview/Code switch and no Copy for
  binary artifacts, Download as before. Android (`app-chat`): `ArtifactType.PDF`,
  `ArtifactContent.binary`, `HistoryApi.downloadArtifact`; share/save write the downloaded bytes
  (no `EXTRA_TEXT`), the code view is hidden. Older app versions show `pdf` as a generic artifact and
  would save the summary text: update the app with the server.

### 81.4 `convert_file`
Code: `brain-assist/assist/convert/` (`engine.py` client, `tool.py` the tool).

`convert_file(attachment_id? | artifact_id?, to="pdf", title?)` → a binary `pdf` artifact of the
conversation, announced like any artifact (`artifact` event, `done.artifacts`), so the person gets a
**Download** button in the chat. With neither id and exactly one file attached, that file.

| Source | How |
|---|---|
| attached `.html` | sent as-is (`index.html`) to Chromium: the person's page, styles and public web fonts included |
| attached Markdown, text, code, CSV, JSON | rendered by our §18.3 viewer (light theme), then Chromium |
| attached image (jpeg/png/webp/gif) | one page with the image, then Chromium |
| attached `doc docx odt rtf xls xlsx ods ppt pptx odp wpd` | LibreOffice |
| attached PDF | stored as it is |
| artifact of THIS conversation (`html` as written; others through the viewer) | Chromium; another conversation's artifact = not found |

- Engine: **Gotenberg** (`gotenberg/gotenberg:8.37.0@sha256:…`), an optional compose service
  (`--profile convert`, no published port, `mem_limit` `SB_CONVERT_MEM_LIMIT` 1g, Chromium and
  LibreOffice started on first use and stopped after 5 idle minutes, queues of 4). Nothing was
  installed in the brain-assist image. The server already had neither Gotenberg nor Stirling-PDF.
  Flags: `--chromium-deny-private-ips`, `--libreoffice-deny-private-ips` (a document cannot make the
  converter fetch LAN addresses), `--api-disable-download-from`, `--webhook-disable`.
- Paper A4 (`CONVERT_PAPER=a4|letter`), backgrounds printed; Mermaid/chart/Markdown pages wait
  1.5 s / 0.5 s / 0.3 s before printing.
- Env: `CONVERT_URL` (empty = the tool is not offered), `CONVERT_MAX_BYTES` (25 MB input),
  `CONVERT_TIMEOUT_S` (90), `CONVERT_CONCURRENCY` (1).
- Offered with `artifact`, right after it, to the same clients (`ARTIFACT_CLIENTS`), only when
  `CONVERT_URL` is set: fixed per server and client, so the cached tool prefix does not change turn
  to turn. Like `artifact` it is an output channel: every custom agent may use it (`agents.ALWAYS`),
  and it is in `spaces.SPACE_TOOLS`. Status line «Converto il file…».
- Errors go back to the model as `NOT converted: <reason>` (converter unreachable, timeout, refused
  with its status, not a PDF, too large, too many artifacts). Logs: route, engine and byte counts,
  never the content.

### 81.5 Loop guard (§23): stop with what went wrong
- Same normalised arguments **2** times (was 3) for `artifact` and `convert_file`
  (`steps.PER_TOOL_SAME_ARGS`); the others unchanged.
- The guard keeps each tool's last result and whether it failed (a tool error or a soft `err`
  reported by the tool). The answer of a stopped turn (`LoopGuard.end_text`, strings in
  `assist/user_texts.py`, it/en/fr by `ASSIST_LANG`/`CHAT_HISTORY_LANG`) says: which tool and how many
  times; the last failure reason (first line of the result, without our tags and without the phrases
  addressed to the model) or that the last call had worked; and a hint for the tool (`artifact`: «I can
  use the attached file directly: ask for an artifact from the attached file or a PDF; attach it again
  after 10 minutes»; `convert_file`: try again or re-attach). «Riformula la richiesta» is gone.
  `steps.LOOP_END` is removed.

### 81.6 Tests
`brain-assist/tests/test_attachments_by_reference.py` (fictional page and people, fake Gotenberg on
`httpx.MockTransport`): a 411-line page shown whole by default; the cut marker with exact line numbers
and the no-faithful-copy rule; the window budget; sharing between files; the turn after the upload;
`from_attachment` keeps the bytes, renders sandboxed, is 404 for another person; a PDF attachment
becomes a binary artifact (`binary`, `/download` bytes, the card, 404 for another person); binary
artifacts not replayed; duplicate create; `convert_file` offered only with a converter and right after
`artifact`; HTML → Chromium with the original bytes on A4; docx → LibreOffice; an artifact through the
viewer; another conversation's artifact refused; a failing converter stopped after 2 calls with the
503 reason; a failing `artifact` stopped with its validation error; translated loop texts. Updated:
`test_artifacts` (`ALWAYS`), `test_steps` (the new stop text), `test_files` (`FILE_TEXT_KEEP_CHARS`).
Android: `core:network` `ArtifactsApiTest` (binary JSON, `downloadArtifact` bytes/path/version/404),
`core:model` `ArtifactModelsTest`, `app-chat` `ArtifactViewModelTest` (no code view for binary, bytes
from the download). Web: `artifacts.test.mjs` (pdf label).

