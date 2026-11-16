## 62. ERI Work, Phase 2: project links to an ERI Note folder and a Nextcloud folder (2026-10-15, branch `feat/work-p2-folder-links`)

Backend for the project page's «Note» and «Documenti» tabs (the Lavoro app shell is being designed). Modules:
`brain_core.scopes.spaces` (`note_folder`, `folder_ref`), brain-assist `work_hub.py`.

- **Link kinds**: `nextcloud_folder` (a WebDAV folder, ref `/A/B` relative to the account root) and the new
  `note_folder` (an ERI Note folder = a Nextcloud Notes category, ref `A/B`). Both are folders of the **space's**
  Nextcloud account (the work scope's connector, §54.5). They are normalised by `folder_ref` on every write (`/` or `\`
  separators, empty segments dropped). `.`, `..`, control characters and segments over 255 characters are refused, and so is the account root (`422 project.bad_link`).
  They are added with the existing links API (§51.2, `links.write`). No migration: `kind` has no database constraint.
- **Check before linking**: `GET /v1/app/spaces/{sid}/projects/{pid}/links/check?kind=&ref=` (brain-assist, in that
  work space, the person must read the project) → `{ok, kind, ref, reason?, exists?, notes?, link?}`.
  - `nextcloud_folder`: the folder must exist and be a folder (`not_found`, `not_a_folder`); `link` opens it in
    Nextcloud when `PUBLIC_NEXTCLOUD_URL` is set.
  - `note_folder`: always `ok` when the space has Nextcloud; `exists` and `notes` count the notes in it and below
    it. A new folder is created by its first note.
  - `reason: not_configured` when the space has no Nextcloud account of its own. The person's personal account, and a
    fallback folder inside someone else's account (`NEXTCLOUD_FALLBACK_ROOTS`), are **never** used.
  - Nothing is copied, created or moved.
- Tests: `brain_core/scopes/test_spaces.py::test_folder_links`, mem0-api
  `test_projects_spaces.py::test_folder_links_are_normalised`, brain-assist `test_work_hub.py` (folder exists / missing /
  a file; note folder existing / new; only the space's account; refusals).

