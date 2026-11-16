## 78. ERI Chat without a switcher: every space at once, the space of the open chat (2026-10-15, branch `feat/eri-chat-spaces`)

Owner decision (after §56): ERI Chat shows the person's chats of every space together; the space of a request is the
space where the chat lives. The ERI Brain app keeps its switcher and its Lavoro shell (§77). Modules: brain-assist
`history/routes.py`; Android `core:model` (`history/History.kt`), `core:network` (`net/HistoryApi.kt`,
`spaces/SpaceStore.kt`), `app-chat` (`MainActivity.kt`, `ui/ChatHome.kt`, `ui/SpacesUi.kt`, `ui/HistoryPane.kt`,
`ui/PanelPages.kt`, `history/*`, `code/CodeViewModel.kt`).

### 78.1 The lists of every space (brain-assist)

| Route | What |
|---|---|
| `GET /v1/history/spaces/conversations?space=&pinned=&archived=&channel=&category=&before=&limit=` | the person's chats of the personal space and of every work space they are a member of **now**, newest first; work rows carry `space_id` and `space {id, name}`; `space=personal` or `space=<ws_…>` narrows it; `spaces` lists the work spaces read |
| `GET /v1/history/spaces/projects?archived=` | the chat folders the same way: personal first, then each work space's (with `space`) |

- Each space is read with **its own reach**: the person's principal narrowed to that space by mem0-api (`spaces.apply`,
  the membership checked now), then the store's space clause and `history.sees` — another member's private chat, a
  project-scoped member's other projects, a space the person is not (or no longer) in never show; a space they are not in
  is not even named. Personal rows are exactly §16's.
- The work spaces come from `GET /v1/internal/space-scopes` (service); mem0-api unreachable → the personal list, as before.
- Asked from inside a space (`X-Brain-Space`) → `422 history.personal_only`. With `SPACES_ENABLED` off → the personal list.
- Search (`q`) and a project's list stay per space (the open chat's), as before.

### 78.2 ERI Chat (Android)

- **No switcher.** «Recenti» mixes the spaces: a work chat shows a lilac chip «Lavoro · Acme»; the Tutte/Chat/Voce/Code
  tabs stay; chips «Tutti gli spazi · Personale · Lavoro…» filter by space. «Progetti» is one list grouped by space
  (Personale, then each work space, with its projects that have no chat yet).
- **The space of a request is the open chat's.** Opening a chat of another space moves there silently (requests carry
  its `X-Brain-Space`, the WebSocket its `hello.space_id`, §53.1) — the app's state per space is unchanged (view models,
  offline copy). Actions from the list on a chat of another space open it first. The lists of every space never carry
  the header (`SpaceRules.sendsHeader`).
- **New chat**: outside a work project = Personale (from a work chat too). Inside a Lavoro project = that project, shared
  with it (default) or private (§54.2: every work chat lives in a project).
- **«Nuovo progetto»** in a work space creates a project of the space (`POST /v1/app/spaces/{id}/projects`, a name only):
  the personal «Appartiene a: Me / family…» chips never appear there. In Personale, as before.
- **Links from ERI Brain's Lavoro** (§77): `brain://chat?space=&project=&visibility=` (+ `EXTRA_TEXT`) starts a chat in
  that work project with the text in the composer (never sent); `brain://code?space=&project=` opens ERI Code's new
  session with that project picked (its folder, else a clone of its primary). Only these say «Passato a …».
- Separation is unchanged: memory, tools and prompt follow the chat's space (§53).

### 78.3 Tests

- brain-assist `tests/test_history_spaces.py`: personal and work chats mixed with their chip, newest first, the space
  filter; another member's private chat, a stranger, a space the person is not in never listed; a project-scoped member's
  chats and folders; refused inside a space; flag off and mem0-api unreachable = the personal list.
- Android `SpacesChatTest` (no switcher, which chats are of another space, the cross-space query only without project or
  search, the space chip filter, rows and folders carrying their space), `SpacesTest` (the lists of every space never carry
  the header).

### 78.4 Spoken chats keep their voice marker

Since the assistant pill continues the ERI tab's conversation (channel `app`, category `chat`), its spoken chats lost the
«Voce» icon and filter, which read only the `assistant` category. Now:

- a conversation with at least one spoken turn (`input: voice`) carries `meta.voice`, set when the turn is stored, and
  history migration 12 sets it once on the chats that already have one; the lists add `voice: true` (absent otherwise);
- `category=voice` (a list filter, not a category) = the `assistant` quick requests **and** every chat with
  `meta.voice`, in `GET /v1/history/conversations` and `GET /v1/history/spaces/conversations`;
- ERI Chat's «Voce» asks for it, and a spoken chat's row shows the voice icon (next to the title on a project row).
- Tests: brain-assist `tests/test_history_voice.py` (the marker on a spoken `app` chat, «Voce» with quick requests and spoken
  chats but not typed ones, across spaces too, the migration on existing data); Android `VoiceRecentsTest`.

### 78.5 Focus mode (wide windows)

On a wide window (an open foldable, portrait or landscape) a button in the chat's top bar hides the list on the left and keeps
only the conversation, and brings it back; remembered on the device separately for portrait and landscape. A page of the
panel (Progetti, Code…) still shows the list. Phones and a folded foldable are unchanged (the drawer). Test:
`ChatFocusTest`.

