## 560. ERI Chat desktop: the quick chat becomes a single bar (2026-11-26, branch `feat/desktop-pill-bar`)

Follow-up of 518. The pill was the whole chat in a 440x640 window with a title bar: too intrusive for «ask one thing». Decision of the owner («option A»): a launcher-style bar, in the spirit of Claude desktop's quick entry and Perplexity. The old look stays, behind a setting. Remote pages still have NO IPC: every signal goes through the document title, as in 518. Everything about the window system (transparency, blur, focus, drag, Spaces) is **written but not run**: no Mac here, see the checklist.

### 560.1 What the person sees

- One rounded bar, 640 px wide, no title bar, no traffic lights, no menu, history, model pickers or big orb. Only: the small ERI orb (28 px, left; it thinks while an answer runs and listens while the microphone is on), the text field, attach, microphone, send (when there is text) and «open in the big chat» (right).
- It opens centred horizontally with its top at 20% of the height of the monitor under the cursor. It grows downward while ERI answers, up to 480 px; a longer answer scrolls inside. It starts empty (the page does not reopen the last chat in this mode).
- Esc, the shortcut or a click elsewhere hide it, with the 518 rules unchanged («in use» = draft, running answer, picker, microphone keeps it open; the setting «keep it open» still applies).
- It remembers its place **only if the person moved it** (pressing on the bar's own surface, not on the field or buttons, drags the window). A place that was never chosen is never saved; a saved one that is off every monitor is ignored. The 518 setting «Reopen where I left it» still switches the memory off.
- «Open in the big chat»: hides the bar, shows the chat window and, when the page knows the conversation, opens that conversation there.

### 560.2 How

- **Shell** (`apps/eri-desktop`): the quick window loads `/chat.html?quick=bar` and is built `decorations(false)`, `transparent(true)`, not resizable, with the system shadow; on macOS a `Popover` vibrancy layer with the same corner radius (tauri's own `WindowEffectsConfig`, so **no new crate**; it needs the `macos-private-api` Cargo feature and `app.macOSPrivateApi` in `tauri.conf.json`). Windows and Linux: no effect layer, the page paints a nearly opaque background (same code path, nothing to fail).
- **Hints from the page** (`pill.rs`, `PILL_SCRIPT`, still an initialization script of this app): `eri-pill:h:<px>` (height, clamped to 60..480), `eri-pill:drag`, `eri-pill:open[:<id>]`, `eri-pill:legacy`, next to 518's `busy` and `hide`. `parse_report` accepts only those exact shapes (digits only, ids `[A-Za-z0-9_-]{1,64}`); a hostile page can resize its own window within the range, start dragging it, or open the chat window, nothing else. Reports leave one at a time (25 ms gap) because two title changes inside 60 ms would swallow one.
- **Page** (`mem0-dashboard`): `js/quick-boot.js` (classic script, CSP forbids inline) marks `<html data-quick="bar">` before the first paint; `css/chat-quick.css` (every rule scoped to that attribute: the normal chat page is untouched) hides the furniture and lays the composer on top and the answer below; `js/chat-quick.js` (lazy import) adds the orb (`<eri-orb>` of `js/orb.js`, the same component as everywhere), the open button, and publishes the wanted height as `data-quick-h` and the conversation as `data-quick-conv`. Pure parts in `js/chat-quick-model.js`.
- **Old server page**: if the page does not set the attribute within 8 s (a server older than this change), the shell gives the window its frame and 440x640 size back (`legacy`). Deploy the server first anyway.
- **Setting** `pill_style` in `config.json` (`"bar"` default, `"classic"` = the 518 window, any other value = `bar`), a checkbox «Old look» in the setup page (English + Italian). The remembered places are separate: `pill_pos` (classic, 518) and `pill_bar_pos` (bar). `save_config` takes the extra optional `pillStyle`. The reload after sign-in (`auth::page_for`) follows the style.

### 560.3 Not done on purpose

- No new dependency (`window-vibrancy` is already inside tauri). No Mica/Acrylic on Windows (drag performance, Windows 10 differences): CSS fallback only.
- No «reset position» control: dragging it again is the way; deleting `pill_bar_pos` from `config.json` also works.
- The 518 context chips (front app, selection) sit at the bottom edge of the bar when that setting is on; not restyled.

### 560.4 Tests and what is verified

Verified (2026-11-26, Docker `eri-tauri-ci`, Linux, tauri 2.12.5): `cargo check --locked`, `cargo test --locked` (46 tests: the new report parser incl. rejected shapes, bar placement, config defaults and the `classic` switch, script guards); `node --test mem0-dashboard/tests/` (1287, with `chat-quick.test.mjs`: model, scoping of the CSS, lazy import, boot script before the first paint, both languages); the page rendered in headless Chromium on a fixture with the chat's real composer markup and real CSS: empty bar, bar with text, 480 px with a long answer, and the normal page unchanged.

**Needs a real Mac (M3), not verified:**

1. The window is really see-through with rounded corners, blurred behind (Popover layer, radius 18), light and dark, with a soft shadow and no square halo at the corners.
2. Shortcut opens it at the top centre; typing and Enter answer; the window grows downward without jumping, stops at 480, long text scrolls.
3. Pressing on the bar's empty surface (around the orb, the edges) drags the window; `start_dragging` is called from a title-change callback, if the OS refuses it a different mechanism is needed. After a drag + hide + reopen: same place; without a drag: always top centre.
4. Esc, click elsewhere, microphone prompt, file picker: same behaviour as 518 (§518.4 items 1-3) with the bar. Over a full-screen app and on another Space (518.4 item 4).
5. «Open in the big chat»: opens the conversation in the chat window. The orb animates while ERI answers.
6. Setting «Old look»: the 518 window comes back, with its own remembered place. Windows and Linux: transparent corners and the nearly opaque background, no errors.
