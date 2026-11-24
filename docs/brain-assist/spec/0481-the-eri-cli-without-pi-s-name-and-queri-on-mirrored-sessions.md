## 481. The `eri` CLI no longer shows Pi's name, keeps its credit, and QuERI marks mirrored terminal sessions (2026-11-24, branch `feat/cli-queri-pi-out`, stacked on §480)

Step 2 of 2 of the QuERI review. Pi stays what it is, a pinned **dependency run unmodified** (no fork, no patch); what changes is
what a person sees. ERI's own documents keep naming Pi where they explain the architecture (ADR 0006, §93, this file).

### 481.1 What Pi calls itself

Pi reads its name and its config folder from the `piConfig` of the `package.json` it starts from, and honours `PI_PACKAGE_DIR`.
At start the CLI builds `~/.eri/agent/.runtime/` (`cli/src/identity.ts`): **Pi's own package.json** with `piConfig` set to
`{name: "eri", configDir: ".eri"}` (name, version, licence field untouched) plus a symlink for each other entry of Pi's real package
(`dist`, `docs`, `examples`, `README.md`, …), and sets `PI_PACKAGE_DIR` to it before Pi is imported. Consequences, all from Pi's own code:

| Before | Now |
|---|---|
| `pi install …`, `pi config`, hints «run `pi -ne`» | `eri install …`, `eri config`, `eri -ne` |
| terminal title/logo `π` | `eri` |
| Pi's variables `PI_CODING_AGENT_DIR` / `…_SESSION_DIR` | `ERI_CODING_AGENT_DIR` / `ERI_CODING_AGENT_SESSION_DIR`, which eri already documented |
| project-local settings, skills, extensions in `.pi/` | `.eri/` (where `.eri/no-sync` already lived). A project's `.pi/` is no longer read by `eri`; copy it to `.eri/` if wanted |

`.eri/` as Pi's project folder (checked in Pi 1.3.0's `trust-manager.js`): only its trust-gated entries (`settings.json`, `mcp.json`,
`extensions`, `skills`, `prompts`, `themes`, `SYSTEM.md`, `APPEND_SYSTEM.md`) make Pi load project resources or ask «Trust project
folder?»; eri's own `.eri/no-sync` and `.eri/exclude` are not among them, and a print-mode run in a folder holding only `.eri/no-sync`
behaves exactly like one without it (tested by hand against the fake relay). The directory mirrors Pi's real layout (a nested
`node_modules` is linked too); the advisor round trip was re-run from a packed, installed tarball with the identity active. Sessions
and the token of a login made with the previous build survive: `eri -c -p` on the new build resumed the earlier turn from the same home.

**Where eri's state already was** (checked, nothing to migrate): `~/.eri/agent` since §93, never `~/.pi`; sessions, credentials and
`advisor.json` are under it. A person's own `~/.pi`, `PI_CODING_AGENT_DIR` and `PI_PACKAGE_DIR` are neither read nor touched
(`PI_PACKAGE_DIR` is dropped). If the directory cannot be made (read-only home, no symlinks) Pi simply keeps its own name.
Not changed: Pi's other `PI_*` variables (`PI_OFFLINE`, `PI_SHARE_VIEWER_URL`…), which Pi names itself.

`eri --help` works without a login: eri's own commands under the title `eri X: ERI Code in your terminal.`, then Pi's own option list
with Pi's title line and its `update` command removed (`eri update` is eri's). A test asserts that no help line says `pi` outside Pi's
own environment variables and URLs.

### 481.2 The credit (never removed)

- `eri about` and `eri --version --verbose`: what eri is built on (Pi version, repository, MIT, © 2025 Mario Zechner, Earendil Works;
  pi-advisor by RimuruW, MIT) and where the texts are; `eri about --license` prints them. `eri --version` keeps its one line.
- The package ships `third-party/pi-LICENSE` (a copy of the upstream `LICENSE`) and `third-party/pi-advisor-LICENSE`; `pack.mjs`
  includes them and the advisor's own `LICENSE`. `THIRD_PARTY_NOTICES.md` names the holder and the commands. `/doctor` and `eri doctor` still print `Pi <version>`.
- The README's last section, «Built on Pi», says the same.

### 481.3 QuERI on mirrored sessions

Web (`mem0-dashboard`): a row with `origin: "cli"` (§253) in the ERI Code list, and the header of its read-only transcript, show the
small QuERI (`queriSvg()` of `js/chat/queri.js`, the one copy of the dashboard; no new one) with the label and tooltip
`ERI CLI · <machine>` (`tab.chat.code.cli.badge`, it/en). The row stays read-only. Test: `tests/code-cli.test.mjs` (the badge holds the
dashboard's own SVG, the machine is escaped).
**Android and iOS: not done, on purpose.** They do not list mirrored sessions at all (no `include=cli`, no viewer; §253 left that as the
apps' follow-up), so there is no row to put the duck on. Adding it there means building that list and viewer first, then the badge
from the existing `QueriPixels.kt` / the shared core.

### 481.4 Layout against ERI Code

Same: QuERI, the project/model/access facts, the activity wording (`tab.chat.code.activity.*`), the four permission modes and their
meaning, the policy matrix, the advisor and its paid consent. **Residual differences** (listed in
`docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md` §5.2, not fixed here): no queue, «loading the model», prefill or
retry states in the activity line (the relay does not stream the egress's live activity to a local session); no planner/plan state,
no `mode` fact, no internet-allowed indicator; the approval is a local three-way choice, not a card with «only this / for the
session / revoke»; no diff, keep/discard/PR flow (the CLI works in the folder you started it in); the footer carries `access`, `sync`,
`eri-server` as plain text instead of chips.

### 481.5 Residual Pi text a person can still meet (cannot be changed without a fork)

`Report a bug to the Pi developers` and `https://pi.dev/changelog` in Pi's `/changelog` and error screens, `Radius is a service crafted for
Pi…` in some screens, the `tmux … Pi works best with csi-u` hint, `PI_*` environment variable names, and `/share`, whose default viewer is
`https://pi.dev/session/` (a third-party host: `PI_SHARE_VIEWER_URL` overrides it). These are Pi's strings; an upstream PR to make
them configurable is the way (design §5 rule), not a patch.

### 481.6 Tests, not verified

`cli/test/queri-pi.test.ts` (identity directory built/refreshed/failing soft, help filter, about, licence texts present and real, notices,
and the built `eri`: `--help` without a login, `about`, no `~/.pi` created, a person's `PI_*` ignored); the existing e2e suites run with the
identity active; also run once from the packed tarball in a clean prefix. Not verified: an interactive terminal (the TUI under the new
name, `/changelog`, `eri install`), and a pre-existing real `.pi/` project folder.
