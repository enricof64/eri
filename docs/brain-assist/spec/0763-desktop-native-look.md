## 763. Desktop apps: a more native look (2026-11-29, branch `feat/desktop-native-look`)

The shell stays a web view; what the operating system draws around it becomes native.

- **Title bar (macOS)**: `TitleBarStyle::Transparent` + hidden title text + the system's `HeaderView` material (`Effect::HeaderView`, follows the window's active state), on the
  chat and dashboard windows; the traffic lights stay where they are and the page starts below the bar, so no page change is needed. `"native_look": false` in `config.json` gives
  the plain title bar back. The quick chat keeps its own look (§560/§676).
- **Menu bar** (all systems that show one): App (About, Server…, Services, Hide, Hide Others, Show All, Quit), Edit, **View** (Reload ⌘R, Zoom In ⌘=, Zoom Out ⌘-, Actual Size ⌘0, Full Screen),
  Go, Account (Sign in ⌘L, Sign out), Window (Minimize, Zoom, Close; the system adds its window list), **Help** (the project page and «Report an Issue…» in the browser; the system adds its
  search field). Zoom applies to the chat and dashboard windows and is remembered (`"zoom"`, clamped 0.5..3.0). `nativemenu::the_menu_accelerators_parse` guards the accelerator strings: one
  the menu library cannot read makes the whole menu fail to build.
- **Files dropped on the window**: the chat page already takes HTML5 drops on the conversation (`js/chat/page/events.js`: `dragenter`/`drop` → `addFiles`). Tauri's own drop handler swallows
  those events, so server windows are built with `disable_drag_drop_handler()` and the page receives them. The quick chat is unchanged.
- **Position and size**: `tauri-plugin-window-state` for the chat and dashboard windows (size, position, maximized, full screen; not visibility); the quick chat, setup, approval and
  indicator windows are on its deny-list (they place themselves).

### 763.1 Tests and what is verified

Verified 2026-11-29 on the Mac M3: `cargo test` 95 tests green (zoom steps/clamp/no drift, stored-zoom sanity, accelerators parse, help links), the macOS-only lines compile. **Not verified** (no GUI
session): how the transparent title bar and the header material look with the chat page (light and dark), that the traffic lights do not collide with the page's own top-left, a real file
drop into the composer, window state restoring after a quit (the app hides on close and only saves at exit: a crash loses the last move), zoom persistence, Windows and Linux builds.
If the title bar looks wrong, `"native_look": false` is the escape hatch.
