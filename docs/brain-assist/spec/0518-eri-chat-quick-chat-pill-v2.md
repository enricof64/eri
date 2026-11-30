## 518. ERI Chat quick chat («pill») v2: stays open while in use, remembers its place, optional context (2026-11-25, branch `feat/desktop-pill-v2`)

Phase 1 of `design-desktop-computer-use-20261125` (decisions of the owner: first release without screen control; the pill only in ERI Chat, launch at login
optional; the interface stays the web page in a webview; remote pages still have NO IPC). `apps/eri-desktop` only: no server change, no `computer.*`
tool, nothing new for brain-assist. Everything about the OS (focus, Spaces, full screen, permissions) is **written but not run**: no Mac was available,
see the checklist at the end.

### 518.1 What changes

- **Hide on blur only when idle** (`pill.rs`, `lib.rs`). The quick window used to hide at every `Focused(false)`, so the microphone prompt or a file
  picker closed it mid-action. Now, after a blur, the app waits 250 ms (a system dialog takes focus and gives it back) and hides only if: the window is
  still unfocused, it has been on screen for at least 500 ms, the setting «keep it open» is off, and the page is not busy. «Busy» = a typed draft, a
  running answer (`.chat-stop`), the attach picker open, a microphone request or dictation active. **Esc** (when no dialog is open) and the shortcut
  always hide. With the pill open behind another app the shortcut brings it to the front, a second press hides it.
- **How the page says «busy» without IPC.** The app injects `PILL_SCRIPT` (an initialization script of this app, in the quick window only; the server
  page is unchanged). It sets `document.title` to `eri-pill:busy:1|0` or `eri-pill:hide` for 60 ms and restores it; the shell reads it through
  `on_document_title_changed` and `pill::parse_report` accepts only those three exact strings. A hostile page can at most keep the pill open or hide it;
  there is still no command it can call.
- **Remembers its place.** Position (physical pixels) is saved on hide to `config.json` (`pill_pos`) and restored only while the title-bar strip is still
  on a monitor (`pill::position_usable`); otherwise the pill opens centred horizontally on the monitor under the cursor, a third from the top.
  Setting «Reopen where I left it», on by default.
- **Every Space, next to full-screen apps (macOS).** `visible_on_all_workspaces(true)` plus `mac::float_over_fullscreen`: collection behaviour
  `CanJoinAllSpaces | FullScreenAuxiliary | IgnoresCycle`, window level 25 (status), `hidesOnDeactivate = false`, applied on every show. It is a normal
  `NSWindow`, NOT an `NSPanel` (swapping the class of a Tauri window is fragile). If a full-screen app still hides it, the setting **Menu bar only**
  (activation policy Accessory, no Dock icon, from the next start) is the known second lever. Windows and Linux: `always_on_top` as before.
- **Shortcut.** Still `CommandOrControl+Shift+Space`, editable in the setup page. A shortcut that does not parse, or that another app owns, is now
  **reported** in the setup page (`get_config.shortcut_error`, and as the error of Connect) instead of only going to stderr; the tray item remains the fallback.
- **Launch at login (off by default).** `tauri-plugin-autostart` (`=2.7.0`, LaunchAgent on macOS), a checkbox in the setup page, only in ERI Chat. Nothing
  enables it by itself. An app started that way gets `--autostart` and stays in the tray (the setup page still opens when no server is saved).
- **Context for the pill, consent first (off by default).** Setting «Offer the front app and the selected text». When on (macOS only) the shortcut handler
  reads, before the pill takes focus, the name of the front application (no permission) and the selected text of the focused element (Accessibility API,
  `mac::selected_text`; needs the app under System Settings > Privacy & Security > Accessibility). The page gets them as a `eri-desktop-context` event
  and `PILL_SCRIPT` draws two **chips** (`Front app: Safari`, `Selection (214 characters)`) with **Add** and **Remove**; nothing enters the message unless
  the person clicks Add, and then it is ordinary text in the composer that can be edited. Never read: this app itself, password managers and the
  keychain (`pill::app_denied`), secure text fields (`AXSecureTextField`). Selection capped at 4000 characters, never logged or stored. The setup page has
  a «Grant…» button (`request_accessibility`, the system dialog) and shows the state; the grant is given by the person in System Settings and the page must be
  reopened to see it. Not done here: the screenshot of the window, the clipboard, the Cmd+C fallback (phase 5 of the design).
- **Not done on purpose.** No frameless/transparent window (a frameless remote window cannot be dragged without IPC, which would defeat «remembers its
  place»; `macOSPrivateApi` also not needed), no fixed 640x120 size (the page does not size itself yet), no second default shortcut, no Windows/Linux
  context probe, no hold-to-talk.

### 518.2 Config (`config.json`, all optional, old files load)

`pill_keep_open` (false), `pill_remember_position` (true), `pill_pos` (null), `pill_context` (false), `menu_bar_only` (false). `save_config` takes the
extra optional arguments `keepOpen`, `rememberPosition`, `context`, `menuBarOnly`, `autostart`; a missing one keeps the stored value. New setup-only command
`request_accessibility` (capability `setup`; remote windows still have none).

### 518.3 Tests and what is verified

Verified (2026-11-25, Docker, Linux, Rust 1.100 `rust:1.100-bookworm` + webkit2gtk-4.1): `cargo check --locked`, `cargo test --locked` (blur policy, title
report parser, remembered position / monitors incl. negative coordinates and an unplugged monitor, placement, password-manager denylist, context JSON and
clipping, config defaults of an old file); `mac.rs` type-checked for `aarch64-apple-darwin` in a scratch crate with the same objc2 versions (the whole
crate cannot be cross-checked from Linux: `ring` needs the Apple SDK, so the macOS-only lines of `lib.rs` are not type-checked); `PILL_SCRIPT` run in jsdom
(busy 0/1 reports, file picker, Esc, chips, Add inserts a quoted selection into `textarea.chat-input`, title restored).

**Needs a real Mac, not verified:** everything below.

### 518.4 Manual checklist for the first Mac session (ERI Chat; `cargo run`/the .app from the release)

1. Shortcut `Cmd+Shift+Space` opens the pill from Finder, Safari and a full-screen app; second press hides it; with the pill open behind another app the
   shortcut focuses it. Type text, click another app: the pill stays. Empty it, click elsewhere: it hides after ~0.3 s.
2. Click the microphone (first time: the system prompt appears): the pill must not vanish. Same for Attach > file picker, and for dictation.
3. Esc hides the pill (also while a draft exists). With «keep it open» on, clicking elsewhere never hides it.
4. Over a full-screen app (Safari F11/green button) and on another Space: the pill appears there, not on the app's own Space. If not, turn on
   «Menu bar only», restart, retry, and note the result. Does the front app's menu bar flicker or the full-screen app leave full screen?
5. Move the pill, hide it, reopen with the shortcut: same place; disconnect/rearrange the display: it opens centred, on screen.
6. Setup page: a shortcut already used by another app (e.g. Spotlight `Cmd+Space`) shows the red/orange message and Connect reports it; a typo shows
   «not a valid shortcut».
7. Launch at login: turn on, log out and in: a LaunchAgent exists (`~/Library/LaunchAgents`), the app starts with only the tray icon, the shortcut works.
   Turn off: the file is gone. Default (never touched): no file.
8. Context: turn on, select text in Safari, press the shortcut: two chips; Add inserts `> text` in the composer; Remove drops the chip; nothing was sent.
   Without Accessibility only the front app chip appears. «Grant…» shows the system dialog; after granting in System Settings and reopening the setup
   page it reads «granted». Select text in 1Password / a password field: no chip at all. Turn the setting off: no chips and no permission asked.
9. After an app update (ad-hoc signature changes): the Accessibility grant is probably lost; note whether the pill degrades to «front app only» quietly.
10. Windows (if available): shortcut, blur policy, position, autostart (registry Run key); Linux X11: same; Wayland: shortcut will not register, the tray item must work and the message must say so.
