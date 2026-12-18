# Testing status: compiles, tested, run

Back to the [README](../README.md).

## Actual status: read this before the rest

Three words, three different things: **compiles** (CI green), **tested** (automated
tests green), **run** (actually run, with evidence).

| Part | Compiles | Tested | Run |
|---|---|---|---|
| `core:model`: REST (§1.2) and WS (§1.3) models | ✅ | ✅ 57 unit tests | — |
| `core:network`: `BrainApi` (Ktor/OkHttp) | ✅ | ✅ with `MockEngine` | ✅ emulator → fake server |
| `core:network`: profiles + token in `SecretStorage` | ✅ | ✅ | ✅ emulator |
| `core:assist`: `AssistTextSession` (device_action loop) | ✅ | ✅ | ✅ emulator: `set_timer` → `action_result` → reply |
| `core:network`: `AssistSocket` (WebSocket, P1) | ✅ | ✅ encoding + `AssistVoiceSession` with fake transport | ✅ emulator → development `brain-assist` |
| Onboarding / token login | ✅ | — | ✅ emulator |
| Profile switch (sheet) | ✅ | — | ⚠️ not tried by hand |
| **Today** screen (`/v1/app/today`) | ✅ | parser ✅ | ✅ emulator, phone and 2448×1848 |
| **ERI** chat (`/v1/assist`, with timings) | ✅ | — | ✅ emulator |
| Encrypted tokens (AES-GCM, Android Keystore) | ✅ | — | ✅ emulator (saves and reads back) |
| `set_timer` / `set_alarm` / `open_app` | ✅ | common logic ✅ | `set_timer` ✅ (real timer in the Clock); the other two no |
| **Digital assistant** role + overlay panel | ✅ | — | ✅ emulator: role accepted, panel opened with the ASSIST key, text turn succeeded |
| Token QR scan (ZXing) + `brain://add-profile` deep link | ✅ | parser ✅ (11 tests) | ✅ emulator: deep link → verified profile; scanner opened with the CAMERA permission asked on tap. Reading a real QR: only on the phone |
| UnifiedPush notifications (ntfy distributor) | ✅ | payload/channels/API ✅ (4 tests) | ✅ emulator + ntfy 1.25.2: endpoint registered, encrypted notification received and decrypted, tap → ERI, profile removal → DELETE on the server |
| `brain://` deep link (Today, ERI, profiles; the rest → Today) | ✅ | ✅ | ✅ emulator |
| Profiles: rename, removal that turns notifications off | ✅ | — | removal ✅ emulator; rename not tried by hand |
| ERI Chat + ERI Note: "Account / Profile" (name, server, token prefix, status), "Change token" (paste/QR/ERI Brain, verified with `/v1/me`, the old one stays if it fails or belongs to another user), "Sign out" (token deleted from the Keystore; Note: unsynced changes → sync first / keep them on the phone / delete them explicitly; Chat: offline queue shown before clearing the cache), "Invalid or revoked token" banner on any 401 (`SessionWatch` in the HTTP client) | ✅ | ✅ `AccountTest` (20), `KeptNotesTest` | ✅ emulator with fake server: revocation → banner → token change; Note logout with an unsynced note kept and re-adopted; Chat logout |
| Real-time voice (WS, Silero VAD, AudioTrack, barge-in) | ✅ | ✅ 11 tests | ✅ emulator with a WAV in place of the microphone |
| Pill-shaped Assist, glass, edge glow | ✅ | — | ✅ emulator; test phone ❌ |
| P2 "Hands": `contacts_search`, `send_sms`, `call`, `calendar_events`, `calendar_create`, `navigate`, `media_control`, `set_volume`, `dnd`, `flashlight`, `read_notifications` (SPEC §1.6.1) | ✅ | common logic ✅ (`PhoneToolsTest` + 2 in `VoiceSessionTest`) | ❌ never run |
| P2: permissions at first use ("Allow" chip → `DevicePermissionActivity`), editable SMS text, "home"/"work" places | ✅ | — | ❌ |
| P3 "Eyes": screen text in the `context`, screenshot only with "Look" or a phrase ("what do you see here?", it/fr/en) | ✅ | ✅ `LookIntent`, `VisionPolicy`, voice session (turn redone) | ❌ |
| P3: excluded apps (banks, password managers, FLAG_SECURE), Profiles → Screen privacy | ✅ | ✅ filter and store | ❌ |
| P3: photos from the gallery (Photo Picker) and shooting, in the pill and in the chat, with thumbnails | ✅ | ✅ multipart REST, JPEG sizes | ❌ |
| P3: turn-based video call (CameraX, frame at end of speech) | ✅ | ✅ `screenshot` → `audio_end` order | ❌ |
| P4 "Local": level-0 rules (timer, alarm, torch, volume, music, apps, home/work, DND; it/fr/en) | ✅ | ✅ `LocalRulesTest` (100+ phrases, negatives included) | emulator via `LocalTestReceiver` |
| P4: `TierRouter` 0-3, offline queue, hooks in voice/chat, `timings.tier` + L0-L3 pill | ✅ | ✅ `TierRouterTest`, `LocalVoiceSessionTest` | ❌ UI not tried by hand |
| P4: LiteRT-LM local model (Gemma 4 E2B/E4B), "Model on the phone" card, download with resume + SHA-256 | ✅ | ✅ `ModelFilesTest` (fakes) | partial: LiteRT-LM on emulator with a small test model; Gemma 4 never run |
| P4b offline voice: Parakeet STT, Piper TTS it/fr/en + system, automatic/private mode, mid-turn server fallback | ✅ | ✅ 3 test files (phrases, language, rule, unloading, local transport) | ✅ emulator with WAV; test phone ❌ |
| P4b wake word ("Hey ERI" or "Ehi ERI", KWS, `microphone` service, off by default) | ✅ | — | ✅ emulator with WAV; real microphone and battery ❌ |
| P4b model downloads (Profiles → Offline voice) | ✅ | ✅ resume/SHA/space/Wi-Fi with fakes | ✅ emulator: 2 packages from GitHub |
| ERI Chat: panel (categories, projects, pinned, search, archive, mine/shared), WS streaming with `client: "chat"`, Markdown (code/tables/links), branches ‹ 2/3 ›, edit, regenerate, "Reason", attachments, voice, read-only offline, `brain://chat/<id>` | ✅ | ✅ 29 tests (view model, reducer, paging) + `HistoryApiTest`, `HistoryModelsTest` | ✅ emulator, phone and 2176×1812, against the development `brain-assist` (main + `model` on the WS) with fake data |
| "Continue in ERI Chat" from the pill (and action on reply notifications): Assist turns promoted into a real chat, validated `brain://chat/<id>` link, unlock if locked, download page from the server if ERI Chat is missing | ✅ | ✅ `ChatLinkTest`, `ChatContinuationTest`, `VoiceSessionTest`, `ConversationViewModelTest` | ✅ emulator against development `brain-assist`: warm and cold start, phone locked with PIN, missing app; notification action not tried |
| ERI Chat **Deep Search** (SPEC §29.1): on/off chip in the composer, applies to the next message (`mode: "deep_research"` on the WS), turns off after sending; message marked "Deep Search" | ✅ | ✅ `ConversationViewModelTest`, `ConversationReducerTest`, server `test_deep_research.py` | ❌ not tried by hand |
| ERI Chat **live** (SPEC §153): results of background jobs and the continuation turn shown in the open chat (`conversation_updated` + check of `…/turn` while `bg_pending > 0`), "Background work finished" as a chip, "what ERI is doing" row with a running timer, collapsed steps "N steps · 2m 10s", Brain source opened from the step/citation | ✅ | ✅ `ChatLiveTest`, server `test_chat_live.py` | ❌ not tried by hand |
| ERI Chat "Code": new Claude Code-style session (SPEC §28.5): project from the catalogue (GitHub/Forgejo/graph badge) → source (local, updated from the forge, clone, new) → empty session with "Environment ready", first message written inside; collapsed settings | ✅ | ✅ `CodeViewModelTest`, server `test_code.py`, runner `test_sessions.py` | ❌ not tried by hand |
| ERI Chat **offline** (SPEC §16.9): local model and brain cache lent by ERI Brain (`LocalBrainService`, `signature` permission), offline turn queue synced on return online (`POST …/offline-turns`) | ✅ | ✅ `OfflineChatTest`, `LocalBrainTest`, `ServerReachabilityTest`, `LocalBrainManifestTest`, server `test_history_offline.py` | ✅ emulator with a small test model (Qwen3 0.6B `.litertlm`) and a fake cache; Gemma 4 E2B never run |
| P6 "ERI in the car" in ERI Brain: **removed on 2026-11-08** (SPEC §179), Android Auto only in ERI Chat; the common pieces stay in `core:assist` (car microphone, voice confirmation, navigation on the car) | — | ✅ pure parts (`CarModeTest`) | — |
| §170 ERI Chat in the car: voice call with orb v2 (PaneTemplate, car microphone and speakers, turn-based, "stop" closes, voice approvals) | ✅ | ✅ pure parts (`CarCallTest`: orb states, turns, greeting, fake microphone) | ❌ no DHU here; to be tried in the car |
| §183 ERI Chat in the car: secondary shortcuts "Take me home"/"Music"/"Read my messages", installation origin check | ✅ | ✅ `CarExtrasTest` | ❌ to be tried in the car |
| §172 ERI Chat in the car does things on the phone: hands-free calls (ERI paused during the call), SMS, "read me my messages", navigation on the car screen, music, volume, timer, contacts, calendar; voice confirmation; "ERI in the car" page for permissions | ✅ | ✅ `CarPhoneToolsTest` (order, confirmations, permissions, pause during call) + 3 in `VoiceSessionTest` | ❌ no DHU here; to be tried in the car (steps below) |

**"Run" in the table means Android 35 emulator + fake server** (fixed replies,
same shape as the real server read from its code), from 2026-10-06 on; a ❌ in the
"Run" column means no recorded run of that part, not that it fails.

**Real phone.** ERI Chat and ERI Brain (pairing, Today, chat, the Assist, voice) are
used every day on a real Android phone against a real server, so those paths have had
far more use than this table records. The satellite apps (ERI Note, ERI Task, ERI Message,
ERI Telefono) and other hardware are less proven, and the ❌ rows (P2 "Hands" tools, P3 "Eyes",
Deep Search, the live chat view, ERI Code sessions in the app, Android Auto in a real car,
Gemma 4 on the phone) have no recorded run.

### What running found, that compiling did not see

1. **Lint**: `queryIntentActivities(…, ResolveInfoFlags)` exists only from API 33,
   minSdk is 31 → crash on Android 12. Lint now runs in CI and blocks.
2. **Cleartext http blocked**: with targetSdk ≥ 28 Android refuses `http://`;
   the development server on the LAN (`http://192.0.2.10:8790`) would never have
   answered. Allowed **only in the debug build** (`src/debug/AndroidManifest.xml`).
3. **Debug signature different at every build**: each container/runner generated
   its own key → `INSTALL_FAILED_UPDATE_INCOMPATIBLE` on update (Obtainium
   could not have updated). Now the key is fixed: it lives in the CI secret `BRAIN_DEBUG_KEYSTORE_B64` (see "Signing"), no longer in the repo.
4. Send from a physical keyboard that inserted a newline instead of sending; "events
   today" count that included tomorrow's whole day; status-bar icons
   invisible on a phone with a light theme; Assist panel doubled
   by the keyboard (`imePadding` counted twice).
