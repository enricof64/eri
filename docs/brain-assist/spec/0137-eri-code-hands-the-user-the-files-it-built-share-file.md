## 137. ERI Code hands the user the files it built: `share_file` (2026-10-30, branch `feat/code-share-file`)

**Why.** Only the user's own uploads (`.uploads/`, §25.18) could be fetched from a session. When the agent built an
APK (`/work/app/build/outputs/apk/foss/release/app-foss-release-….apk`, plus a 128 MB debug APK) it could only
offer «a command to approve» to copy it somewhere. Build outputs — APKs, PDFs, reports, archives, logs — now reach
the user as a card with a download button, in the web chat and in the app.

### 137.1 The tool

`share_file(path, note?)` (`eri-pi/core/src/runner/gate.ts`, answered by the runner over the `eri.forge` channel with
`op: "share"`, like the PR tools; listed in `FORGE_TOOLS`, so the default and the full-access tool lists both carry
it). `path` is a file in `/work` (`/work/...` or relative to it); `note` is one line shown on the card. Read-only and
inside the workspace: **no approval in any mode**, Plan included (`modes.plan_decide` allows it, the policy answers
`allow`). The secrets deny list always applies.

The runner (`code_runner/shared.py`) checks, in order:

- the path: `/work/...` or relative; any other absolute path, `..`, NUL, the workspace itself → refused; the
  `realpath` must stay strictly inside the session workspace (a symlink to a file inside is followed, one pointing
  outside is refused);
- secrets, on the resolved workspace-relative path and on the requested one: `.git/` anywhere, the host read deny
  list of §27.8 without its server trees (components `.ssh`, `secrets`, `.aws`, `.docker`, `.gnupg`, `credentials`…;
  suffixes `.env`, `.pem`, `.key`, `.crt`, `.p12`, `.jks`, `.keystore`…; prefixes `.env`, `id_rsa`, `id_ed`…;
  substrings `token`, `secret`, `passw`, `credential`; names `.netrc`, `.git-credentials`, `.pgpass`…) plus the build
  credentials `local.properties`, `keystore.properties`, `signing.properties`, `gradle.properties`, `.npmrc`,
  `.pypirc`, `.yarnrc.yml`;
- the file itself, on the OPENED descriptor (`O_NOFOLLOW`; `/proc/self/fd` re-checked inside the workspace, so a
  component swapped after the check is caught): a regular file (a folder → «zip it first»; fifos, devices refused);
- the caps: at most `CODE_SHARE_MAX_MB` (default 300) per file, `CODE_SHARE_TOTAL_MB` (default 1024) and 50 files
  per session; a file that grows past the cap while copied is refused and the partial copy removed.

It then **copies** the file (not a hardlink: the agent could rewrite the inode through `/work`) into
`<state>/sessions/<sid>/shared/<id>-<name>` (a `.part` file renamed when complete), computing its sha256 while
copying, so a later rebuild never changes what was shared; to give a newer build the agent shares again. Metadata in
`shared/index.json`: `id` (12 hex), `name` (the basename, `[A-Za-z0-9._+-]`), `path` (workspace-relative, never sent
to clients), `size`, `sha256`, `mime` (an APK is `application/vnd.android.package-archive`), `created`, `note`.

The answer tells the agent the user now sees a «File condiviso» card with «Scarica» and must not be asked to copy
the file or run a command. A refusal reads `share_file error: <reason>`.

### 137.2 The card

The runner emits a step `{kind: "shared_file", id: "share-<id>", name, file_id, session, size, mime, text: "name ·
size", note?, status: "ok"}`. brain-assist stores it with the turn's steps (`steps.sanitize`, `_shared_step`): only
those fields, a valid 12-hex `file_id`, and it survives the `MAX_STEPS` cap (at most 20 cards per turn) because the
card is how the person gets the file.

### 137.3 Routes

- runner: `GET /sessions/{sid}/shared` (`{files: [...]}` without `path`), `GET /sessions/{sid}/shared/{id}` — a
  `FileResponse` streamed from the frozen copy with the file's Content-Type, `Content-Disposition: attachment`,
  `X-Content-SHA256`, `X-Content-Type-Options: nosniff`; unknown id → 404 `share.missing`;
- brain-assist: `GET /v1/code/sessions/{sid}/shared[/{id}]`, with the session's own access rule (`require_code` +
  `svc.owned`: the personal owner; in a work space the members per the session's visibility; anyone else 404
  `code.not_found`, never reaching the runner). The download is **streamed** through (`runner_stream`: httpx
  `send(stream=True)` → `StreamingResponse`, the runner response closed after it), never read whole into memory.
  `?space=ws_…` names the work space for a plain download link, which cannot send `X-Brain-Space`; membership is
  checked exactly as with the header;
- dashboard nginx: `sessions/<id>/shared` and `sessions/<id>/shared/<12 hex>` added to the `/assist/` allowlist
  (unbuffered, like the events).

The shared files are removed with the session (its state directory) when it is deleted; a finished or discarded
session keeps them until then.

### 137.4 Clients (parity)

- web (`mem0-dashboard`): `steps.js` keeps the step and groups it as a `shared` row; `chat.js` draws «File condiviso:
  name · size», the note and a **Scarica** link (`sharedFileUrl`: a plain `<a download>`, so the browser streams it
  to disk with the same-origin session; `?space=` in a work space). Strings `tab.chat.code.shared.*`.
- app (`app-chat`): `ChatStep` carries `session`, `file_id`, `size`, `mime`, `note`; `StepTimeline.sharedFiles`
  turns them into cards drawn under the answer (`SharedFileCard`, not inside the collapsed steps pill, and not
  counted as a «passaggio»). **Scarica** streams the file (`CodeApi.downloadShared`, 64 KB chunks) into the public
  Downloads through MediaStore (`SharedDownloads`, no storage permission on API 29+; a failed download leaves no
  half file). The app does **not** declare `REQUEST_INSTALL_PACKAGES` (no new risky permission): for an APK it opens
  the system Downloads view, where a tap installs it (the installer's source is then the Files app); any other file
  opens in the app the person picks.

### 137.5 The agent is told

`SHARE_NOTE` (appended after `GIT_NOTE`): to give the user a file it produced, call `share_file`; never ask the user
to copy files out of the workspace, run a command or approve a copy for that; one file per call, secrets refused.

Code: `code-runner/code_runner/shared.py`, `sessions.py` (`_share_file`, `shared_files`, `shared_file`, `_forge`),
`api.py`, `engine.py` (`FORGE_TOOLS`, `SHARE_NOTE`), `modes.py`, `config.py` (`CODE_SHARE_MAX_MB`,
`CODE_SHARE_TOTAL_MB`), `eri-pi/core/src/runner/gate.ts`; `brain-assist/assist/code/routes.py`, `service.py`
(`runner_stream`), `steps.py`; `mem0-dashboard/js/chat/steps.js`, `js/tabs/chat.js`, `css/chat.css`, `nginx.conf`,
`locales/*.json`; `apps/brain-android/core/model/.../History.kt`, `core/network/.../CodeApi.kt`,
`app-chat/.../conversation/StepTimeline.kt`, `ui/MessageItem.kt`, `ui/ChatHome.kt`, `code/CodeViewModel.kt`,
`code/SharedDownloads.kt`. Tests: `code-runner/tests/test_share_file.py`, `test_skills.py`,
`brain-assist/tests/test_code.py`, `test_spaces_code.py`, `eri-pi/core/test/runner-gate.test.ts`,
`mem0-dashboard/tests/code-shared.test.mjs`, `app-chat/src/test/.../CodeSharedFileTest.kt`, `core/network/.../CodeApiTest.kt`.

