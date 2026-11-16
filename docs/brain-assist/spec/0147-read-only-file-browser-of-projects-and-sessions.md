## 147. Read-only file browser of projects and sessions (2026-11-02, branch `feat/work-file-browser`)

**Why.** A project's code lives in a folder of the server (`code_path`, ADR 0008) and an ERI Code session works in
its own worktree, but nothing let the person look at those files: to read a README, check a build output or pick up
an APK they had to open a session and ask the agent, or use `share_file` (§137). ERI Work now has a **«File»** tab on
the project page and ERI Code a **«File»** pane in the session view, on the web and in the apps: browse, preview,
download. Nothing writes.

### 147.1 Routes

brain-assist (`assist/code/browse.py`), proxied to the runner, which owns the trees:

- `GET /v1/code/projects/{project_id}/files?path=&folder=` → `{project: {id, name, slug}, folders: [..], folder,
  path, entries: [...], truncated}`. `folders` are the project's local folders: the runner's listing rows that hold
  its codebase (`work.matches`, §55.2: a `code_path` link, or a remote that IS its primary), `code_path` ones first;
  `folder` picks one of them (default the first; another value → 404). A project with none answers `folders: []`
  and no entries;
- `GET /v1/code/projects/{project_id}/file?path=&folder=&mode=preview|download` → the file, streamed;
  `404 code.no_folder` without a local folder;
- `GET /v1/code/sessions/{sid}/files?path=` and `GET /v1/code/sessions/{sid}/file?path=&mode=` → the same over the
  session's workspace (`ws.path`).

An entry is `{name, path, kind: dir|file, size, modified (epoch s), mime, locked, ignored, link}`; `path` is relative
to the tree's root. At most 2000 entries per folder (`truncated`).

runner (`code_runner/browse.py`, bearer `CODE_RUNNER_TOKEN`): `GET /browse?folder=&path=`, `GET
/browse/file?folder=&path=&mode=`, `GET /sessions/{sid}/browse?path=`, `GET /sessions/{sid}/browse/file?path=&mode=`.
`folder` is resolved like every runner folder (`paths.resolve`: relative to `CODE_ROOT`, no hidden or `..`
segment, realpath inside the root).

### 147.2 Who may look

Exactly who may see the thing; anyone else gets 404 and the runner is never asked.

- **A session**: `require_code` + `svc.owned`, as the session itself and its shared files (§137.3): the personal
  owner; in a work space the members per the session's visibility (a `private` one its author only). `?space=ws_…`
  names the work space for a plain link (`<img>`, `<a download>`), which cannot send `X-Brain-Space`; membership is
  checked exactly as with the header.
- **A project**: the person reaches it in mem0-api (`brain.space_projects` AS the person, so membership and project
  scope decide there), in the space derived from the project (§128; a client's `X-Brain-Space` that disagrees →
  `409 space.project_mismatch`). In a work space seeing the project is enough (no `code` flag: looking is not
  running), from the person's own clients (`person_patterns`, as §55). A project of the **personal** space shows
  folders of the server, which are the ERI Code owner's: only to a `CODE_OWNERS` person from their own clients
  (`client_patterns`); anyone else 404 `code.project_not_found`. Service credentials never.

### 147.3 What is shown and served

Decided by the runner for every listing and every file:

- paths: relative only; absolute, `..`, NUL, backslashes, over 1000 chars → 404 `browse.not_found` (one answer for
  missing, hidden and outside); the realpath must stay inside the tree — a symlink to something inside is followed
  (flagged `link`), one pointing outside is not listed at all;
- `.git` (a directory, or a worktree's `.git` file) is never listed nor entered; `.uploads/` (the phone attachments
  of ERI Code sessions, §25.18) is hidden in a project folder and in a `direct` session (whose workspace is the
  project folder, where other sessions' uploads may sit), shown in the worktree session that owns it;
- **secrets**: the share_file deny list (§137.1: `.git/`, the host read deny list of §27.8 — `.ssh`, `secrets`,
  `.env*`, `*.pem`, `*.key`, `*.p12`, `*.jks`, `*.keystore`, `id_rsa*`, names containing `token`/`secret`/`passw`/
  `credential`… — plus `local.properties`, `keystore.properties`, `signing.properties`, `gradle.properties`,
  `.npmrc`, `.pypirc`, `.yarnrc.yml`) on the requested AND on the resolved path: listed with `locked: true` (a
  locked folder cannot be entered), never served (`403 browse.locked`);
- only regular files and directories are listed (fifos, sockets, devices are not); a file is opened with
  `O_NOFOLLOW | O_NONBLOCK` and re-checked on the opened descriptor (`/proc/self/fd`: inside the tree, not hidden,
  not a secret, a regular file), so a component swapped after the check is caught;
- `.gitignore`: entries git ignores are flagged `ignored` (the clients dim them: build outputs such as an APK are
  often what the person wants), asked to a hardened git (`git check-ignore --stdin`, `gitsafe.for_call`, 3 s); no
  repository or no answer → nothing flagged.

Files are **streamed** (64 KB chunks, `Content-Length` = the size when opened; a file that grows is cut there),
through brain-assist too (`runner_stream`, never read whole), with `X-Content-Type-Options: nosniff`,
`Content-Security-Policy: sandbox; default-src 'none'`, `Cache-Control: private, no-store` and a
`Content-Disposition` with an ASCII name and the RFC 5987 one:

- `mode=preview` (`inline`): at most `CODE_BROWSE_PREVIEW_KB` (default 1024) → else `413 browse.too_large`; PNG,
  JPEG, GIF, WebP, BMP, ICO, AVIF as themselves (never SVG); text (a textual type, or an unknown one whose first
  8 KB are UTF-8 without NUL) as `text/plain; charset=utf-8` — HTML and SVG included, so nothing renders; a binary
  (an APK, a zip, a PDF…) → `415 browse.binary`;
- `mode=download` (`attachment`, the file's type, an APK `application/vnd.android.package-archive`): at most
  `CODE_BROWSE_MAX_MB` (default 300) → else `413 browse.too_large`.

The dashboard's nginx adds `code/projects/pr_…/(files|file)` and `code/sessions/<id>/(files|file)` to the
`/assist/` allowlist (unbuffered, like §137).

### 147.4 Clients (parity)

- **web** (`mem0-dashboard`): `js/chat/code-files.js` (pure: sources, URLs, breadcrumb, entries, preview kind) and
  `js/chat/code-files-ui.js` (DOM). Lavoro → project → **File** (`tab.progetti.tab.file`, after «Codice»): folder
  chips when the project has several local folders, breadcrumb, rows with name, size and modified date (🔒 locked,
  dimmed ignored, ↪ link), a preview under the list — code highlighted with the chat's own tokenizer
  (`markdown.js highlight`, no new library), Markdown rendered (`renderMarkdown`, escaped), images inline — and
  **Scarica** (a plain `<a download>`, streamed by the browser). ERI Code: a **File** tab in the session view (next
  to «Modifiche»; in the wide layout a side tab) and a **File** chip in the chat-embedded session. Strings
  `work.files.*`, `tab.chat.code.tab.files`.
- **ERI Brain** (`androidApp`): Lavoro → project → **File** (`ProjectTab.FILE`, `WorkFiles.kt`); **ERI Chat**
  (`app-chat`): a **File** chip in the session (`CodeTab.FILES`). Both draw `FileBrowser` of `core:designsystem`
  (breadcrumb, rows, preview: monospace text up to 200 000 characters, Markdown with `ChatMarkdown`, images) over
  `CodeApi.files / filePreview / downloadFile` (`core:network`, models `CodeFiles.kt` in `core:model`). **Scarica**
  streams into the public Downloads through MediaStore (`FileDownloads`, as §137.4: no storage permission, no
  `REQUEST_INSTALL_PACKAGES`, an APK opens the Downloads view, a failed download leaves no half file).

### 147.5 Limits

Read-only (no rename, delete, upload). No search inside the tree and no recursive size. Locking follows the deny
list by name, so a source file named like a secret (`tokens.py`) is locked too. `.gitignore` flags only the entries
of the folder shown, and none in a `direct` session's shadow repository. A project's folder is one of the runner's
listing rows: a project whose code is only on a forge (no local clone) has nothing to show.

Code: `code-runner/code_runner/browse.py`, `api.py`, `config.py` (`CODE_BROWSE_PREVIEW_KB`, `CODE_BROWSE_MAX_MB`),
`sessions.py` (`browse_root`); `brain-assist/assist/code/browse.py`, `service.py` (`runner_stream` params and
statuses); `mem0-dashboard/js/chat/code-files.js`, `code-files-ui.js`, `js/tabs/progetti.js`, `js/chat/code-ui.js`,
`css/chat.css`, `nginx.conf`, `locales/*.json`; `apps/brain-android/core/model/.../CodeFiles.kt`,
`core/network/.../CodeApi.kt`, `core/designsystem/.../FileBrowser.kt`, `FileDownloads.kt`,
`androidApp/.../ui/work/WorkFiles.kt`, `WorkNav.kt`, `WorkProjects.kt`, `app-chat/.../code/CodeViewModel.kt`,
`ui/CodeScreens.kt`. Tests: `code-runner/tests/test_browse.py`, `brain-assist/tests/test_code_browse.py`,
`mem0-dashboard/tests/code-files.test.mjs`, `core/model/.../CodeFilesTest.kt`, `core/network/.../CodeApiTest.kt`,
`androidApp/.../WorkShellTest.kt`, `app-chat/.../CodeViewModelTest.kt`, `CodeModesTest.kt`.

