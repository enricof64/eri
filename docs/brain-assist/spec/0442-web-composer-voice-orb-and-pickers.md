## 442. Web composer: the idle orb starts a voice chat; one menu for model, reasoning and second opinion (2026-11-23, branch `feat/web-composer-orb`)

Feedback on a real screen: the small ERI orb at the bottom right of the empty composer did nothing when clicked, and the
reasoning selector (a native `<select>`) looked unlike the model selector and the «Second opinion» button.

### 442.1 Why the orb was dead

The idle orb is the composer's submit button (`.chat-send`, `type=submit`, Android parity: SPEC §ComposerVoice.primary).
The `submit` handler of `js/tabs/chat.js` returned at once for an empty field with no file, and nothing else was bound to the
button: the orb was drawn like a voice entry point but had no handler. The voice conversation itself already existed
(`js/voice-chat.js`, opened by the dock and by `data-action="voice-chat"`; microphone, VAD, STT, brain-assist, streaming TTS).

### 442.2 Behaviour

- A click on the idle orb (empty field, no attachment, conversation not read-only, no turn running) opens that voice overlay.
  Enter in an empty field does NOT: the handler checks `event.submitter` is the send button.
- Size: the button is a 44px target (was 38), the orb 34px (was 18). The orb is a live orb (`data-live`), so it follows
  ERI's mode (listening, thinking, speaking, error) while the overlay is open; the button gets a ring (`chat-send--voice`)
  from the window event `eri-voice-chat {open}` that `voice-chat.js` fires on open and close.
- `aria-label` and `title`: «Start a voice chat with ERI» (`tab.chat.voice.start`) while idle, «Send» once there is a draft;
  kept in step on every keystroke (`updateSendLook`).
- Microphone failures get a message per cause (`voice.err.denied|nomic|busy|insecure|generic`), translated, never the raw
  exception and never the word «Tailscale» (they say «VPN»). The overlay's own texts (title, close, status) are now translated too.

### 442.3 One selector component

The reasoning selector is the same listbox menu as the model picker (`js/chat/model-menu.js`, `attr: 'reason'`): same pill,
height, border, radius, font, caret and popup; «Second opinion» already used it. Every option stays (`off`, levels, `on`), the
cost hint stays as the title, the «on» look is the `btnClass` `chat-reason-pick--on`. The component gained: hover and open
states, a `:focus-visible` ring, a check mark on the selected entry, ArrowUp/Down/Home/End, focus on the current entry when
opened from the keyboard, Escape and a pick return the focus to the button. Colours are tokens, so light and dark follow the theme.
The ERI Code composer and the Code forms still use their native reasoning `<select>` (`js/chat/code-ui.js`): left as is.

### 442.4 Verification

`node --test mem0-dashboard/tests` (model-menu, voice-chat-entry, voice-chat). No browser was available in the build
environment (Playwright without Chromium), so the rendering in light/dark and at phone width is NOT screenshot-verified.
