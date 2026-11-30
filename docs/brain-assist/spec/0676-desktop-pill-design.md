## 676. Desktop pill design (2026-11-27, branch `feat/desktop-pill-design`)

Follow-up of 560. The owner: the pill on the Mac was «really basics», he wanted it prettier and more scenic. This is a look-only change: the shortcut, sending, the answer, the hints to the shell and the window code are untouched (no Rust change at all). The bar page is `mem0-dashboard`, so the work is in `css/chat-quick.css`, `js/chat-quick.js` and `js/chat-quick-model.js`; the shell keeps drawing the system blur (Popover vibrancy, radius 18).

### 676.1 What changes

- **Glass.** A faint sheen from the top, a 1px light along the inside top edge, a hairline outline, the same radius as the system blur layer behind it (18, pinned by a test against `pill.rs` `BAR_RADIUS`). Light and dark follow the page theme.
- **A living orb with four states.** The orb already existed; the page now drives all of them: idle, listening (microphone on), thinking (the three dots), **speaking** (text is streaming in) and **error** (the last thing in the log is an error card). `data-quick-mode` on `<html>` carries the state; it tints a soft glow behind the orb (amber, aqua, lilac, rose, with the page's own tokens) and, while thinking, a light travels along the edge of the bar (a conic gradient ring, `@property --quick-a`).
- **Entrance.** A short fade/rise/scale (260 ms) every time the window is shown again: on `visibilitychange`, or on coming back to the window after 3 s of blur (a webview may not report a hidden window). The answer area eases in when the first message arrives; the field row has a soft focus colour and a hairline between field and answer.
- **Buttons.** No outlines until pointed at, a round highlight, a visible keyboard focus ring in the state colour; the microphone shows its «on» state in aqua.
- **Accessibility.** The state is also said in words in a visually hidden live region (`quick_state_listening`, `quick_state_thinking`, `quick_state_error`, English and Italian); idle and speaking say nothing (the answer log is already `aria-live`). Placeholder contrast raised. `prefers-reduced-motion`: no entrance, no ring, no rise (colours still change). `prefers-contrast: more`: opaque background, firm edge, no glow.
- **CPU at rest.** The only endless CSS animation is the thinking ring (a test pins that), and only while an answer runs; nothing animates when the bar is idle or hidden. The orb's own canvas loop is unchanged (it already stops redrawing under reduced motion, and a hidden webview does not run animation frames).

### 676.2 Not done on purpose

- No animation on the chat messages or on the send/stop buttons: the chat re-renders the log and the composer as a whole, so a CSS animation on them would replay on every streamed delta.
- The window itself is not animated (the shell resizes it in one step; animating it would mean Rust). The entrance animates the page inside the window.
- No Rust, no new crate, no new permission, no change to `BAR_RADIUS` or the vibrancy material (Popover).
- No sound, no new orb art: `js/orb.js` is the vendored brand component, untouched.

### 676.3 Tests and what is verified

Verified (2026-11-27): `node --test mem0-dashboard/tests/*.test.mjs` (1307 pass; `chat-quick.test.mjs` extended: the new orb modes, the state texts, every rule still scoped to the bar including at-rules, the endless-animation rule, reduced-motion and contrast blocks, the radius equal to the shell's, both languages); `node scripts/i18n-check.mjs` / `i18n-lint.mjs` / `i18n-import.mjs`; `cargo test --locked` in `eri-tauri-ci` (46 pass, nothing in Rust changed). The page rendered with the real CSS and `js/chat-quick.js` on a fixture with the chat's own markup: in headless Chromium (all states, light, dark, reduced motion) and in **the system WebKit on the Mac M3** (an off-screen `WKWebView` snapshot, so `color-mix`, `@property`, masks and conic gradients are confirmed in the engine the app uses; dark and light, seven states). The Mac build of the app (`cargo build --locked`, own copy and own identity under `~/eri-dev/pd`) compiles.

**Not verified:**

1. The pill in a real window on the Mac: the Mac's screen was locked during this work, so the shortcut, the system blur behind the glass, the system shadow and the corner halo were not seen. The screenshots show the page over a colourful backdrop, not the real vibrancy.
2. The orb itself and the thinking ring are missing from the WebKit snapshots (an off-screen web view pauses animation frames and animations; the snapshots were taken with animations off). The orb and ring are visible in the Chromium shots.
3. That `visibilitychange` fires when the shell hides and shows the window in WKWebView (the focus fallback covers the other case, untested); the entrance animation as it plays; the feel of the 260 ms timing.
4. VoiceOver reading the live region; the real «Reduce motion» and «Increase contrast» system toggles (simulated with the media queries only in Chromium).
