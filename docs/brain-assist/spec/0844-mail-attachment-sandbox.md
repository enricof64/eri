## 844. Mail attachment sandbox (2026-12-06, branch `feat/mail-attachment-sandbox`)

Inbound e-mail attachments are never loaded or opened by the agent. They go through a gate: quarantine, a
declarative policy, an antivirus scan and a one-shot sandbox; only a bounded, validated extract reaches the model,
wrapped as untrusted data with its provenance. Design, threat model and what is **not** guaranteed:
`docs/design/2026-12-06-mail-attachment-sandbox.md`.

### 844.1 Contract

- **Service `attachment-gate`** (compose profile `attachments`, port 8795, internal only, bearer `ATTACH_GATE_TOKEN`):
  - `POST /v1/scan`, body = raw bytes; headers `X-Attach-Owner`, `X-Attach-Name`, `X-Attach-Sender`, `X-Attach-Channel` (`mail` default, `whatsapp`), `X-Attach-Trust` (`unknown` default, `trusted`), `X-Attach-Media-Kind`, `X-Attach-Mime` (percent-encoded; never in a URL or an access log). Answer:
    `{verdict: delivered|rejected|blocked, mode: sandbox|av_only, reason, sha256, kind, text, extract, images[]}`. `mode=av_only` (a trusted sender): scanned and clean, NOT opened; the caller uses the file itself. `rejected` = the policy or
    the sandbox refused the file (reason is a stable code); `blocked` = malware, antivirus unavailable, or any sandbox
    failure. Only `delivered` carries text and images.
  - `GET /v1/history` (header `X-Attach-Owner`) the audit rows of one owner. `GET /health` (`ok` / `degraded` when clamd is down).
  - `owner` is the person whose mailbox received the file, taken from the caller's identity. Quarantine and audit are
    namespaced per owner.
- **brain-assist** (`assist/attachment_gate.py`): `scan(owner, name, data, sender=)` returns a `Verdict`; `text` is
  already wrapped with `untrusted.wrap_untrusted`. `ATTACH_GATE_URL` empty = feature off; the caller must then not read
  the attachment itself. Any gate error is `blocked`.
- **Sandbox** (`attachment-sandbox` image, started per file by the gate): `--network none --read-only` tmpfs-only
  writes, non-root, `--cap-drop ALL`, `no-new-privileges`, default seccomp, memory/CPU/PID/time/output limits, input on
  stdin, one JSON line out in a fixed schema (`brain_core/attachments/schema.py`).
- **Allowlist** (`brain_core/attachments/policy.py`, `FORMATS`): png, jpeg, webp, gif, pdf, markdown, text/log, code
  (as text), json, yaml, toml, csv. Everything else is rejected with a recorded reason.
- **`share` channel** (outbound, `X-Attach-Channel: share`): the owner's own files (Nextcloud, Paperless, attachments) about
  to be published through a share link (§861). Quarantine + ClamAV always run; the plan is always `av_only` (never opened in
  the sandbox, whatever the trust label or `ATTACH_TRUSTED_MODE`) and NO type allowlist applies (pdf, heic, docx, xlsx, audio,
  video, zip... are scanned as bytes). The file name is still checked. Size cap: `ATTACH_SHARE_MAX_BYTES` (default 100 MiB, equal
  to ClamAV's `StreamMaxLength`; raise both together), applied at the HTTP layer too, so mail/WhatsApp keep `ATTACH_MAX_BYTES`.
  The caller must treat only `delivered` as a pass. A client that gets HTTP 413 for `share` reports `rejected/too_large`, not
  `gate_unavailable`. The gate needs about 2x the file in memory per request (`mem_limit: 1g` for 100 MiB files, 2 slots).
- **Environment** (all optional, in `.env.example`): `ATTACH_GATE_URL`, `ATTACH_GATE_TOKEN`,
  `ATTACH_SANDBOX_IMAGE` (pinned by digest, required by the profile), `ATTACH_RETENTION_DAYS` (14), `ATTACH_AUDIT_RETENTION_DAYS` (90), `ATTACH_MAX_BYTES`, `ATTACH_SHARE_MAX_BYTES`,
  `ATTACH_MAX_TEXT_CHARS`, `ATTACH_MAX_PDF_PAGES`, `ATTACH_MAX_IMAGE_PIXELS`, `ATTACH_MAX_PARALLEL`,
  `ATTACH_SANDBOX_MEMORY`, `ATTACH_SANDBOX_TIMEOUT_S`, `ATTACH_TRUSTED_MODE` (`av_only` default | `sandbox`; no value skips the antivirus), `ATTACH_WA_OWNER`.

Not done on purpose: PDF page rendering to images; any Office, archive, SVG, HTML or nested `.eml` support; wiring the
gate into a mail-reading tool (no tool downloads attachment bytes today: `himalaya.parse_read` only lists names).

### 844.3 Channels, sender trust, WhatsApp

Policy in `brain_core/attachments/channels.py`: per channel and per trust. A stranger: antivirus + sandbox always. A
trusted sender: antivirus always, sandbox only if `ATTACH_TRUSTED_MODE=sandbox`. WhatsApp strangers: images, stickers,
pdf and text documents with tight limits (5 MiB, 20 pages); voice notes, video, contacts and everything else rejected
with a reason; trusted contacts: antivirus-only for image, sticker, document, audio. Media is dropped unless the number
wrote text in the last 24 h, with a per-number rate limit; link previews are never fetched.
brain-assist hook: `assist/channels/wa_media.py` from `WhatsAppChannel._turn`, active only when `ATTACH_GATE_URL` is set.
Not done: the bridge-side allowlist before download (Go; documented in the design doc).

### 844.2 Tests and what is verified

- `packages/brain_core/test_attachments.py`: policy, extractors, clamd client (against a fake daemon that speaks the real
  INSTREAM protocol), store, pipeline, docker flags. `attachment-gate/tests`, `brain-assist/tests/test_attachment_gate.py`.
- `packages/brain_core/test_attachment_channels.py`, the WhatsApp hook tests in `brain-assist/tests/test_channels.py`.
- Run for real on the build host (2026-12-06): ClamAV pinned image as uid 100 with `cap_drop: ALL`, no capability added (real signatures, EICAR flagged through the gate client, clean data passed); and the sandbox image started with the exact production flags; network
  blocked, root read-only, `/tmp` not executable, uid 65532 with an empty capability set; text, PDF, PNG, YAML accepted;
  PNG bomb, PDF JavaScript and 50000-deep JSON refused; the timeout path leaves no container behind.
- **Not run:** the full compose profile `up`; the Go bridge (no Go toolchain here).
