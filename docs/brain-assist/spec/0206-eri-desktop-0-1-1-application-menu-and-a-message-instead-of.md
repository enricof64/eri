## 206. ERI Desktop 0.1.1: application menu and a message instead of a blank window (2026-11-15, branch `feat/desktop-menu`)

- A first test typed the API host (`assist…`) as the server: `/chat.html` there is a 404 and the window stayed blank, with no way back (the shell had only a tray
  icon, which can be hidden in a crowded menu bar). Now the shell has a native menu bar: ERI ▸ «Server and shortcut…» (⌘,), About, Hide, Quit (⌘Q); Edit (undo, redo, cut,
  copy, paste, select all — without it ⌘C/⌘V do not work in the webviews); Go (Chat ⌘1, Dashboard ⌘2, Quick chat ⌘3); Window. The tray and the menu share one handler.
- A script injected in the server windows replaces a short «404 / not found» page or an empty one with a message («use the dashboard address, not the API address… ⌘,»).
  Remote pages still have no IPC; the way back is the menu.
- 0.1.2: the message script first ran on every page, including the identity provider's login page, which draws itself after the load, and showed the
  message over a working login. It now runs only on the server's own origin, waits 3 s after the load for an empty page, and a click dismisses it.
- 0.1.3: macOS Dock click. Closing a window hides it (the app stays in the tray); the Dock icon then did nothing until the app was quit. The shell now handles
  the macOS `Reopen` event and shows the chat when no window is visible.
- Way out without the update: delete `~/Library/Application Support/io.github.enricof64.eri.desktop/config.json` and relaunch.
- Checked on a Mac: `cargo check --locked` and the 4 Rust tests. Not checked: the menu, the message and the Dock click in a running app.

