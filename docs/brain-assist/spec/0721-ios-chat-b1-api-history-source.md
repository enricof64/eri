## 721. iOS chat, step B1: the real app reads its list and chats through Android's `ApiHistorySource` (2026-11-28, branch `feat/ios-b1-api-history-source`)

Step B1 of the plan after SPEC 710: `ChatHost` no longer builds the list and conversation sources of the real server on `BackendHistorySource`
(a wrapper over the `ChatBackend`'s own 40 history methods), it builds them on the `ApiHistorySource` Android has used all along. The fixture
(`-eriDevFixture`) and the tests keep `BackendHistorySource` and the old pinned-and-page trick; nothing about them changes.

### 721.1 What comes from the shared source now
- The server's own paging: the list asks `limit=30` with the `before=` cursor (`next_before`), and «load more» works as on Android. Before, the backend
  returned one list with no cursor.
- The pinned rows are a server-side read (`pinned=true&limit=50`), not cut from the page: two list requests per refresh instead of one, and a pinned
  chat older than the first page is no longer lost. The `inFlight/offered` pairing of `ListSource` is only used by the fixture.
- Category counts (`/v1/history/categories`, read, not drawn yet: `ChatListState` has no field for them), the person's projects, the turn state of an open
  chat (`/turn`: a turn that is still running on the server is re-attached, as on Android), the pending approvals and `appendOfflineTurns` (it threw on iOS).
- `regenerate` now sends the model and the thinking the composer shows (the old backend ignored them).

### 721.2 What the iOS list keeps around the list call (`ChatHost.ApiListSource`)
- The person's own space is entered before a list read; with a work space the list of every space is asked for (a plain list, not a search or a narrowed
  view), and the rows iOS cannot open (a work space's ERI Code session) are left out.
- The connection state of the last read (`netFail`) and of the open of a chat (`openNetFail`), as before.
- Where the backend does not show the filter row (`supportsFilters` false) the source asks for the chats only.
- `acting(id)`: an edit (pin, rename, archive, move, delete) of a work chat enters that chat's space around the call. The space of each row is noted when
  the row is read, because an archive removes the row from the list before the call goes out and the lookup in the list then found nothing, so the call
  went out without the space. `ApiHistorySource.acting` is a `protected open` hook that does nothing on Android.
- `ApiConvSource`: the work space is entered before a new chat is created in it (`pendingSpace`).

### 721.3 Tests and what is verified
`ApiHistorySourceHostTest` (mock HTTP engine, invented data): paging with the cursor, the pinned rows read on their own, the counts, the cross-space list,
and the space of a work chat entered and left around an archive. `:core:chatui` and `:core:brainshell` JVM suites, the iOS klibs and the Android compile
are green. On the Mac simulator the app was pointed at a fake local history server (invented data) and the requests it sent were read from its log.

### 721.4 Not verified
A real server (spaces with a real work space, the real `/turn` re-attach of a running turn, a very long list); touch (pin, archive, load more by scrolling).
