## 771. QuERI as a remote session: seen and driven from ERI Chat and the web, then usable as an ERI Code executor (2026-11-30, branch `docs/spec-queri-remote`)

Design only, no code. Model: «Claude Remote Control». A QuERI (`eri` CLI) session runs on a device of the owner; ERI Chat (Android/iOS/desktop) and the web show it **with the same
experience as an ERI Code chat**: message stream, write, interrupt, approve/deny requests, change the permission mode (Classic, Plan, Semi-auto, Full-auto, as in ERI Code and `a0097623b`/§744).
Extends §580 (outbound long-poll machine, secret `ecm1.`, TTL, audit), §253/§495 (mirror and viewers), §94 (sign-in with Pocket ID). Supersedes the heavier first draft of this section.

Trust model, in one line: only the owner's own devices (Pocket ID login or an existing device token of the same user) take part, authenticated on every route (the VPN is a second lock, not the security: a server exposed without one stays closed to everyone else, SPEC §788), so there is no extra
encryption, key pinning or signed frames. **Honest note: the VPN does not protect from a model that makes a mistake or from prompt injection; that is why approvals stay, according to the
permission mode the owner chose (the same one used in ERI Code).**

### 771.1 Rules (the whole minimum)

1. **Off by default:** server `CODE_CLI_REMOTE=1` + `CODE_CLI_SYNC=1` (as §580) and `eri remote enable` on the device (typed «yes», TUI only, not in pipes/CI).
2. **Who:** the owner's own clients only: the web with Pocket ID login, or a device token of the same user (app token minted by §94 or «Collega l'app»). Another person: 404. Not an agent token, not `lan:`.
   (Lifts the §580 rule «web login only»; the apps may now send.)
3. **One revocable secret per machine** (`ecm1.`, hashed on the server), and a **«Scollega» button** in the apps and on the web (= revoke: secret dead, open requests expired, running turn stopped).
4. **Log of every command:** server `cli_remote_audit` (ids, kind, lengths, no content) and on the device `eri remote log` (time, session, command, decision, result).
5. **Approval requests expire in 45 s** (`CODE_CLI_REMOTE_Q_TTL`, 10..120): no answer = deny; never queued for later. A prompt for an offline device is a 409.
6. No secrets in messages (existing secret patterns refuse them, §580). Personal space only. One heavy job at a time on the Mac (`~/eri-dev/.heavy.lock`, phase 2).

### 771.2 PHASE 1 — a QuERI session seen and driven from ERI Chat and the web

**Server (`cli_remote.py`, `cli_sync.py`).**
- `GET /v1/code/cli/sessions/{id}/stream` (SSE; mirror events with `seq`, `state`, `request`, `ack`; resumes from `Last-Event-ID`; the existing `events?after=` poll stays as fallback).
  While someone watches, the poll answer tells the machine to flush every ~2 s instead of 10 s.
- State (`running|idle|waiting|offline`) rides on the existing poll heartbeat; stale > 2 min = `offline`.
- Messages on `POST …/machines/{id}/message`, closed kinds: `prompt {text}`, `interrupt`, `mode {mode}` (classic|plan|semi_auto|full_auto), `answer {request_id, decision: allow|deny, remember?}`.
  No command/path/tool field exists. Same nonce, rate limits (10/min), 60 s delivery TTL as §580.
- Approval relay: QuERI's question `request {id, kind, command, cwd}` is stored and sent as a notification of category `approval` (owner ERI Chat, §769) with the same card ERI Code uses; the
  answer is checked only for «still open and not expired». Full-auto and Semi-auto behave as in ERI Code: what they let through never asks; the rest comes to the phone (one extra rule: a mode
  change to Full-auto from the phone needs the same `auto_confirmed` as ERI Code, §144).
- Audit actions added: `answer`, `interrupt`, `mode`, `expire`.

**QuERI (`eri-pi/core/src/remote`, `approvals.ts`).** The remote turn stops being forced read-only: it follows the session's permission mode, like ERI Code (default stays what the terminal had; `Plan`
is the read-only one). `interrupt` aborts the turn; a question is shown on the terminal **and** posted to the server, the first answer wins, 45 s without one = deny. `mode` changes the session's
mode (the terminal footer shows it). The deny list and the exfiltration guard are unchanged. Footer `remote ●/▶/?/✗`. `eri remote log`.

**Apps (ERI Chat Android/iOS/desktop, shared `CodeController`) and web.** The QuERI viewer (§495) becomes a normal ERI Code chat screen: live stream, composer, Stop, the existing approval card, the
mode picker of ERI Code, a status chip, the banner «gira su <machine>», and a machines list with «Scollega». No new component where an ERI Code one exists; strings in IT/EN. iOS and the Apple build cannot be
verified on the server (checked by a person on the device).

**Protocol.** `prompt` `queued→delivered→accepted→done|refused|expired`; `request` `open→allowed|denied|expired`; errors `remote.offline|not_live|busy|secret|rate|revoked|question_closed` (`{"error":{"code"}}`).

**Tests.** Server: apps and web may send, another person and agents may not, interrupt, mode, request lifecycle (answer, deny, expiry, double answer), SSE resume, revoke, audit without content, nothing
model-facing imports the module (kept from §580). QuERI: mode follows the session, first answer wins, 45 s deny, interrupt. Clients: stream parse, card expiry, mode picker. Real server + real TUI + phone:
a manual run listed in the PR, not claimed.

**Estimate: 4 agent-days** (server 1.5, QuERI 1, Android + shared 1, iOS/desktop/web 0.5; iOS check by the owner).

### 771.3 PHASE 2 — ERI Code uses a QuERI device as executor (a simple extension)

An ERI Code chat in the ERI project gets «Esegui su» (server or a device, e.g. the Mac M3). It is **the same session and the same permissions as an ERI Code chat**: same modes, same approval card, same
read-only classifier (§744/`a0097623b`); the only difference is where the tools run. The runner's existing tools (read, list, run, write) are sent as jobs to the device's QuERI over the same poll channel and run there
by QuERI's own policy; results come back masked and size-capped (64 KB). Rules of 771.1 apply: «Scollega» returns the chat to the server runner with a visible banner, jobs expire in seconds, every command is
logged on both sides, a heavy job takes `~/eri-dev/.heavy.lock` (one at a time; a second answers `busy`), wall-clock limits per job. Start with the chat's mode set to Plan/Classic (reads free, writes ask), then
the owner widens the mode as in any ERI Code chat. SSH from the server stays the fallback. No other tiers or allowlist files.

**Estimate: 3 agent-days** (server executor channel 1.5, QuERI jobs + lock 1, apps/web «Esegui su» + header 0.5).

Total **about 7 agent-days**, two PRs, each from `main`.

### 771.4 Decision for the owner (max 2)

1. **Phones may send and answer in phase 1** (lifting §580's «web login only»), protected only by the VPN, the existing tokens, the 45 s expiry and «Scollega». Recommendation: **yes**: the point is answering on the phone.
2. **Full-auto from the phone on a device** is allowed as in ERI Code (with confirmation) or blocked remotely? Recommendation: **allowed with the confirmation of ERI Code**, since it is the mode already used there.

### 771.5 Not verified

Nothing here was run. The names of `policy.ts` functions, the approval card component and the runner's tool names must be re-read at implementation time.

### 771.6 Implementation log

**Phase 1, PR (a) server (`assist/code/cli_remote.py`):** SSE `GET /v1/code/cli/sessions/{id}/stream` (`mirror` with `id:` = `seq`, resumes from `Last-Event-ID` or `?after=`; `state`, `request`, `ack` as snapshot-then-changes; heartbeat comment; ends after `CODE_CLI_STREAM_MAX_S`, 300 s, and the client reconnects; 4 streams per person).
Messages `POST …/machines/{id}/message` with `kind` = `prompt|interrupt|mode|answer` (default `prompt`, so §580 clients keep working), `extra=forbid`, `mode` and `answer` need a machine that speaks protocol 2 (`proto=2` on the poll; older machines answer 409 `remote.unsupported`).
Who drives: `driver()` = the browser with a real login or a token ERI Code accepts for the owner; not `lan:`, not unrestricted, not a CLI machine token, not an agent token. `restore` stays web-login only; `revoke` («Scollega») is open to the apps.
`mode` to Semi-auto / Full-auto needs `auto_confirmed: true` (422 `remote.auto_confirm`), as in ERI Code. Machine side: `POST /v1/code/cli/remote/requests` (`{kind, command, cwd}`, secret masked, expires in `CODE_CLI_REMOTE_Q_TTL`, 10..120, default 45) and `…/requests/{id}/resolve` (the terminal answered first); the phone answers with `answer {request_id, decision, remember}`, checked atomically for «still open and not expired» (409 `remote.question_closed`). A push of category `approval` goes to the owner (best effort, no command text; `CODE_CLI_REMOTE_NOTIFY=0` turns it off).
The poll answers `{messages, watch, flush_s}` (2 s while a stream is open, else 10) and takes `state=running|idle|waiting`, `mode`, `proto`; the state is `offline` after 120 s without a poll, `waiting` while a request is open. Rate: 10 prompts/min and 30 control messages/min per person. Audit adds `request`, `answer`, `interrupt`, `mode`, `expire` (ids and lengths only). Revoke expires open requests and waiting messages.
Not verified: a real device and a real phone; the push delivery of the `approval` category (only unit-tested off); the web proxy allowlist for the new routes (PR c).
### 771.7 Implementation log: QuERI side (phase 1, PR b)

`eri-pi/core/src/remote/remote.ts` (`RemoteDrive`), `questions.ts` (`RemoteQuestions`), `log.ts`, `approvals.ts` (`remoteAsk`, `remoteStarted`).
When remote control is on and the mirror too, a session is **driven** (unless `ERI_REMOTE_READONLY=1`, or the signed approvals of §677 are configured, which keep their own read-only gate): a prompt from the phone/web starts a turn under the session's permission mode (Classic=ask, Plan, Semi-auto=auto, Full-auto=bypass; Plan is the read-only one). The poll sends `state`, `mode` and `proto=2`; the terminal footer shows `remote ●` idle, `▶` running, `?` waiting for an answer, `✗` revoked.
A question the terminal would ask is shown there and posted (masked by the mirror's redactor) to `POST /v1/code/cli/remote/requests`; the first answer wins and closes the other card; a phone card that nobody answers expires after the server's 45 s, which is a No for a turn the phone started, while a turn typed at the keyboard keeps its dialog. `interrupt` aborts the turn and denies open questions; `mode` sets the mode (the phone already confirmed Semi/Full-auto, the server insists on `auto_confirmed`); `answer` only reaches a question this machine opened. A 403 on the poll stops the loop, aborts the running turn and denies what is open. While someone watches (`watch`/`flush_s` of the poll answer) the mirror flushes every 2 s.
`eri remote log` prints `remote-log.jsonl` (0600, capped, in the agent dir): time, session, command, decision, result.
A session becomes driven only when the SERVER proves it speaks §771 (its poll answer carries `flush_s`, held in `RemoteGate.driven`): against an older server every remote turn stays read-only (§580), no question is posted and `interrupt`/`mode`/`answer` are refused. In a turn the phone started, a question the server did not take or that nobody answered is a No (nobody is at the keyboard to wait for).
Not verified: a real terminal turn driven from a real phone; Pi's behaviour when a pending `select` dialog is aborted by a signal, checked only against a fake (the dialog code treats an aborted select as «no answer»).
