# Attachment sandbox for mail and WhatsApp (2026-12-06)

SPEC §844. Status: implemented and tested; the WhatsApp hook is in brain-assist (off until the gate is configured);
**not yet wired into a mail tool** (see "What remains").

## Why

The assistant reads e-mail. The owner wants a public mailbox that anyone can write to, with the assistant answering and
routing. Message text is already treated as untrusted (`untrusted.wrap_untrusted`). Attachments are the larger risk:
a malicious file attacks the parser that opens it, and a harmless-looking file can carry text aimed at the model.

Rule decided by the owner: **the agent never loads or opens an attachment.** It receives a safe extract, marked as
untrusted data with its provenance.

## The path of one attachment

```
mail bytes -> attachment-gate
  1 size cap            over the limit: rejected, never written to disk
  2 quarantine          <state>/quarantine/<hash(owner)>/<sha256>, mode 0600, file name = hash
  3 policy              name + magic bytes only; nothing is opened.        rejected(reason)
  4 antivirus (clamd)   only the exact reply "stream: OK" is clean.        blocked(malware | av_unavailable)
  5 sandbox             one container per file, destroyed after use.       rejected(reason) | blocked(error)
  6 validate            fixed JSON schema, text cleaned again, images re-checked by magic bytes
  7 audit               what arrived, AV result, sandbox result, reason
brain-assist: wrap_untrusted(extract, provenance) -> model
```

Step 3 comes **before** step 4 on purpose: archives, Office files and executables are refused by their first bytes
and never reach clamd's own parsers, which are large and have had memory-safety bugs.

### Policy (`brain_core/attachments/policy.py`)

One declarative table, `FORMATS`; anything not in it is refused. The decision uses the **magic bytes**, not the
extension; the two must agree (`extension_mismatch` otherwise).

| Accepted | How it is handled |
|---|---|
| png, jpeg, webp, gif | decoded in the sandbox with only the sniffed decoder allowed, header size checked before any pixel is decoded, first frame only, re-drawn from raw pixels into a new PNG (EXIF, ICC, text chunks, XMP gone), longest side at most 1024 |
| pdf | text only, nothing executed or rendered; refused if encrypted, or if it contains `JavaScript`, `JS`, `Launch`, `EmbeddedFile(s)`, `FileAttachment`, `XFA`, `RichMedia`, `SubmitForm`, `ImportData`, `GoToR`, `GoToE`, `Movie`, `Sound`, `Rendition`. Names are compared after decoding `#xx` escapes, and the parsed object tree (including compressed object streams) is walked too. Page, object and decompression limits |
| markdown, text, log | strict UTF-8, control characters, ANSI/OSC sequences, bidi overrides, zero-width and Unicode tag characters (U+E0000-E007F) removed, size and length caps |
| code (py, js, ts, kt, java, go, rs, c, sql, ...) | as text only, never executed, imported or highlighted; a `#!` first line is refused |
| json, yaml, toml, csv | validated by a safe parser then handed on as cleaned **text** (never re-serialised data). JSON/TOML: depth and node limits, depth pre-scanned without recursion. YAML: parsed as events with SafeLoader; any alias, anchor or explicit tag is refused (no alias bombs, no `!!python/...`), then `safe_load`. CSV: row and column limits; formulas are only text |

Always refused, with the reason recorded and without opening: archives (zip, tar, 7z, gz, rar, ...), Office (OOXML is
a zip; OLE2; RTF), executables and shared objects, scripts with a shebang, disk images, HTML, SVG, other XML, nested
`.eml`, double extensions (`report.exe.txt`, `photo.png.pdf`), path-traversal and control-character names, empty and
oversize files. File names are labels: never used as paths, shown to the model only after one-line cleaning.

### Sandbox (`sandbox.py`, `worker.py`, image `attachment-sandbox`)

`docker run --rm -i --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev --user 65532:65532 --cap-drop ALL
--security-opt no-new-privileges --memory 512m --memory-swap 512m --cpus 1 --pids-limit 64 --ulimit nofile/core/fsize`,
default seccomp profile (no `unconfined`, no extra caps, no mounts, no devices). The input travels on **stdin**, so
there is no bind mount or volume at all; the only way out is **stdout**, one JSON line with a fixed schema and a
maximum length, which the gate re-validates (unknown keys dropped, types and sizes checked, text cleaned again,
image bytes checked by magic). One container per attachment; the gate removes it on exit, timeout, oversize output,
and sweeps dead ones hourly. The worker also runs the policy again (same code) and an in-process alarm.

The only third-party code that parses hostile bytes is in this image: Pillow (HPND), pypdf (BSD-3), PyYAML (MIT), all
pinned in a hashed lock. The gate image has no parser dependencies.

### Antivirus

ClamAV (GPL-2.0, separate containers, no linking). Run for real on 2026-12-06 with the pinned image: freshclam downloaded the signatures, clamd started on an
internal network, flagged EICAR through the gate's own client and passed clean data, all as the image's `clamav` user
(uid 100) with `cap_drop: ALL`, `no-new-privileges` and tmpfs for `/run/clamav`, `/var/lock`, `/var/log/clamav`: no
capability is added (started as root with `cap_drop: ALL` it dies on the entrypoint's first chown, hence the explicit
`user`). A `:ro` signature volume made clamd exit, so the volume is read-write (it holds signatures, no attachment). `attachment-clamav` runs `clamd` only, on the `internal: true`
network `attachments`: no outbound route, nothing attached but the gate. The gate itself is on that network only
(it holds the hostile originals and can start containers, so it has no route out either); brain-assist joins
`attachments` to call it. `attachment-freshclam` is the only container of
the feature with outbound access; it holds no attachment and writes the signature volume that clamd reads read-only.
A compose network cannot filter by domain: restrict its egress (not enforced by this repository) to the ClamAV mirrors on the host firewall. The client
(`clamd.py`, about 80 lines, instead of the unmaintained `clamd` package) **fails closed**.

### Audit and retention

SQLite `attachment_audit`: time, owner, sha256, size, cleaned name, source, kind, AV status and signature, sandbox
status, verdict, reason. Never content. Originals are deleted after `ATTACH_RETENTION_DAYS` (default 14), audit rows
after `ATTACH_AUDIT_RETENTION_DAYS` (default 90), by an hourly job. Everything is per owner: the same bytes received
by two people are two files and two rows, and every read is filtered by owner.

## Channels and sender trust

One gate, independent of the channel: the caller says **channel** (`mail`, `whatsapp`, later others), **trust** of the
sender (`unknown` or `trusted`, decided by the caller from its own identity data, never from the file) and, for chat
media, the **media kind** and declared **mime**. `brain_core/attachments/channels.py::plan()` answers before a byte is
read; a `Reject` is recorded with a reason code.

| Sender | What happens | Why |
|---|---|---|
| unknown (a stranger) | quarantine, antivirus **and** sandbox, always, no exception | a stranger's file is the attack |
| trusted, `ATTACH_TRUSTED_MODE=av_only` (default) | quarantine and antivirus **always**; the file is **not** opened in the sandbox; the caller uses it itself (voice note to speech-to-text, image to the vision model) | a contact the owner already trusts with data; opening everything in a sandbox would lose features (audio) for little gain |
| trusted, `ATTACH_TRUSTED_MODE=sandbox` | same as a stranger | for owners who trust nobody's phone |

There is **no mode that skips the antivirus**, and an unknown value of the setting falls back to `av_only`. `av_only` is a
trade-off, not a guarantee: a trusted contact's phone can be compromised, and the antivirus does not catch what it has
no signature for. The name check (traversal, control characters) and the size cap apply in every mode.

### WhatsApp (sidecar `wa-bridge`, whatsmeow)

What exists today (read from `wa-bridge/bridge.go`, `convert.go` and `brain-assist/assist/channels/whatsapp.py`): the
bridge downloads **audio and images** for every sender into memory (cap `maxMedia`), and sends them base64 to
brain-assist; video and documents are not downloaded. brain-assist transcribes voice notes of **any** allowed sender, and
uses images only for the owner and partner (never for a stranger).

| Media | Stranger | Trusted contact / owner |
|---|---|---|
| image (jpeg, png, webp) | sandbox, 5 MiB, 16 MP; not shown to the model for a stranger (as before) | antivirus only, 16 MiB (gif allowed) |
| sticker (webp) | sandbox, 1 MiB | antivirus only, 1 MiB |
| document: pdf, plain text, markdown | sandbox, 5 MiB, 20 pages, 8000 characters; no code or data formats | antivirus only, 16 MiB (csv, json too) |
| voice note / audio | **rejected** (`audio_not_supported`): no audio decoder in the sandbox, and ffmpeg-class decoders are exactly the parsers a sandbox is for | antivirus only, then the existing speech-to-text, 16 MiB |
| video | **rejected** (`video_not_supported`) for everyone: the bridge does not download it and nothing here can open it | rejected |
| contact card, location, anything else | rejected (`unsupported_media_kind`) | rejected |

Around that: `MediaGate` (`brain-assist/assist/channels/wa_media.py`, in memory, per number, held as hashes, bounded) drops media that was **not asked for** (a
stranger's media is taken only if the same number wrote text in the last 24 h) and rate-limits per number (3 per hour,
10 per day, 30 MiB per day for strangers; four times that for trusted). **Link previews are never fetched**: the sandbox
has no network, extracted text is data, and the bridge reads only the message text.

Hook (done): `brain-assist/assist/channels/wa_media.py`, called from `WhatsAppChannel._turn` for every message that
carries `media_b64`. It is **off unless `ATTACH_GATE_URL` is set**; then nothing is transcribed, resized or shown to a
model before the gate says `delivered`, and a drop continues the conversation with the text only. The owner namespace is
`ATTACH_WA_OWNER` (one bridge, one account). The number itself is never sent to the gate: the label is "WhatsApp,
unknown number".

Hook (documented, **not done**, Go cannot be built or tested on this host): the bridge cannot know trust, so it still
downloads audio and images from strangers into memory before brain-assist decides. The point to harden is
`wa-bridge/bridge.go::onMessage`/`fetchMedia`: a mime and declared-size allowlist before `cli.Download`
(audio/ogg, image/jpeg|png|webp, a few MiB), the same numbers as `channels.py`, so a disallowed type is never
downloaded. Until then the bytes are in the bridge's memory and queue (already capped) but never opened.

## Deployment

The gate needs a Docker endpoint to start the sandbox. **Do not give it the raw Docker socket and do not give any
Docker access to brain-assist.** Point `ATTACH_DOCKER_HOST` at a restricted proxy that allows only: create with the
sandbox image and the flags above (network `none`, read-only, caps dropped, no mounts), start, attach, wait, kill,
remove, and list by the sandbox label. The gate is on the internal network only, so the proxy must join
`attachments` too (or be reached through a unix socket in a shared volume). `code-docker-proxy` has that shape, but today it refuses to start without bind
roots and a non-`none` network, so a small change (or a second policy mode) is needed first; this PR does not touch it.

## Threat model

Assets: the host, the other users' data, the model's behaviour. Attackers: anyone who can send mail to the public
mailbox, who controls file bytes, names, MIME types and the sender line.

| Threat | Control | Residual |
|---|---|---|
| Parser exploit (image, PDF, YAML) | parsing only in a throw-away, networkless, non-root, read-only, cap-less container with CPU/RAM/PID/time limits; minimal parser set | a kernel or runtime escape from a container is not prevented, only made harder (default seccomp, no capabilities, no network, no mounts) |
| Malware | clamd, fail closed; archives/Office/executables refused outright | zero-day and targeted malware are not detected; signatures lag |
| Decompression bomb (image, PDF, YAML, zip) | declared sizes checked before decoding, pypdf ceilings lowered, container memory limit, time limit, YAML aliases refused, archives never opened | a limit set too high for the host still hurts: the container limit is the backstop |
| Prompt injection in text | text is marked untrusted and delimited, with provenance; invisible characters and tag characters stripped; the agent's own tool approvals still apply | **not solved**: the visible text of a PDF or a file can still say "ignore your instructions". The wrapper reduces the risk, it does not remove it |
| Prompt injection in images | images are re-encoded and delivered separately, with no metadata | a picture of text is still a picture of text; a vision model can read it. Not defended |
| Metadata leaks / tracking (EXIF, GPS, PDF info) | images re-drawn from pixels; PDF text only | text inside the document can still contain a tracking URL: links are data, not followed |
| Filename tricks (traversal, double extension, bidi, RTL override) | strict name check; names are never paths; cleaned before display | none known |
| Extension / content mismatch | magic bytes decide; mismatch refused | a polyglot that is valid in two formats is judged by its first bytes only |
| Stranger on WhatsApp | quarantine, antivirus, sandbox, per-number rate limit, media only after text, no audio or video | media is downloaded into the bridge's memory before the decision (see hook not done) |
| Cross-user leakage | per-owner quarantine and audit; test with a second person | the owner is whatever the caller passes, authenticated by one shared service token (the service-token pattern, not the signed broker identity): the gate trusts brain-assist |
| Gate or sandbox down | `blocked`, nothing delivered, no fallback to reading the file | availability: a flood of attachments can fill the queue (`ATTACH_MAX_PARALLEL`) and disk |

## What is NOT guaranteed

- Egress control of `attachment-freshclam`: it can reach any HTTPS host until the host firewall limits it to the ClamAV mirrors.
- That the feature can be switched on today: it needs a restricted Docker endpoint, which does not exist yet.
- Absolute safety. A sandbox escape, a clamd bug or a parser bug in the sandbox image can still hurt; the design limits the
  blast radius to one disposable container with no network and no data.
- Detection of prompt injection. Delivered text is untrusted and must stay that way: do not let it approve a tool call.
- That "delivered" means "benign". It means "inside the allowlist, not detected as malware, opened safely".
- Confidentiality of the sender's file against the operator: originals sit in quarantine, readable by the gate's user,
  for the retention period.
- PDF page rendering: not implemented (text extraction only). Scanned PDFs yield little or no text; OCR is a separate
  path and is not part of this gate.
- That PDF forbidden-name matching catches everything: a PDF is a rich format, and this check refuses what it recognises.
- The sandbox seccomp profile is Docker's default, not a stricter custom one.

## What remains

1. Wire `attachment_gate.scan` into the mail-reading path once a tool downloads attachment bytes (today
   `himalaya.parse_read` lists names only and never fetches content).
2. Restricted Docker endpoint for the gate (see Deployment).
3. Compose-level smoke of the whole profile (`up`, gate to clamd over the internal network). The clamd client and the
   container flags were exercised for real, one container at a time.
4. A custom seccomp profile, if the default proves too wide.
5. Optional PDF page rendering inside the sandbox.
6. wa-bridge: media allowlist before download (see WhatsApp), and a per-number rate limit there too.
7. Audio in the sandbox (decode in a hardened worker) if strangers' voice notes should ever be accepted.
