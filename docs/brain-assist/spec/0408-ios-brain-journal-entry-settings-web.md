## 408. ERI Brain iOS: write a Diario entry, and «More settings on the web» (2026-11-18, branch `feat/ios-brain-journal-web`)

Rows 3 and 4 of the gap table «Update 2026-11-18» in `docs/design/2026-11-16-ios-parity-brain.md`. Diario on iOS only listed entries; the daily habit of «a few lines about
today» was Android-only. And Android's Settings has cards (notification channels, proactive ERI, memory access, linked apps) that iOS had none of: the owner's rule is **settings are
edited on the web** (memory 2026-10-27), so iOS links to the web page instead of rebuilding them. **No server change**: `POST /v1/app/journal` (`SectionsApi.addJournal`) and
`/v1/integrations` (`web_base`) exist.

### 408.1 Contract

- **Diario, write an entry.** Common Compose in `:core:brainshell` (`JournalWriter.kt`, `JournalComposer.kt`). A card at the top of the list with a field («How was your day?») and Save; the entry goes
  to `POST /v1/app/journal` with `source_ui = "brain-ios"`, the list reloads, a toast says «Entry saved». The field is cleared only when the server has the entry; a failure keeps the text and says
  why in the one short localised sentence of every screen (offline, timeout, not authorised, server, other). Blank text is never sent. **Not done:** the voice entry (`addJournalAudio`): it needs a
  file recorder (the live-voice kit streams, it does not record a file); it is the next step, P2.
- **«More settings on the web».** One card in Settings under the theme card: a title, one sentence, and four rows that open the web settings in the browser: Notifications and proactive ERI
  (`/?settings=proattivo`), Memory access (`memaccess`), Linked apps and accounts (`collegamenti`), Chat and models (`chat`). The ids are the legacy ones the web keeps for ever
  (`mem0-dashboard/js/settings-routes.js`). The base is `web_base` of `/v1/integrations`, https only; when it is not known the card says what is wrong and what to do (open the server in a browser, on the
  VPN if it is private) instead of showing dead rows. No new settings screens, no model access or spending controls (admin-only on the web).
- **Not done on purpose:** the Android-only cards (phone tools, screen privacy, offline voice and local model, call screening, places, earcons, routing help, location sharing): they depend on Android
  services that do not exist on iOS.

### 408.2 Tests and what is verified

JVM `JournalWriterTest` (saving trims and reloads, blank is not sent, failure kind, the web links and the https rule). `compileKotlinIosSimulatorArm64` of `:core:brainshell` and `:app-ios-brain`.

### 408.3 Mac checklist (not done by the author)

(1) Altro, Diario: the card is first, type with the keyboard up, Save: the entry appears at the top and the field empties; (2) airplane mode, Save: one short sentence, the text stays; (3) Settings: the card opens each web page in Safari
(sign in there if asked); (4) with a server that has no `web_base` the card shows the explanation; (5) Italian and dark theme.
