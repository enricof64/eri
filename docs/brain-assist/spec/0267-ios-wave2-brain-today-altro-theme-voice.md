## 267. iOS ERI Brain wave 2: Today like Android, the Altro sections, theme, hold-the-orb to talk (2026-11-16, branch `feat/ios-wave2-brain-4`)

No server change. All in `:core:today` and `:core:brainshell` (iOS only; Android untouched).

- **Today**: the events chip counts every event of the day (\"N events today\", Android's rule; it was \"left\"), ended events are dimmed, not hidden. Extra cards in Android's order under the tasks: weather (+ chip), latest notifications, people, net worth with sparkline, health rings, latest journal page; each loads on its own and a failing one is left out (`TodayExtras`).
- **Altro**: Notifications, Health, Finance, Journal, Contacts, Wiki, Calls, Documents, System, Settings, in Android's order and icons (Task is ERI Task; News, Map, Graph, Spaces, Work are not ported). `brain://contacts|calls|notes` open their sections.
- **Theme** (system/light/dark) in Settings, kept in UserDefaults.
- **Voice**: long-press (450 ms) on the nav orb opens a full-screen voice conversation (`VoiceHost` + `VoiceOverlay` over the existing `VoiceChatSession`/`IosVoiceAudio`); the chat microphone button uses the same host. Mic permission is asked on first use. Not verified on a device: no real conversation was run (the simulator has no microphone).
- Dev launch tabs for every new section: `-eriDevTab agenda-week|agenda-month|health|finance|contacts|wiki|calls|files|system`.
