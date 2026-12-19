## 680. Desktop computer use, phase 3b: approval window, native switch, STOP, indicator, lock/idle, recent actions (2026-11-27, branch `feat/desktop-computer-use-3b`)

Second half of phase 3 of `design-desktop-computer-use-20261125`: the policy and log of §674 are now in front of every action the server sends over the channel of §673. Still ONE tool
(`computer.device_info`, metadata), still off by default. `apps/eri-desktop` only; nothing in the dashboard quick chat (`chat-quick.*`, `f384c593c`) and no server change.

### 680.1 What is wired

- **`device_channel.rs`**: the channel no longer decides anything. A `Host` trait (`enabled`, `locked`, `run`, `cancel`) answers; each action runs on its own thread (an approval can take two minutes
  and must not freeze the socket); the answer goes back through the read loop. The loop sends `state {enabled, locked}` whenever either changes, so the server stops offering the tool within a
  tick of the switch going off or the screen locking. `cancel` from the server dismisses that question.
- **`computer.rs`** (`Controller`, implements `Host`): locked -> refuse `device_locked`; else `decide` (§674) -> run, refuse, or ask. Off is reported to the server as `device_offline` (it must not learn how the person
  configured it). A yes counts only if the kill switch and the lock did not fire while the question was open. «Allow for 24 h» is kept only when the policy says that kind is rememberable. Every outcome is logged (`ask_approved`,
  `ask_denied`, `ask_expired`, `refused:<why>`, `run`, `stopped`) with `decided_by` also sent to the server (`desktop:person`, `desktop:policy:L1`). The question text is built here from the real arguments (never the server's
  `confirm_text`), redacted and clipped.
- **Approval window** (`ui/approve.html|js`, label `approve`, capability `approve` = `get_pending` + `answer_approval` only): always on top, on every Space, buttons Allow once / Allow 24 h (only if allowed) / Deny / Deny and stop ERI; Esc and the red
  button are a no; two minutes without an answer is `expired`, never a yes. Texts set with `textContent` (a test forbids `innerHTML`/`eval` in the bundled pages).
- **Native switch** (setup page, section «Computer use», commands `get_computer`/`set_computer`/`rearm_computer`, capability `setup` only): the ONLY way to turn it on; refused while stopped (re-arm first) and without a device grant. Level 1/2/3
  (default 1; `computer_level` in `config.json`). Turning it off forgets every remembered yes and closes open questions.
- **STOP**: global shortcut `Ctrl+Option+Cmd+.` (`Ctrl+Alt+Super+Period`; not Force Quit) and the tray item «STOP ERI NOW (computer use)», plus «Deny and stop». It engages the kill switch, forgets every yes, dismisses the questions,
  writes `computer_use:false` to `config.json` and the tray tooltip says STOPPED. Re-enabling needs the settings page: Re-arm, then the switch. The STOP shortcut is registered after the pill's (which starts with `unregister_all`).
- **Indicator**: tray tooltip always states the state (ON level N / STOPPED); a red always-on-top banner window (`indicator.html`, no capability, click-through) shows while an action runs and stays 3 s after it.
- **Lock / sleep / idle**: macOS only (`mac::screen_locked`: `CGSSessionScreenIsLocked`, or no console session; `mac::idle_seconds`). Polled every 2 s. Lock: every yes forgotten, questions dismissed, `locked:true` to the server, all actions refused
  `device_locked`. Idle for 30 min at level 2 or 3: computer use is switched off (not the kill switch). Other platforms: reported never locked, no idle stop (the design's Windows/Linux ports are phases 8-9).
- **Recent actions**: the last 20 log entries (what, decision, status; never contents) in the same settings section. No undo yet (nothing undoable exists before phase 4).

### 680.2 Tests and what is verified

`cargo test --locked`: 91 tests green on Linux (Docker, Rust 1.100) and on the Mac M3 (see 680.3), including: off looks like an offline device, metadata at every level and no content in the log, unknown tools refused without asking,
locked refused first, stop (kill switch, switched off, refuses even if the level is set again, one log entry per engagement), allow / deny / expire / remember for 24 h / not remembered when not allowed, level 1 asks every time,
«Deny and stop», an approval arriving after a stop or a lock is void, the batch limit (10) and hourly cap (30) via stand-in tools that exist only in tests, the question built from real arguments and redacted, lock transitions and
idle rule, frame parsing and the result-frame whitelist, the STOP shortcut parses, the capability files grant exactly the listed commands and no `remote`, the bundled pages inject no HTML, and the earlier WebSocket round trips with a fake host.

### 680.3 NOT verified (the Mac's screen was locked, so no GUI was started)

Not run at all: the approval window (look, focus, always on top over other apps and full-screen Spaces, the two-minute timeout in practice), the indicator window (click-through, position: fixed at x=200, y=8, not centred), the tray item and its
tooltip, the STOP shortcut registration on a real keyboard (it could collide with another app), the settings section's look, `CGSSessionScreenIsLocked` and the idle call on a real lock/unlock and sleep/wake, lock detection under fast user
switching. The macOS-only code (`mac.rs`) and all of `lib.rs` are compiled and unit-tested on the Mac, not exercised. The approval window is not hidden from screenshots (`NSWindow.sharingType`, phase 6). Idle polling needs no permission. The
`dismiss on lock` ordering against a question that is mid-render was reasoned, not seen. Windows and Linux behaviour of every window is untested.

### 680.4 First Mac session, checklist

1. Settings: the section appears; switching on without a grant says to sign in; after a sign-in on a server with `DESKTOP_COMPUTER_ENABLED=1` it switches on and the tooltip says ON level 1.
2. With an agent that lists `device:computer.device_info`, ask «which computer is this?»: at level 1 the red banner is not needed for metadata, no question appears (metadata runs), the log shows `run`.
3. STOP shortcut and tray item: the tooltip changes, the section shows «stopped» and Re-arm; the log has `stopped`; the next action is refused.
4. Lock the screen (Ctrl+Cmd+Q): within ~2 s the server stops offering the tool; unlock and the state returns.
5. Leave it idle 30 min at level 2: the switch is off on return.

### 680.5 Next

Phase 4: file, clipboard, command and open tools (each added to `tool_kind` with its kind and a grant list), canonicalised paths, undo for the writes, and then those kinds are really asked/remembered by the machinery above.
