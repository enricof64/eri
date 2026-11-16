## 242. Dashboard Wiki: table of contents and previous/next (2026-11-16, branch `feat/dashboard-wiki-nav-3`)

Third step of `docs/design/2026-11-16-wiki-navigation.md`.

- **Table of contents:** a note with three or more h2/h3 headings gets a collapsible «On this page» box above the text; each entry scrolls to its heading (smooth unless the person prefers reduced motion) WITHOUT touching the address, which belongs to the deep link. Ids are unique in the page (`wiki-h-<slug>`, `-2` for repeats), built by `buildToc` (pure, tested).
- **Previous / next** within the same folder, at the foot of the note, in the tree's order.
- **Not done, on purpose:** backlinks (they need a new owner-only route over SiYuan's `refs` table), wiki-link resolution (`((id "title"))`, `siyuan://blocks/<id>` render as plain text: `mdToHtml` is shared and only knows http(s) links), and a drawer for the tree on phones (the list-to-note flow with Back already works; the Back button now returns to the list).
- **Not verified:** real SiYuan, touch devices.

