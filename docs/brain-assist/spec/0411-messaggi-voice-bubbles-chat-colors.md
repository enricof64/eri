## 411. ERI Messaggi: compact voice bubbles, «Riassumi» rule, chat colours (2026-11-18, branch `feat/messaggi-bubbles-colors`)

Android app `app-messaggi` only. No server or wire change; the colour choice is a local preference.

### 411.1 Voice bubble

- The bubble is one compact row: play button (40 dp), waveform, time, and the speed chip on the loaded note. The transcript and summary
  text stay under the controls inside the bubble, as before.
- «Trascrivi» and «Riassumi» are two round icon-only buttons (40 dp) stacked beside the bubble, to its **right**, centred vertically, for
  incoming and outgoing voice messages alike. Each has a spoken label (contentDescription) and a long-press tooltip with the same words.
  The bubble shrinks (the waveform has the weight) to leave room for them, so narrow widths and large fonts do not overflow.

### 411.2 «Riassumi» is never hidden

Found before: «Riassumi» had no button unless the note had `info.duration` of 30 s or more (bridged notes often carry none) or a
transcript existed; then it needed 60+ characters of transcript. It applied to voice messages of every chat and direction, but it
disappeared on short or duration-less notes. The text-message chip is separate (`m.text`, not from the phone, 280+ characters) and unchanged.

Now, on every voice message: no transcript yet, enabled (the tap transcribes first, one step); transcript of at least
`MIN_SUMMARY_TRANSCRIPT_WORDS` = **15 words**, enabled; fewer words, dimmed and inert, with the reason in its label and tooltip
(«Troppo breve per riassumere»); an existing summary keeps it enabled. The duration threshold is gone.

### 411.3 Chat colours

- Outgoing bubbles take a tone from the preset in force; incoming bubbles stay the theme's neutral surface. Presets are plain data in
  `ChatColorPresets.all` (one entry to add one). Stored locally in `SharedPreferences` `messaggi_appearance` (`chat_color_preset`).
  Settings has a «Colori delle chat» card with the presets and a live preview.
- Presets: **Pastello ERI (per chat)**, the default; **WhatsApp**; **iMessage**; **Minimal** (the former `t1` near-black bubble);
  **Salvia**. Per-chat override: not done.
- The tone of a chat is `tones[floorMod(roomId.hashCode(), tones.size)]`: the same room id always gets the same tone.
- Pastello ERI is cool and earthy only (no pinks, peaches or candy tones). Light bg / dark bg, text `#1B1C20` on light, `#EEEEF0` on dark:
  teal `#CDE6E2`/`#1E4A44`, dusty blue `#CFE0EE`/`#28425C`, slate blue `#D2D9E8`/`#33405E`, sage `#D6E4D4`/`#2F4A33`,
  steel `#DDE3E8`/`#36424C`, sand `#E8E0CE`/`#4D4430`, muted indigo `#D9DCEF`/`#363A66`.
  Others: WhatsApp `#DCF8C6`/`#005C4B`; iMessage `#0A66C2` with white (the classic `#0B84FE` is 3.9:1, below AA); Salvia `#DCE8D8`/`#2F4A33`.

### 411.4 Tests and what is verified

`ChatColorsTest` (stable tone, spread, unique ids, WCAG AA 4.5:1 for every tone in both themes), `MessageAiTest` (the «Riassumi» rule).
Compose previews for the settings card in light and dark. Not verified: running on a device, the look of the buttons and tooltip.
