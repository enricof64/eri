## 580. Remote control of the `eri` CLI from ERI Chat/Code, phase 1: a message from the web starts a read-only turn (2026-11-26, branch `feat/cli-remote-control`)

Phase 1 of `_plans/cli-remote-control-20261126.md`, which merges phases 0-2 of `docs/design/2026-11-25-eri-cli-remote-control.md` **minus the signed frames**.
A person signed in on the web with the identity provider can type ONE message to an `eri` session open on their own machine; the machine runs it as a
**read-only** turn. Nothing here runs a command, writes a file or approves anything. Off by default on three levels. Not verified against a real server and a
real terminal session (see 580.7).

### 580.1 Switches (all off by default)

| Level | Switch |
|---|---|
| Server | `CODE_CLI_REMOTE=1` and `CODE_CLI_SYNC=1` (without the mirror there is nothing to watch). Off: every route answers 404 `cli_remote.disabled`, `config` answers `{enabled:false}` |
| Machine | `eri remote enable` (a terminal, a typed «yes», refused with `-p`, in a pipe and with `ERI_TOKEN` from the environment, refused when `eri sync disable` is on) · `eri remote disable` · `eri remote status` |
| Session | only the TUI, only the `eri` provider, not under `.eri/no-sync`, never print/json/rpc, never in CI |

Other env: `CODE_CLI_REMOTE_TTL` (seconds a message may wait for delivery, default 60, 10..300). Personal space only (a work-space principal gets 409).

### 580.2 Channel separation (the point of this section)

- **Who may send:** only the owner's browser with a real login: `web:<owner>` with `identity_source == "oidc"` (the dashboard's OIDC port, SPEC §26.3/§39.6;
  the same rule as `approvals.web_approver` without its `OPS_OWNERS` list: who may use ERI Code is `require_code`'s call). **Refused (403 `remote.web_only`):**
  the LAN identity, a proxied identity without the `oidc` source, every bearer token (phone, app, the CLI itself, an agent), an unrestricted token. A cross-site
  browser request is refused by `cross_site` (403 `auth.cross_origin`).
- **Not a tool.** The routes are plain REST; no orchestrator, agent, internal route or `/v1/chat/completions` path imports `assist/code/cli_remote.py` (a test
  greps the package) and no tool of the model names it. The device protocol (`device_tools`/`device_action`/`action_result`) is deliberately NOT
  reused: that is the channel through which the *model* asks a device to act, which is what an injected page or mail would use.
- **The payload is text and nothing else:** `{session, text, nonce}`, `extra=forbid` (no mode, command, tool or access field), 1..4000 characters, control characters
  removed, refused (422 `remote.secret`) when it still matches a high-confidence secret pattern.
- **The machine** is the token's name and only a CLI-kind one (`eri-cli-<owner>-*`, `app-<owner>-eri-cli-*`): a phone token (`app-<owner>`) cannot pose as a machine
  (403 `remote.not_a_machine`). On top, a **machine secret** (`ecm1.…`) returned once by `arm`, stored hashed (sha-256) on the server and 0600 in `remote.json` on
  the machine, sent as `X-ERI-Machine` on every poll/ack/disarm. A second `arm` rotates it (the first connection gets 403 and stops); a revoke deletes it.

### 580.3 Server (`brain-assist/assist/code/cli_remote.py`)

Tables in the mirror's store (`CODE_CLI_STORE`): `cli_machines`, `cli_remote_inbox`, `cli_remote_audit` (no content, only ids and lengths, 2000 rows per person).

| Machine side (outbound only; not in the dashboard's nginx allowlist) | |
|---|---|
| `GET /v1/code/cli/remote/config` | `{enabled, ttl_s, max_text, poll_max_wait_s, web_sender}` |
| `POST /v1/code/cli/remote/arm` `{name}` | → `{machine_id, secret}`; 403 `remote.revoked` for a revoked machine (the web must allow it again) |
| `POST /v1/code/cli/remote/disarm` | secret required |
| `GET /v1/code/cli/remote/poll?sid=&wait=` | heartbeat + long-poll (≤ 25 s) → `{messages:[{id, session, text}]}`; 403 `remote.revoked` when disarmed/revoked; 60 polls/min. `sid` names the live session: it is the only one a message may target |
| `POST /v1/code/cli/remote/messages/{id}/ack` `{status: accepted\|refused\|done, why}` | outcome |

| Web side (nginx allowlist: `code/cli/remote/(config\|audit\|machines\|machines/m_<20 hex>/(revoke\|restore\|message\|messages))`) | |
|---|---|
| `GET …/machines` · `GET …/machines/{id}/messages` · `GET …/audit` | any client of the owner (read-only) |
| `POST …/machines/{id}/message` | **web login only**. 409 `remote.not_armed`/`remote.offline` (no poll in the last 45 s)/`remote.not_live`; 429 `remote.rate` (10/min per person) or `remote.busy` (3 waiting per machine); idempotent by `nonce` |
| `POST …/machines/{id}/revoke` · `/restore` | web login only. Revoke kills the secret at once and expires what is waiting; `restore` only lets the machine arm itself again |

A message is **never queued for later**: it expires after `CODE_CLI_REMOTE_TTL`, and a machine that is not polling answers 409 to the sender. It is handed out once
(`queued → delivered`, atomic). State survives a restart (sqlite; nothing lives in memory but the rate counters).

### 580.4 The machine (`eri-pi/core/src/remote/remote.ts`, installed ONLY by the CLI)

`createEriExtension({remote, sync})` installs it; the default export and the runner's `pi -e` never do, and it is never installed without the mirror. A long-poll loop
over HTTPS (`redirect:"error"`, 8 s/30 s timeouts, answers treated as data: ids checked, text cleaned and capped at 4000). On a message it refuses (ack `refused`) when
the agent is not idle, a remote turn is already running, or the message names another session; otherwise it shows the text in the terminal with a READ-ONLY notice, closes
the gate, calls `pi.sendUserMessage` and acks `accepted`; `agent_end` opens the gate and acks `done`. A turn that never starts releases the gate after 30 s. When the server
answers 401/403/404 to a poll the loop stops and `remote.json` is switched off. Footer: `remote ●` / `remote ○` / `remote ✗`. While remote control is on the mirror flushes at
most every 4 s instead of 10 s (the server allows 20 uploads a minute per token): that is the «live» view.

**The read-only gate (`approvals.ts`, option `remoteTurn`), enforced on the machine, not by the server:** during a remote turn the terminal's mode is ignored (Auto and Bypass
too), the «yes for this session» list is ignored, the terminal is never asked, only `read`/`grep`/`find`/`ls` may run (`REMOTE_TURN_TOOLS`) and only when the policy allows them
outright (deny list, `.env`, keys and outside-the-project reads stay blocked); everything else, including bash, write, edit, web and MCP tools, is blocked. Tests: Bypass plus
a remembered «yes» still blocks bash during a remote turn.

### 580.5 Dashboard

The viewer of a mirrored session (SPEC §253.3) shows, when the server has remote control on and knows a machine with this session live: a dashed «Message this session»
composer with the banner «runs on <machine>, READ-ONLY», the status of the last message and «Revoke this machine». No composer when the machine is offline, not armed, showing
another session, or when the viewer is not the web login. The log refreshes every 3 s while the page is open. Strings in `en.json`/`it.json`. The ERI Chat conversation picker
does not list machines (decision: the general chat must not be able to aim at a machine); apps do not send in this phase.

### 580.6 Not done, on purpose (the design has the rest)

Approvals and anything that executes remotely (precondition: frames signed with a phone key pinned on the machine, design 2026-11-25 §2.2); WebSocket; app composers; work spaces;
auto-disarm after inactivity; `eri remote log`; the «eri is waiting for you» push; per-session budgets beyond the 4000-character, 10-per-minute and queue limits.

### 580.7 Tests and what is NOT verified

Verified: `brain-assist/tests/test_cli_remote.py` (off by default, the full arm/poll/send/deliver/ack path, every principal that must NOT send, isolation between people, TTL,
offline 409, live-session rule, revoke and rotation, hashed secret and content-free audit, structural check that nothing model-facing imports the module); `eri-pi/core/test/remote.test.ts`
(read-only gate in all four modes, remembered «yes», loop, refusals, install scope, hostile answers) and `eri-pi/cli/test/remote-cmd.test.ts`; dashboard `code-cli.test.mjs`, the
allowlist test, i18n and UI lints.
**Not verified:** a real server behind the reverse proxy, a real `eri` TUI with a real model (that `pi.sendUserMessage` starts the turn and `agent_end` follows), sleep/wake of a laptop,
the composer in a browser (never rendered).

### 580.9 Amended by §854 (a crew's remote slot)

§580.2's «not a tool» stands for every model. One narrow door is added for the **crew runner** (deterministic code): `cli_remote.crew_drive`, under a per-machine
opt-in given from the browser with a real login and a per-slot opt-in with ERI Code's consent levels (default `classic`). The structure test now allows
`crews/remote_slot.py` as the only other importer. Details: §854.4.

Security review follow-up (§854.16): the door `crew_driver` for creating/changing/confirming/starting such a crew, `crew_machine` with ERI Code's own gate and the protocol-2 requirement, the machine's earlier mode restored in a `finally`, audit rows with the crew and run ids, and an import test that lets only `crews.*`, the job body and the scheduler reach `remote_slot`/`runner`.
