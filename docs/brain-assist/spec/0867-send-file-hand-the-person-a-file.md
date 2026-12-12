## 867. `send_file`: hand the person a file as a card in the chat (2026-12-11, branch `feat/send-file-tool`)

ERI could make a document (`artifact`, `convert_file`, `create_office_file`, §81/§435), mail files (§865) or create a public
share link (§861), but it could not simply give the person a file it could already reach: a Nextcloud file, a Paperless
document, a file they attached, a document made earlier, a file of the project's server folder. Asked «send me the
contract», it pasted the text or described where the file was. `send_file` puts the file in the conversation as a card
with its real name and size, a preview when there is one, and Preview and Download buttons, in the web chat and in the
apps (the apps show the existing binary-artifact card; see 867.6). It changes nothing outside ERI.

ERI Code is NOT touched: its sessions run eri-pi's own tools, and `share_file` (§137) already hands the user a file of
`/work` as a «File condiviso» card with Download, with the stronger rules of its own runner (realpath inside the
workspace, secrets deny list, a frozen copy). `send_file` is the chat's counterpart, named differently on purpose.

### 867.1 The tool

`send_file(files=[...])`, offered with the artifact tools (`artifacts.tool.offer`, after `create_office_file`: chat
clients only, never an agent's allowlist), only for a person's own conversation (`_offered`: not the secretary, not a
`family` token, not a channel token). The model passes REFERENCES, never bytes:

| Reference | Source | Resolved with |
|---|---|---|
| `nextcloud:/path/file` (a bare `/path` too) | the person's Nextcloud | `tools/share.py::_resolve_nextcloud` (a folder and the `nobrain` tag are refused) |
| `paperless:<id>` | a Paperless document | `_resolve_paperless` (the Brain's own access check) |
| `chat:<id>`, `chat:all` | a file attached to this conversation (10 minutes) | `_resolve_attachment` |
| `artifact:<id>` (a bare `art_…` too) | a file or artifact of a conversation the person can read | `artifacts.routes.visible`; a text artifact is sent as a plain file under its title's name; one already in THIS conversation is not copied |
| `folder:/root/path` | a file of a server folder linked to the chat's project (`local` provider only) | `project_folders._resolve_tool_path` + `project_local.stat`: the person must be allowed (`PROJECT_FOLDER_LOCAL_USERS`) in their OWN project |

At most 10 files and four times the per-file cap per call. Partial success is normal: what was sent and what was not (with
the reason) are named to the model, which tells the person in one sentence; it never pastes content or writes a link.
`idempotency="natural"`: the same file twice in one turn is one card (`_store_new` hashes the bytes and the name).

### 867.2 Checks, at the moment of sending

1. **The reference** resolves through the share-link resolvers (§861), so readability and `nobrain` are the ones the share
   and mail tools already apply. A `folder:` path goes through `project_local.resolve`: realpath inside its root, a symlink
   to anywhere else (a file or a directory), `.git`, secret-looking names and hidden directories are all «not found».
2. **Size.** `SEND_FILE_MAX_MB` (default 25) per file, checked on the listing AND on the bytes downloaded (the download is
   capped too, so a file that grew is refused); a size that differs from the checked one (Nextcloud, server folder) aborts
   that file. The cap is independent of `ARTIFACT_MAX_FILE_BYTES` (20 MB, the converter's output).
3. **The attachment gate** (`channel="share"`, only `delivered` passes) for everything from OUTSIDE the conversation:
   Nextcloud, Paperless, server folders. A gate that is off or unreachable refuses those sources and nothing else; chat
   attachments and earlier artifacts are already in the conversation.
4. **The type is sniffed** from the bytes (`attachment_files.sniff`); the name and the source's label are never trusted.
   PDF, Word, Excel and PowerPoint keep their types (so older clients still draw them); anything else is `file`.
5. **The name** is cleaned (`spec.clean_filename`): no directories, no control, bidi or format characters, no quotes, at
   most 120 characters. In the model's own context it appears through `name_label`, one clean line.

### 867.3 Storage and the artifact API

A sent file is a binary artifact of the conversation (the store, §18/§81): `FILE_TYPES` gains `file`; the version row gains
nullable `filename`, `mime`, `preview` and `preview_mime` (additive `ALTER TABLE`, NULL for every other artifact). The
message ref (`artifact` event, `done.artifacts`, message metadata) gains `filename`, `size`, `mime`, `preview` for it; the
version list of `GET /v1/history/conversations/{id}/artifacts` gains `filename` and `mime`.

- `GET /v1/artifacts/{id}` returns the real `filename`, the served `mime` and `preview: true` when there is one.
- `GET /v1/artifacts/{id}/download` serves the bytes as an **attachment**, always: `Content-Disposition` has an ASCII
  fallback AND `filename*=UTF-8''…` (RFC 6266; no quote, backslash or line break can get in), `X-Content-Type-Options:
  nosniff`, `Content-Security-Policy: sandbox; default-src 'none'`. The `Content-Type` is the sniffed one, except a type a
  browser could render and run (html, xhtml, svg, xml, javascript, css…) which goes out as `application/octet-stream`.
  (Every artifact's download now carries the ASCII fallback too.)
- `GET /v1/artifacts/{id}/preview?variant=thumb|full` returns the card image: a bounded raster made at send time (an image
  re-encoded to at most 1600 px; the first page of a PDF, and of an office file, from the source's own renderer, i.e.
  Nextcloud's preview API or Paperless' thumbnail, as in §863; a PDF from the chat or an earlier artifact has none, no
  rasterizer here). Never the file, never SVG or HTML, 404 `artifact.no_preview` otherwise; the person's visibility rule
  of the conversation; a temporary chat's is `no-store`. dashboard nginx: `preview` joins `render|download|action`.
- `GET /v1/artifacts/{id}/render` (the panel's frame): a `file` gets the static card of §81 (extension badge, name,
  size, the preview as an `<img>` data URI) and never anything of the file; the sandbox and CSP are unchanged.

### 867.4 Registration

Like `convert_file`: `idempotency="natural"`; `undo_log.NO_EFFECT`; `egress.PRIVATE_READ_TOOLS` (it reads the person's
files: web egress is refused for the rest of the turn); `spaces.TAINT_DENIED` and NOT in `SPACE_TOOLS` (a work space
never reaches the person's Nextcloud or Paperless); `CONSULT_BLOCKED`; not in `ALWAYS`, shared-folder or project-agent
lists; not in the temporary chat's read-only set (it stores a file); `steps.PER_TOOL_SAME_ARGS`; the eval's
`test_eval_coverage` lists it with its reason (it needs a real source). Prompt cost: one tool, about 380 tokens, once
(the prefix of the personal prompt changes with it; the goldens were regenerated).

### 867.5 Web

`mem0-dashboard/js/chat/artifacts.js`: `file` is a type and a binary type; `cleanRef` keeps the clean name, size, mime
and `preview` flag of a sent file; `fileCard` is the card model (extension, kind image/pdf/other, size, thumb). In
`artifacts-panel.js` a ref with a name is drawn as a file card under its message (extension badge or, when the server made
one, the card image; name; `EXT · size`; the main area opens the panel on the preview, the button on the right downloads),
several files are a small list; a card image that fails leaves the badge. The panel itself is the existing binary view.
Strings: `tab.chat.artifacts.type.file`. Screens checked: desktop and phone, light and dark.

### 867.6 Apps (follow-up, not in this change)

The apps already decode the new refs (unknown keys are ignored; `ArtifactType.fromWire` returns null for `file`) and open a
`binary: true` artifact in their existing viewer with the server-rendered card and Download/Save: they work today, with
the generic document icon and no type label. The follow-up is native: `ArtifactType.FILE` (+ the label strings and the
icon branch in `ArtifactCard.kt`, `ArtifactsArea.kt`, `PanelPages.kt`), the card row with the thumbnail from
`/preview?variant=thumb` and a Download button, and a `commonTest`. `GET /v1/artifacts/{id}` already returns the real
`filename` and a safe `mime`, which is what Android's save/share path (`ArtifactFiles.kt`) uses.

### 867.7 Tests

`tests/test_send_file.py` (sources, caps, gate failure and gate off, `nobrain` at the check and at the send, permissions,
traversal and symlinks in Nextcloud paths and server folders, secrets, sniffed type against a lying name, hostile names,
active content downloaded as an opaque attachment and never rendered, the preview routes and their visibility, registration);
`mem0-dashboard/tests/artifacts.test.mjs` (the card model), `assist-allowlist.test.mjs` (nginx).

### 867.8 Native type in the apps (done)

`ArtifactType.FILE` (`file`) exists in the shared Kotlin model, with the label «File» (en, it) and the paperclip icon in the three icon/label maps (`ArtifactCard.kt`, `ArtifactsArea.kt`, `PanelPages.kt`); `ArtifactModelsTest.sentFileRefDecodesWithItsExtraKeys` pins the decoding. It is shared `commonMain` code, so Android and iOS get it together. Opening the file is unchanged (the existing binary viewer with Download/Save). Not done: the card row with the server thumbnail (`/preview?variant=thumb`) and its own Download button; the web already has it.
