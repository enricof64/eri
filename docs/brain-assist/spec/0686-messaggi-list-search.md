## 686. ERI Message design polish, step 5: search type filters and highlighted terms (2026-11-27, branch `feat/messaggi-design-5`)

Fifth of six steps (see §682).

### 686.1 What was already there (checked)

- The list filter chips already carry counts: «Non lette» (chats), «Tutte» and one chip per account and
  «Canali» (unread messages). Unchanged.
- The in-conversation search already highlights the term inside the bubbles, shows «3 di 12» and steps with
  up/down arrows. Unchanged.

### 686.2 Contract

- **Type filters in the conversation search**: once something is typed, a chip row under the search bar:
  «Tutti», «Link», «Da me», «Dagli altri», each with the number of matches it would show
  (`SearchScope`, `findSearchMatches(messages, query, scope)`, `matchesSearchScope`). The counter, the arrows and
  the highlight work on the filtered matches. Closing the search resets the filter to «Tutti».
- **Why not «Foto» and «Vocali»** (they are in the mockup): a photo or a voice note carries no searchable text
  (`NO_SEARCH_TEXT`: its body is a filename or placeholder), so «cucina» + «Foto» would always be empty. Making
  them real needs captions/transcripts as searchable text, a separate change; not faked here.
- **Highlighted term in the chat list**: when the list search box is not empty, the match is marked (amber
  background, bold) in the chat name and in the preview line of every row (`LocalListSearch`,
  accent/case-insensitive like the in-chat search).
- Not done on purpose: no «Gruppi» chip (a chat has no reliable group/1:1 flag in the list model; guessing
  from the name would be wrong) and no cross-chat message search (the list matches chat name, last message and
  the SMS bodies it already held).

### 686.3 Tests and what is verified

`SearchScopeTest` (all, links, mine/others); `:core:messaggi` and `:app-messaggi` unit tests. NOT verified on
a device.
