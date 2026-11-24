## 450. ERI Messaggi: search inside a conversation (2026-11-24, branch `feat/messaggi-pack`)

### Problem

A long chat could only be scrolled. There was no way to find an old message from inside the conversation.

### Decision

- A magnifier icon in the conversation bar (phone header and Fold pane header) replaces the bar with a search bar: close (X), the query field, a counter «3 of 12», an up arrow (older result) and a down arrow (newer result). The Enter key on the keyboard goes to the previous (older) result.
- The search starts at the newest result and wraps at both ends. The current result's bubble gets the same highlight as a tapped reply quote, and every occurrence inside text bubbles is marked.
- Matching is case- and accent-insensitive («perche» finds «Perché»). The text searched is the message text; the filename for a file; photos, videos, voice notes, locations and bridge notices have no text and are skipped.
- Closing the bar (X or system Back) clears the query and scrolls back to the message that was at the top of the list when the search opened.

#### History paging

The search runs over the messages already loaded. While a query is typed (350 ms after the last key) it pages older history in, one page at a time, until the homeserver has no more or `MAX_SEARCH_MESSAGES = 2000` messages are loaded; a small spinner line shows «Searching older messages… N loaded». Paging shares the `loadingOlder` flag of the normal scroll-back, so the two never fetch the same page. Changing or clearing the query, or closing the bar, cancels it.

A phone-only SMS conversation (`local-sms:`) has no Matrix history: the whole phone thread is brought in from the local cache (the same call the normal screen uses) and the search runs on it. Nothing leaves the device for those chats.

### Tests

`ConversationSearchTest`: accent/case folding keeps string length (highlight ranges stay aligned), which message types are searchable, occurrence ranges, step/wrap order, paging stop conditions.

### Limits

Not verified on a device (no JDK on the server, CI compiles). Search covers only what the app has loaded; results older than 2000 messages are not reached.
