## 404. ERI Chat iOS: work spaces and focus mode (2026-11-19, branch `feat/ios-chat-spaces`)

Rows 21 (work spaces) and 19 (focus mode) of the iOS parity gap table (`docs/design/2026-11-16-ios-parity-chat.md`). No server change: it
follows SPEC §78 (ERI Chat has no switcher: every space in one list, the space of a request is the open chat's), §53.1 (`hello.space_id`),
§54.2 (visibility `project` | `private`) and §56 (`X-Brain-Space`). The floating mini-chat popup of row 19 is an Android window feature and is
not ported.

### 404.1 What was missing

iOS built `BrainRepository` without a space store and without the space header, so `refreshSpaces()` returned nothing, the project list never took
the «every space» branch, and the Work marker could only appear in the fixture. Work chats would have run as personal. The plumbing comes first:
`MainViewController` now builds a `SpaceStore` (UserDefaults), passes `spaces::headerFor` to the HTTP client and the store to the repository,
exactly as `ChatApplication` does on Android. The space is in memory only; every run starts personal.

### 404.2 Contract (no visible switcher)

- **One list.** With a work space and a plain list (no search, no narrowed view) the list is `GET /v1/history/spaces/conversations` (no header).
  A work row shows a quiet «Work · Acme» marker (and the lock «Private» for a private chat); chips «All spaces · Personal · Acme» narrow the list
  on the device. A search, the scope and the category filters stay in the person's own space (Android's rule). A work space's ERI Code session is
  left out of the list (the Code area does not aim its calls at a space yet).
- **The space follows the open chat.** `ChatController.open` enters the row's space *before* the page request (it needs the header); a chat of
  the Projects page is opened with its project's space (`openInSpace`). `back()`, a new plain chat and the list's pages put the personal space
  back. List actions on a work row (pin, rename, archive, delete) run in that row's space and restore personal. «Move to project» is not
  offered on a work chat and a chat is never moved into a work project.
- **The socket.** `RepositoryChatBackend.connect` uses `assistSocket(inSpace = true)` only when the backend has spaces (ERI Chat on iOS), so
  `hello.space_id` is the open chat's. A socket opened in one space is let go when the next send needs another (`connected()`); the closing of
  the retired socket is not reported as a lost connection of the chat on screen. The voice overlay still connects personal (`IosChatVoice`).
- **New work chat.** Projects page, «New work chat»: the person's work space (a chip each when there are several), its projects
  (`GET /v1/app/spaces/{id}/projects`), then one question, shared with the project (default) or private. The project's chat folder is found or
  created (`brain_project_id`, SPEC §54.3), then an empty chat opens with `ConversationCreate(project, visibility)` created in that space on the
  first message. On a work project's own page «New chat» asks the same question. «New project» in the sheet is `POST /v1/app/spaces/{id}/projects`
  (a name only; never the personal «Belongs to»).
- **Projects stay ONE list** (§290 overrides §78.2's «grouped»): the quiet Work marker is all that tells them apart.

### 404.3 Focus mode (row 19)

The header (title, agent, share, orb), the subtitle and the composer's controls (model, thinking, ring) go away; the messages, the message
field, the offline banner, error lines and the read-only bar stay. A thin bar keeps the back arrow and a «Leave focus mode» button. The toggle is a
button in the conversation header. The choice is the person's, kept on the device (`KeyValueFocusStore`, UserDefaults) and the same for every
chat. Android's focus (§78.5) hides the list beside the chat on a wide window and is per orientation and mirrored on the server (§182.5); a phone has
no list beside the chat, so here the chrome is what goes. Not mirrored to the server (so not edited on the web).

### 404.4 Host gating

All of it exists only where `ChatBackend.spaces` is set (`RepositoryChatBackend(filters = true)` with a space store) and `supportsLibrary` (focus).
Android app-chat and ERI Brain's Chat tab do not change: `spaces` is null, `focus` is null, `connect` is `assistSocket()` as before.

### 404.5 Offline (SPEC §392)

- Entering a known space is local: the persisted snapshot answers, no request. The space list is asked in the background at most once a minute, never
  while the list is the saved copy or the server did not answer.
- A work chat or a work project is created on the server with its folder. While the list is the saved copy (or the server is known not to answer),
  «New work chat», «New project» and the shared/private dialog refuse with the same precise sentence a failed save gives (what, cause, VPN, one
  action), before any call; no empty chat opens.
- **Work chats never enter the offline queue.** The queue holds personal messages and goes out in the personal space; the delivery pass waits while a
  work chat is the one acting (`OfflineModel.hold`). A work chat shown from the saved copy is read-only with the sentence «A work chat cannot wait
  offline…» (it is saved only on the server).

### 404.6 Not done

- The floating mini-chat popup (Android window feature).
- A work space's ERI Code sessions in the list and the Code area.
- Searching across spaces (the server's search is per space).
- The voice overlay in a work space; focus mode mirrored on the server.
- Space management (members, rename) stays on the web / ERI Brain.

### 404.7 Rows 15 and 20 (checked)

Row 15 (shared-with line, «Continue as a chat») is in since §390; the remark of §391 «work-space chats cannot be reported from iOS» no longer holds:
«Not right» now runs in the chat's space. Row 20: the Studio page already had «Open Studio on the web»; the Scheduled page said editing is on the web
but had no button, so it got «Open Scheduled on the web» (same address as Studio's: the profile's server).

### 404.8 Tests and what is verified on Linux

- `ChatSpacesTest` (`:core:chatui`): the fixture space passes the real id rules; the space of a row; private only on a work chat; the cross-space list
  only for a plain list; work Code sessions left out; the space chip; the visibility in the create request; no move into a work project; opening a work
  chat enters its space; back and a new plain chat go personal; a private and a shared work chat start in their space with their visibility; switching
  space asks the server for nothing; work chat/project refused with the saved copy (no call, no empty chat); a work chat of the saved copy opens in its
  space without a call and is never queueable; focus is remembered and the same for every chat; focus and spaces exist only where the library is.
- `:core:chatui:testDebugUnitTest` (all), `compileIosMainKotlinMetadata` of `:core:chatui` and `:app-ios-chat`, `:app-chat:compileDebugKotlin`.
- **Not verified:** a real server with a work space (the API calls are the Android ones, unchanged); the WebSocket `hello.space_id` on a real
  work chat; the persisted space list under Kotlin/Native; a space removed while its chat is open; the retired-socket path under a real network.

### 404.9 Mac checklist

Debug launch arguments (debug builds, with `-eriDevFixture YES`): `-eriDevPanel projects` (the Projects page), `-eriDevWorkDialog chat|project` (the
New work chat sheet, with the first project's shared/private question, or the New project dialog), `-eriDevFocus YES|NO`, `-eriDevOpenChat fx-work-shared|fx-work-private`,
`-eriDevAirplane YES`. Fixture space: «Acme», projects «Product launch» and «Roadmap 2027».

1. List: the two work chats carry «Work · Acme»; the private one also the lock; the chips «All spaces / Personal / Acme» narrow it.
2. Projects page: the «New work chat» button (absent without a work space); the sheet lists the projects and «New project»; picking one asks shared or
   private, with the hint changing; Start opens an empty chat «Product launch» (label line); sending creates a chat that comes back with the chosen visibility.
3. A work chat: the subtitle shows «Work · Acme» (and «Private»); the back arrow returns to the list and a new plain chat from there is personal.
4. Focus: the header toggle hides header and composer controls; the bar keeps back and «Leave focus mode»; relaunch without `-eriDevFocus`: still on.
5. Airplane (`-eriDevAirplane YES`): the list is the saved copy; «New work chat» says it needs the server (VPN) and starts nothing; a saved work chat opens
   read-only with the offline sentence and no composer queue.
6. Real server with a work space: write in a work chat, check on the web it is in the project (shared/private as chosen); a personal chat sent right after
   is personal; kill the VPN mid-turn in a work chat: the text comes back to the field (it is not queued).
