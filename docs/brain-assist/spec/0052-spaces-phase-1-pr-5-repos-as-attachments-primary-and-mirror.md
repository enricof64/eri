## 52. Spaces, Phase 1 PR 5: repos as attachments, primary and mirror (2026-10-14, branch `feat/spaces-p1-repos`)

[Design](../../design/spaces-and-work.md) §2.4 (primary / mirror, auto-detection), §2.8 M3b, §9.1 PR 5;
owner decisions 8 and 10. Module `brain-assist/assist/code/repo_inventory.py`. The proposal logic is
pure (`propose`); forge access is limited to GETs.

### 52.1 The rule

A project's repo link is `role: primary` or `role: mirror` (`mirror_of` = the primary's ref). Only
primaries are pushed to and synced. Proposals come from the person's **own forge connections**
(§25.13). The tokens are used only for GETs and are never returned or logged.

| Evidence | Proposal | Confidence |
|---|---|---|
| Forgejo `mirror: true`, `original_url` (credentials stripped) | the original is primary, the Forgejo repo a mirror. A registry entry that only knew the mirror gets the GitHub link **added** | `certain` |
| Forgejo repo with push mirrors | the Forgejo repo is primary, the targets are mirrors | `certain` |
| same name on GitHub and Forgejo, same head of the default branch | GitHub primary, Forgejo mirror | `probable` |
| same name, different head | GitHub primary, Forgejo mirror, with the note «convert it into a pull mirror» | `diverged` |
| only on Forgejo / only on GitHub | primary | `certain` |
| a link no connection can see | no proposal | `unknown` |

Repos are matched by `host/owner/name`, whether the URL is https, ssh (`git@host:o/r`), ends in
`.git` or carries credentials. `CODE_FORGE_HOST_ALIASES` applies.

### 52.2 The report (read-only) and the confirmation (row by row)

| Route | |
|---|---|
| `GET /v1/code/repo-inventory[?space_id=]` | Owner only (`CODE_OWNERS`, own clients). The default space is the caller's personal space. Returns `{space_id, connections[{id, provider, login, repos}], errors[], rows[], unattached[], counts}`. **Writes nothing.** |
| `POST /v1/code/repo-inventory/confirm` `{space_id?, rows: [row id…], dry_run?}` | Recomputes the report and applies **only** the listed rows, each exactly as proposed. An id that is no longer proposed is returned in `stale`, and nothing of it is written. `dry_run` reports what would be applied. |

A row is about one codebase of one project:

- `{id, project_id, project_slug, status: proposal | ok | unknown, primary, mirrors[], evidence,
  confidence, notes[], actions[]}`.
- `actions` holds the exact link changes:
  - `add_link`: a missing primary or mirror, with `meta.provider`;
  - `set_role`: `role` / `mirror_of` on an existing link.
- `id` is a hash of the project, the primary and the actions. Rows that need no change have `id: null`.

Applying goes through mem0-api **as the person**:

- `POST /v1/internal/spaces/{space}/projects/{pid}/links?as_user=` (service credential only;
  `GET …/projects?as_user=` for the read).
- The project rules of §51 apply to that person: membership, `links.write`, and the legacy dual
  write. The legacy registry therefore gets `github_url` once a GitHub primary is added.
- `as_user` must be an active person. Someone who is not a member gets 404.

### 52.3 CLI

`scripts/repo-inventory.py`:

- With `ASSIST_URL` and `BRAIN_TOKEN` (an ERI Code token of the owner, read from the environment
  and never printed), it prints the report.
- `--confirm id,id` applies those rows; add `--check` for a dry run.
- Stale rows exit with code 1.

