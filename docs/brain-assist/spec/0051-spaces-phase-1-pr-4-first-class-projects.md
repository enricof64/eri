## 51. Spaces, Phase 1 PR 4: first-class projects (2026-10-14, branch `feat/spaces-p1-projects`)

[Design](../../design/spaces-and-work.md) §2.3–§2.4, §2.8 M3, §9.1 PR 4. Modules: `mem0-api/projects.py`
(routes) and `PgSpaceStore` (storage). The pure rules live in `brain_core.scopes.spaces`:
`validate_link`, `legacy_project_links`, `legacy_fields_from_links`, `legacy_status`, and
`project_visible` (introduced in §50).

### 51.1 The project

A project is a container in **one** space. It has:

- an `id` (`pr_<ulid>`) and a `slug`, unique in the space;
- optionally a `key` (ticket prefix `[A-Z][A-Z0-9]{1,9}`, unique in the space);
- `name`, `description`, `instructions`, and `status` (`active | paused | archived`);
- `legacy_slug`: the row of the old registry it mirrors, if any.

Attachments are **all optional**: a project with no link at all is valid. A link is
`{kind, ref, meta, role?, mirror_of?}`:

- `kind` is one of `repo · code_path · graph_repo · chat_folder · journal_slug · siyuan_doc ·
  nextcloud_folder · calendar · agent_scope · tracker`.
- `ref` is a URL, a path or an id. It is never a secret: a URL with userinfo is refused, and
  `meta` keys that look like secrets are refused too.
- `role` (`primary | mirror`) is allowed on `repo` only; `mirror_of` requires `role: mirror`.
  The roles are set by PR 5.

Responses carry `links` and `has_repo` (a repo or code-path link is attached). The code
features hang on `has_repo`.

### 51.2 Routes

| Route | Capability (§3.1) |
|---|---|
| `GET /v1/spaces/{id}/projects` | `projects.read` (only the invited projects for selected members) |
| `POST /v1/spaces/{id}/projects` `{name, slug?, key?, description?, instructions?, links?[]}` | `projects.write` (whole-space roles only) |
| `GET · PATCH · DELETE /v1/spaces/{id}/projects/{pid}` | `projects.read` / `projects.write` / `projects.delete` (archiving needs `projects.delete`) |
| `GET · POST /v1/spaces/{id}/projects/{pid}/links`, `DELETE …/links?kind=&ref=` | `links.read` / `links.write` |

Errors:

- `404 project.not_found` for a project the caller cannot read; `409 project.slug_taken` /
  `project.key_taken`;
- `422 project.bad_slug | bad_key | bad_status | bad_link`;
- `422 project.slug_locked`: the slug is shared with the legacy registry and the coding
  journal.

The personal space works whatever `SPACES_ENABLED` says. Work spaces need the flag, as every
other space route does.

### 51.3 The legacy registry: dual write

`projects` (global slug) stays the table old images and the coding tools read. Both directions
write it.

- **Primary user's personal space**: a project created there also creates the legacy row
  (`legacy_slug = slug`, plus a `journal_slug` link). Changes to name, description, status and
  repo/SiYuan links update it, and deleting the project deletes it.
- **`/v1/projects/*`** (unchanged contract) mirrors into `brain_projects` in the same
  transaction, under a SAVEPOINT. A failure of the new tables, or tables that are missing, never
  fails the legacy write; it is logged and the script below reconciles.
- **Legacy reads still come from `projects`**: only that table has `language` and keeps every
  row written by an older image. The new table becomes the read source when the old one is
  dropped (Phase 3).

### 51.4 Copying the existing registry

`scripts/migrate-projects-to-spaces.py` copies every legacy row into the **primary user's
personal space** with its links:

- repos from `github_url` and `forgejo_url`, with `meta.provider` and no role yet;
- `siyuan_doc`;
- `journal_slug = slug`;
- `graph_repo` when `--graphs-dir/<slug>.json` exists;
- `code_path` when `--code-root/<slug>/` exists.

How it runs:

- Dry run by default, in a `READ ONLY` transaction; `--commit` writes in one transaction.
- Idempotent: rows already copied are skipped, so it can be re-run after a rollback to an older
  image.
- It prints slugs only; names appear only with `--show-names`.
- The legacy table is not touched.

### 51.5 Project-scoped members (replaces the blocks of §50)

Members with `project_scope = selected` now **read and write by project** instead of being
refused:

- Memory list, search and get-by-id, the journal and coding sessions show only rows tagged with
  an invited project (`spaces.project_visible` on `payload.project` / `metadata.project`).
  Untagged space memory stays invisible.
- A memory outside their projects answers 404, including on update and delete.
- New memories must carry one of their projects (`403 space.project_required`).
- eri-rag-api `/v1/search` adds `payload->>'project' = ANY(<invited slugs>)` to the query.
- Every other data route stays fail-closed (`403 space.project_scoped`): `/v1/ask`, fact keys,
  the graph, the other document routes.

