## 93. `eri`: ERI Code in the terminal, Pi re-bodied on a layer shared with the runner (2026-10-20, branch `feat/eri-cli-m0`)

`eri` is Pi (MIT, pinned) with the ERI layer loaded in-process: the same engine ERI Code runs in its sandbox,
on the person's own machine (Mac, the server over ssh, Termux). Architecture and auth staging: ADR 0006. Plan:
`_plans/eri-cli-plan.md` (milestones M0–M3).

### 93.1 Layout

> Since 2026-12-26 the directory `eri-pi/` is `apps/eri-cli/` (npm package names unchanged); the paths below are the historical ones.

| Path | npm | What |
|---|---|---|
| `eri-pi/core` | `@enricof64/eri-pi` | The shared ERI layer, a Pi package/extension: QuERI header, `eri` provider (M0). Loaded by the CLI in-process; by the runner with `pi -e` from M1 (with `gate.ts` and the mode prompts moved here). |
| `eri-pi/cli` | `@enricof64/eri` (bin `eri`) | Calls Pi's `main()` with the layer; owns `--version`, `login`, `logout` and the starting model. |

One npm workspace and lock (`eri-pi/package-lock.json`). Node ≥ 22.19. CI: `checks.yml` job `test-eri-pi`
(`npm ci`, `tsc --noEmit`, build, `node --test` on the compiled tests). `pin-check.py` keeps a single Pi
version across `code-sandbox/tools` and `eri-pi` (`pi-pin-diverged`).

### 93.2 Commands and environment (M0)

| | |
|---|---|
| `eri --version` | `eri X (eri-pi Y) · Pi Z (MIT, earendil-works/pi)` |
| `eri login [--base-url URL] [--model ID] [--token-stdin] [--no-verify]` | Stores an OpenAI-compatible endpoint and its bearer. The token comes from stdin or is typed without echo, **never** from argv. It is checked with `GET {URL}/models` (401/403 → exit 4, not stored; unreachable → exit 1 unless `--no-verify`). |
| `eri login SERVER [--provider ID\|--no-provider]` | With providers on the server (§94), «Accedi con <provider>» first: device grant (URL + code), the `id_token` exchanged for an `app-<user>-eri-cli-<host>` device token (`ERI_DEVICE_NAME` overrides the host); otherwise / option 2 / `--no-provider`, the paste as above. |
| `eri logout` | Revokes the token on its server (`POST /v1/auth/logout`, best effort), then removes it. |
| `eri [--color truecolor\|256\|none] [--lang it\|en] …` | Everything else is Pi's (`-p`, `-c`, `-r`, `/model`, …). |

Starting model: when the person did not choose one (`--provider`, `--model`, `--models`), is not resuming
(`-c`, `-r`, `--session`, `--fork`) and Pi's `settings.json` has no `defaultProvider`, `eri` adds
`--provider eri --model <stored model if offered, else the endpoint's first>`.

Exit codes (print/JSON mode): `0` ok, `1` usage, `4` authentication (no login, or the endpoint rejects the
token). Interactive mode starts anyway, without the `eri` provider.

| Variable | |
|---|---|
| `ERI_TOKEN` | Bearer for CI; wins over the stored login. Read once, then **deleted from the environment** before Pi starts (the agent's shell tools inherit it). |
| `ERI_BASE_URL` | Endpoint, over the stored one. |
| `ERI_CODING_AGENT_DIR` | Pi's agent dir for `eri` (default `~/.eri/agent`); `ERI_CODING_AGENT_SESSION_DIR` likewise. A person's `PI_CODING_AGENT_DIR` is ignored. |
| `ERI_LANG` | `it`/`en` for eri's own strings (then `LC_ALL`, `LC_MESSAGES`, `LANG`). |
| `ERI_ALLOW_HTTP=1` | Allow plain http to a public host (otherwise only https, or http to loopback/private addresses). |

Files in the agent dir: `eri.json` (endpoint, preferred model; no secret) and `eri-credentials.json`
(`{"token"}`, mode 0600, directory 0700; `eri` warns when it is readable by others). Pi's own files
(`settings.json`, `auth.json`, sessions) live beside them. Pi's version check and telemetry are off.

### 93.3 The `eri` provider

Provider id `eri`, API `openai-completions`, every model `{input: [text], reasoning: false,
contextWindow: 122880, maxTokens: 16384, compat: {maxTokensField: "max_tokens", supportsStore: false}}`:
the same entries the runner writes in Pi's `models.json` (`PiEngine.config_files`); a test reads
`engine.py` to keep them equal (§480: a paid model also carries the `· API` tag and the server's price). The list comes from `GET {base}/models` at start (5 s; the code-egress
answer is the token's model list); when that fails, the stored model alone. Tokens must be RFC 6750
token68 (`[A-Za-z0-9._~+/=-]{8,4096}`), so Pi can never expand them as `$ENV` or run them as `!command`.
Requests never follow redirects.

### 93.4 The header (interactive terminal only)

QuERI (25×25 px as 25×13 half-block cells, the §90.3 pixels; a test keeps the web, Android and CLI copies
equal) with the facts beside it: `ERI Code · eri X (Pi Y)`, the §90.3 greeting, project (`repo · branch`,
read from `.git` without running git), model (follows `/model`), access (`locale · ~/path`), key hints.
≥ 60 columns side by side, 40–59 stacked, < 40 text only. Colour: truecolor (`COLORTERM`, `PI_TRUE_COLOR`),
256 colours (cube and grey ramp by OKLab distance, never the themed 0–15), or a monochrome silhouette
(`NO_COLOR`, other terminals); on a light theme the white outline is drawn light grey. Never in print,
JSON or RPC mode, so the runner's Pi never draws it. Static in M0 (sweep and animation: M1/M2).

### 93.5 Logging in to an ERI server, and its models for a local session (M1, branch `feat/eri-cli-m1-llm`)

**Login.** `eri login [SERVER] [--pair CODE|QR] [--model ID] [--token-stdin] [--no-verify]`. What the person
pastes (stdin or a hidden prompt; `--pair` for the single-use code only) is read like the phone apps read the
«Collega l'app» QR (§4.A-bis): the QR JSON, the `brain://add-profile?…` URI (both carry the server), a bare
`sbpair_…` code, or a bare token. A code is exchanged once with `POST {server}/v1/app/pair` for the device
token (`sbmcp_…`); the token is then checked with `GET {server}/v1/code/llm/v1/models` and stored
(`eri-credentials.json`), with `server` and `baseUrl = {server}/v1/code/llm/v1` in `eri.json`. Errors:
used/expired code → exit 4; 401/403 → exit 4 «the server does not enable ERI Code for this token»;
404 → exit 1 «local sessions off (`CODE_LOCAL_LLM=1`)». `ERI_SERVER` sets the server for `login` and runs.
`--base-url URL` keeps the M0 raw endpoint. The Pocket ID device flow (plan §5) needs an `eri-cli` OIDC
client first: not in this step.

**brain-assist `/v1/code/llm/v1`** (`assist/code/local_llm.py`, off unless `CODE_LOCAL_LLM=1`):

| | |
|---|---|
| `GET /v1/code/llm/v1/models` | `{object: list, data: [{id, object, owned_by: eri, name, context_window, max_tokens, paid}]}`: the caller's available Code **executor** models (registry ids, BYOK included, §73). |
| `POST /v1/code/llm/v1/chat/completions` | OpenAI request (≤ 8 MB). `model` must be one of those ids (404 `code.model`); a paid model checks the budget (402). `model` becomes its upstream id and the body is relayed to `CODE_EGRESS_URL` (`http://code-egress:8080/v1`) and streamed back as is (`Cache-Control: no-store`). 502 `code.egress_down`. Errors in the OpenAI shape `{error: {message, type, code}}`. |

Who: `service.require_code` — the same rule as remote ERI Code (CODE_OWNERS from their own clients, or a
work space's code role). Default client patterns gain `eri-cli-<owner>-*` (and `eri-cli-<person>-*` in
work spaces). Nothing is stored and no body is logged.

The relay asks the runner for an egress token: **code-runner `POST /egress-tokens`** (runner bearer)
`{sid: "local-<hex>", models: [upstream ids], ttl_s: 60–3600 (900)}` → `{token, expires_in}`, an ordinary
`ecs1` token **without** `reg` or `mcp` claims, for a `local-…` id only (never a runner session's).
brain-assist keeps it in memory per person + client + space and asks again a minute before it expires or
after an egress 401 (once). `sid = local-` + 24 hex of sha256(user, token name, space): code-egress's
activity and its `user=eri-code:<sid>` tag are per CLI device.

Why a relay rather than a public route to code-egress (plan §6.1): the calls still pass through code-egress
(GPU priority, activity, LiteLLM key swap, usage tag), the client holds one credential that the dashboard can
revoke, and no new public route or compose network is needed.

### 93.6 The live terminal: activity line, QuERI's sweep, `/whoami`, `/doctor` (M1, branch `feat/eri-cli-m1-ux`)

- **Activity line** (`eri-pi/core/src/activity.ts`, Pi's working message): the phase, the seconds in it and its
  numbers, with the web's words (`tab.chat.code.activity.*`) and formats (`fmtElapsed`, `fmtTok`, `fmtRate` of
  `js/chat/code.js`; a test imports the dashboard module and compares): `Aspetto il modello · 0.4 s`,
  `Scrivo · 3.1 s · 42 tok/s · 380 tok · ttft 0.8 s`, `Eseguo bash · 1.2 s`, `Aspetto la tua approvazione`,
  `Condenso il contesto`. Tokens while streaming are counted per delta; the message's `usage` replaces the
  count. A pure reducer over Pi events, so the runner can reuse it (plan §6.4, M2).
- **Motion** (decision 7): at start a diagonal wave of the orb v2 colours (amber → lilac → aqua) crosses the
  duck once in 1.2 s; only coloured cells change, the outline never moves. The working indicator is a
  two-cell mini-QuERI turning through the same gradient. 12 fps in a local truecolor terminal, 6 over ssh
  (`SSH_CONNECTION`/`SSH_TTY`), still on 256 colours, `NO_COLOR`, non-TTY, `--no-anim` or `ERI_NO_ANIM=1`.
  Timers start in `session_start` and stop at `session_shutdown`.
- **Commands**: `/whoami` (`GET {server}/v1/me`: name, user, token name) and `/doctor` (versions of eri,
  eri-pi, Pi and node; the server's models for this token; who; where the config and the token are and
  whether the token file is private). Pi's own commands stay (`/model`, `/resume`, `/tree`, `/compact`,
  `/session`, `/hotkeys`…); `eri -c` / `eri -r` resume local sessions as in Pi.

### 93.7 Approvals in the terminal: the runner's policy, shared (M1, branch `feat/eri-cli-m1-approvals`)

Pi alone never asks; `eri` asks before every tool call the policy does not allow (ADR 0005: capability, not
autonomy).

- **One policy, two implementations, one set of rules and vectors.** `eri-pi/core/policy/rules.json` holds
  the deny list and the two ask lists of `policy.py` (default and full-access regime); `golden.jsonl` holds
  ~250 tool calls with `policy.py`'s decision (generated by `policy/gen_golden.py`). The TypeScript port
  (`eri-pi/core/src/policy.ts`) must match every vector in its tests; code-runner's
  `tests/test_policy_golden.py` checks that `policy.py`'s defaults equal `rules.json` and that it still
  gives the same decisions. The runner itself is unchanged.
- **Local configuration**: workspace = the current directory (+ `/tmp`), the protected agent dir is eri's
  (`~/.eri/agent`: the token; denied to `read`/`grep` and to any bash reference, absolute, `$HOME/…` or
  `~/…`), full-access rules (the machine has the internet). Two local differences: a write outside the
  workspace **asks** (the sandbox refuses it), and the deny list (docker, sudo, ssh, …) **asks** too, but is
  never approved by a mode.
- **Modes** (§25.17, the web's labels `tab.chat.code.perm.*`): Ask (default: the policy as is), Auto
  (workspace-scoped asks pass; destructive and external still ask), Plan (reads pass, edits refused, any
  command asks: the runner's read-only classifier of ADR 0004 is not ported yet), Bypass (every ask passes,
  except the `noAuto` ones). Auto and Bypass need a confirmation. `--access MODE` at start, `/access MODE`,
  Shift+Tab cycles Ask → Plan → Auto (on first run eri moves Pi's thinking-level cycle to Alt+T in its own
  `keybindings.json`; an existing file is never changed). The footer shows the mode.
- **The question**: `⚠ ERI asks: <command or path>` / `rule: <reason> · <project|external|destructive>`, then
  Yes / Yes for this session / No (Esc = no). «For this session» remembers that rule for that exact call. The
  activity line says «Waiting for your approval». Without a terminal (print/JSON) the call is refused with a
  reason that tells the model to stop; `--access auto|bypass` is the headless way.

### 93.8 Installing and updating (M1: npm only, decision 8)

- `cd eri-pi && npm ci && npm run pack` → `eri-pi/release/enricof64-eri-X.tgz` (the CLI with eri-pi
  **bundled**, Pi and its dependencies fetched from npm with the pinned versions) and `latest.json`
  `{version, tarball, sha256, pi}`. The bundled copy has no `peerDependencies` (npm would count Pi's packages
  as bundled and leave them empty).
- Install: `npm install -g ./enricof64-eri-X.tgz` (Node ≥ 22.19; Termux: `pkg install nodejs-lts`), or from
  the server: `npm install -g https://<server>/app/eri/enricof64-eri-X.tgz`.
- `eri update [--check]`: reads `ERI_UPDATE_URL` or `{server}/app/eri/latest.json`, compares versions,
  downloads the tarball (no redirects), checks the sha256 and runs `npm install -g` on it. The tarball name
  is validated (`[A-Za-z0-9._-]+\.tgz`, resolved next to `latest.json`).
- Not yet: the npm registry (the package is unpublished), bun binaries, Homebrew, the release workflow (M2).

### 93.9 The runner loads the shared layer (M1, first real parity step)

- The sandbox's Pi extension (the policy gate over RPC, the `host_*` and `graph_*` tools) moved unchanged
  from `code-sandbox/gate.ts` to `eri-pi/core/src/runner/gate.ts`. The `code-sandbox` image copies
  `eri-pi/core` (`package.json`, `src/`) to `/opt/eri/eri-pi` from the same commit; the runner starts Pi with
  `-e /opt/eri/eri-pi/src/runner/gate.ts` (`engine.GATE`; jiti, no build step in the image). Behaviour is the
  same: what Pi asks, when, and what a missing answer does (fail closed) are covered by a test of the layer.
- The session-mode prompts (`propose`, `apply_task`, `verify`, …, OpenSpec translations with their NOTICE)
  moved from `code-runner/code_runner/prompts/` to `eri-pi/core/prompts/`. The `code-runner` image copies
  them back next to `modes.py`; a repository checkout reads them in place (`CODE_PROMPTS_DIR` overrides).
- `images.yml`: `code-sandbox` rebuilds on `eri-pi/core/src` and `eri-pi/core/package.json`, `code-runner`
  on `eri-pi/core/prompts` (the `.md` exclusion of the catalogue still applies to prompt-only edits, as
  before).

### 93.10 Themes, and the headless refusal (M1)

- `eri-pi/core/themes/eri-dark.json` and `eri-light.json`: Pi's own dark and light themes with the orb v2
  palette — accent and accent borders amber (`#F4B860`; a darker amber on light), Markdown code aqua, the
  violet of Pi lilac. The CLI passes their directory as Pi's `--theme` (they must be known before the
  terminal starts, earlier than `resources_discover`); as a Pi package they come from `pi.themes` and
  `resources_discover`. A test keeps
  every colour token of Pi's themes present, so a Pi bump that adds tokens fails loudly. On first run the CLI
  writes `settings.json` with `"theme": "eri-light/eri-dark"` (Pi follows the terminal's appearance), only
  when Pi has no settings yet.
- Without a terminal, a refused call says why and which `--access` would let it run: `auto` for a
  project-scoped rule, `bypass` for an external or destructive one, none for the dangerous list.

