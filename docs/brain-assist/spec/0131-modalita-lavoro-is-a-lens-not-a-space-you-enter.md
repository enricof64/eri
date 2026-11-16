## 131. «Modalità Lavoro» is a lens, not a space you enter (2026-10-29, branch `feat/spaces-lens`)

**Why.** The dashboard and ERI Brain still kept a remembered «active space» (dashboard `localStorage
sb-space`, Android `SpaceStore`), set by a switcher, sent as `X-Brain-Space` with requests, and deciding
which shell was shown. With the space now a property of the project (ADR 0008, §128) that state only
made requests act in the wrong place. Owner-approved removals, exactly: the ERI Brain global space
switcher (`SecondBrainSpaceSwitcher`) and its remembered active space; the dashboard's remembered active
space (`sb-space`) and the «Tutte le sezioni» shell entry. Nothing else is removed.

**The lens.** «Modalità Lavoro» is a per-device toggle (web `localStorage sb-work-mode`; Android
SharedPreferences per profile, `WorkLensStore`), shown only to a person with a work space. A device with
no choice yet starts from the person's `work_mode` (chat prefs, default `false`, set on the web in
Impostazioni → Chat «Modalità Lavoro all'avvio»). On: the work navigation first (Oggi lavoro, Ticket,
Progetti, CI), aggregated over all the person's work spaces (with one work space, exactly that space);
off: the personal shell. The personal sections stay reachable with the lens on (web: after the work
groups; Android: Altro → «Sezioni personali»). A deep link to a work project or ticket opens it in its
space and turns the lens on for that visit; nothing is persisted.

**Where a request acts.** No client sends a space from a remembered choice:

- web `api()` adds `X-Brain-Space` only for a work archive the request names (its `user_id` or an
  explicit `archive:` is a work space's scope: Cerca, Memorie, Documenti, Diario, Sessioni, with a chip
  to choose the work archive); `assist()` only for an explicit `spaceId`; the chat WebSocket sends the
  open view's space in `hello.space_id`;
- one project's / ticket's / conversation's calls carry their own space (ERI Work calls already did) or
  rely on the server's derivation (§128);
- the views that show «what the person is looking at» (chat, dock, voice, ⌘K palette) use the open
  project's or conversation's space, else with the lens on the first work space, else personal;
- Android: the HTTP client no longer injects a header; the five per-space ERI Brain paths
  (`SpaceRules.secondBrainSendsHeader`) get it only from a view that names its space (the Work shell's
  new Memorie / Diario cards); with 2+ work spaces a chip picker chooses (§95.10).

ERI Chat (Android) already took the space from the open chat (§78) and is unchanged; its in-memory space
is no longer persisted by `SpaceStore` (an older build's saved choice is dropped). The ERI Work launcher
icon turns the lens on; the ERI Brain icon keeps the device's lens.

Code: web `mem0-dashboard/js/space-state.js`, `js/spaces.js`, `js/api.js`, `js/chat/client.js`,
`js/shell-model.js`, `js/app.js` and the tabs that read the active space; Android
`androidApp/.../ui/work/WorkLens.kt`, `ui/HomeScreen.kt`, `ui/work/WorkShell.kt` (`WorkMerge`), `MainActivity.kt`,
`core/network/.../spaces/SpaceStore.kt`, `net/SectionsApi.kt`; server `assist/chat_prefs.py` (`work_mode`).
Tests: `mem0-dashboard/tests/spaces.test.mjs`, `shell.test.mjs`, `work.test.mjs`, `chat-prefs-model.test.mjs`;
Android `WorkShellTest`, `SecondBrainSpacesTest`, `SpacesTest`, `SectionsApiTest`; brain-assist
`tests/test_chat_prefs.py`.

