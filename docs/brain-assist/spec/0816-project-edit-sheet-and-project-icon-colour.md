## 816. Project edit sheet, icon and colour (2026-12-02, branch `feat/project-edit-sheet`)

Amends §21 (projects). Clients: ERI Chat/Brain (Android, iOS — shared KMP code) and the web dashboard.

- **Edit sheet.** «Nuovo progetto» / «Modifica il progetto» is a near full-height bottom sheet (`ProjectDialog` →
  `ProjectEditSheet.kt`), the same container as «Seleziona modello» (`ModalBottomSheet`, `skipPartiallyExpanded`):
  title and close on top, the form scrolling in the middle (`imePadding`, so the keyboard never covers a field),
  **Annulla / Salva** pinned at the bottom. It replaces the small centred `AlertDialog`. Fields unchanged: name,
  description, instructions, icon, colour, default agent, owner (new only), Nextcloud folders.
- **Icon and colour.** The pick shows a ring and a tick (and a live preview tile of the icon on its colour); tapping the
  picked one again clears it. Root cause of «tapping does nothing»: the selected icon tile used `primaryContainer`,
  which the ERI theme maps to the same `s3` as the unselected `surfaceContainerHigh` (no visible state), and the saved
  values were never drawn — `ProjectBadge` always showed a plain folder with a tiny colour dot only at ≥28 dp. The
  badge now shows the project's emoji (a folder when none) on a tile tinted and rimmed with its colour.
- **Contract: clearing.** The apps' JSON drops nulls, so a PATCH could never remove an icon or colour. On
  `PATCH /v1/history/projects/{id}`, `icon: ""` and `color: ""` mean «none» (stored as NULL); an absent field is
  unchanged. `color` is `#rrggbb` or `""`; anything else is 422. `POST` is unchanged (`null`/absent = none).
- **Web.** The project form gets the same icon picker (12 emoji, tap again to clear; the colour input was already
  there). An edit sends `icon: ""` to clear. The lists already drew `icon`.
- Tests: `brain-assist/tests/test_project_look.py` (create/list/patch/clear/422), `ProjectLookTest` (pick rule, wire
  format of the clear), `mem0-dashboard/tests/chat-project-look.test.mjs`.
