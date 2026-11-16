## 238. Dashboard Wiki: quick open, recent and pinned notes (2026-11-16, branch `feat/dashboard-wiki-nav-2`)

Second step of `docs/design/2026-11-16-wiki-navigation.md` (after §237).

- **Quick open:** `/` anywhere on the Wiki page focuses the search box (not while typing in an input, textarea, select or editable field, not with a modifier). Ctrl/Cmd+K is deliberately NOT claimed: it is the dashboard's global «Ask the brain» palette. Typing shows the matching **titles at once**, ranked on the tree already in memory (exact, prefix, word start, substring, letters in order; accents and case ignored; each hit carries its folder path so equal titles can be told apart; a match on the path only ranks below any title match), then, after 250 ms, SiYuan's full-text hits under «In the text». Arrow Down/Up move through the results and the tree, Enter opens the best title (or runs the text search when no title matches), Escape clears.
- **Highlighted snippets:** SiYuan returns the match as a literal `<mark>` inside the text. `clipMarked` splits it into plain-text pieces with a «hit» flag and cuts a window around the first match (the old code showed the first 180 characters, where the term often is not); every piece is escaped, so no SiYuan HTML reaches the page (the old whole-string `unmark` trick is gone).
- **Pinned and recent:** a Pin button on the note, a «Pinned» and a «Recent» list (last 8 opened, 5 shown) above the tree, per device (`sb-wiki-nav`), pruned of notes that no longer exist.
- **Layout fixes:** the sidebar is capped to the viewport and the tree takes the remaining space; the open note is brought into view by scrolling the tree's own box, never the page.
- **Tests:** `wiki-model.test.mjs` gains scoring, ranking, match splitting, snippet window, recent/pin lists and the shortcut rule. Behaviour checked in a headless browser on a synthetic wiki (slash, titles at once, highlight, keyboard open, pin, recent, reload, no-result, Escape).
- **Not verified:** real SiYuan full-text results, touch devices.

