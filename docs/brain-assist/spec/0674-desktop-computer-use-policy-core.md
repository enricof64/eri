## 674. Desktop computer use, phase 3a: the policy core and the action log (2026-11-27, branch `feat/desktop-computer-use-3`)

Phase 3 of `design-desktop-computer-use-20261125`, first half. It adds the **rules** that every computer action must pass, as pure Rust that is fully
tested on any OS, and the local log. It is deliberately **not wired** to anything: the device channel is a separate, still open PR (§673) and no tool exists
yet, so this change alters no behaviour of the app (`#![allow(dead_code)]` in both modules says so). The native windows (approval, settings, indicator, recent actions) and the
wiring are phase 3b, in whichever PR lands second; stacking the two PRs was avoided on purpose.

### 674.1 `computer_policy.rs`

- **Levels** L0 off (the default; an unknown stored number is also off), L1 ask always, L2 ask for new things, L3 auto with log.
- **`decide(facts, ctx)`**, in this order: kill switch engaged -> refuse `stopped`; L0 -> refuse; **hard refusals** (a blocked path, an app on the privacy denylist for
  screen/keyboard/clipboard-read/script, typing into a secure field) -> refuse at every level; metadata runs; L1 asks; at L2/L3 reads inside a granted folder and read-only
  commands run, writes inside a read/write grant, clipboard write and notifications run only at L3, everything else asks (a yes is remembered 24 h per tool and scope);
  **never automatic and never remembered**: trash, screen, mouse/keyboard, scripts, clipboard read, anything that sends data out, any command off the allowlist. After that:
  at most 30 automatic runs in a sliding hour (`RateCap`) and a turn's 11th action asks again. An expired approval is a refusal (`APPROVAL_TIMEOUT_S` = 120).
- **Kill switch** (`KillSwitch`): engaged from anywhere, only re-armed explicitly; `Remembered::clear` forgets every yes.
- **Commands.** `never_command(argv)` looks at the whole argv (so `env sudo`, `xargs sudo` do not slip by): `sudo su doas security osascript dd mkfs* chroot pkexec`, `launchctl` except `list`,
  `diskutil erase*`, `rm` with `-r/-f/--recursive/--force` ("use the Trash"), `chmod/chown -R`, and any argument on a blocked path. `command_egress` (curl, wget, nc, ssh, scp, rsync...) and
  `needs_shell` (`sh -c`, `env`, `xargs`...) are separate flags that force an unrememberable ask. `readonly_command` is a strict allowlist (ls cat head tail wc stat which pwd uname sw_vers, date/file/grep/rg/find/git status|log|diff|show
  with the flags that write or execute removed: `find -exec/-delete/-fprint`, `rg --pre`, `git diff --output`, `git -c`, `date -s`, `file -C`); anything not understood is not read-only.
- **Paths.** `blocked_path`: `.ssh .gnupg .aws .kube .config/gcloud`, Keychains, LaunchAgents/Daemons, `.env*`, `*.pem *.key *.kdbx *.p12 id_*`, browser profiles and cookies, shell profile files,
  `.git/config`, and this app's own config folder (`device.json`, `config.json`, the log).
- **`redact(text)`**: PEM key blocks, `Authorization/Cookie` header lines, known token shapes (`sbdesk_`, `sbmcp_`, `ghp_`, `sk-`, `AKIA…`, JWT) and `password|secret|token|api_key = value`. Best effort by shape, not a promise.

### 674.2 `action_log.rs`

`actions.jsonl` next to `config.json` (0600 on Unix), one JSON line per action, 30 days (`prune`, atomic rewrite) and an 8 MB cap. **Metadata only by construction**: the `Entry` type has no field for
contents, typed text, clipboard, screenshots or output (a test pins the exact key list); `target` is redacted, control characters removed, clipped to 300 characters; `args_hash` is the SHA-256 of the arguments.
A torn last line (crash) does not hide the others. The design named a SQLite file; JSON lines avoid a new native dependency and are enough until undo (phase 4) needs more.

### 674.3 Tests and what is verified

`cargo test --locked`: 64 tests green on Linux (Docker, Rust 1.100) and on the Mac M3 (scratch folder). They cover each rule above, including: every level against every kind, a remembered yes expiring after 24 h, the
sliding rate cap, the batch limit, hard refusals beating L3, ~20 refused and ~15 accepted commands, ~15 blocked and 5 allowed paths, redaction of five secret shapes, log privacy, pruning and torn lines. Secret-looking
fixtures are assembled at run time so the repository's secret scanners stay quiet.

**Not verified / not done:** nothing is connected: no approval window, no native switch, no tray "STOP", no shortcut kill switch, no indicator, no lock/sleep/idle detection, no "recent actions" window (phase 3b);
the path rules work on the text of a path, the canonicalisation (symlinks, `..`, TOCTOU re-check on the opened file) belongs to the file tools of phase 4; the redactor and the command lists are
heuristics and will miss shapes nobody listed; `decide` has never seen a real action.
