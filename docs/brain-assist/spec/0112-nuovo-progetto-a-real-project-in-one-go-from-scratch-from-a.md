## 112. «Nuovo progetto»: a real project in one go — from scratch, from a fork, local only (2026-10-29, branch `feat/new-project-flow`)

Before this the owner forked on GitHub by hand, added the project in ERI Work (§95 «da un repository»), then
opened an ERI Code session. Module: `brain-assist/assist/code/new_project.py`; runner: `POST /projects/prepare`.
One server API serves the app, the web and any future client.

### 112.1 The endpoint

`POST /v1/code/projects` — the ERI Code owner (`require_owner`), from the personal context (`409
code.personal_only` with `X-Brain-Space`); the Brain project's space is `space_id` in the body (default
`personal:<owner>`), as in `/v1/code/projects/from-repo`.

| Field | Kinds | Meaning |
|---|---|---|
| `kind` | all | `scratch` («Da zero») \| `fork` («Da un fork») \| `local` («Solo locale») |
| `name` | all | repository and folder name, `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`; fork: default the original's name |
| `space_id` | all | the Brain project's space: personal or a work space of the person |
| `description` | all | ≤ 350 characters |
| `connection_id` | scratch, fork | a connection of the personal space, or — for a work space — **of that space only** (§54.7); a member's personal token is never used there |
| `repo_owner`, `private`, `license`, `gitignore` | scratch | an organisation (default the connection's login), visibility, optional templates |
| `source_url` | fork | the repository to fork (not the person's own: `422 code.fork_own`; same forge as the connection: `422 code.fork_host`) |
| `git_init`, `brain_project` | local | `git init` + empty first commit on `main`; whether a Brain project is created |
| `open_session`, `task`, `model` | all | open the first ERI Code session (worktree on the folder) with the task — personal space only |

`GET /v1/code/projects/new/{key}` — where a creation stands. Both answer the same result: `{key, status, kind,
space_id, name, repo {full, url, default_branch, private, reused?}, upstream, folder, project_id,
chat_folder_id, session_id, approval_id, error?}` (`approval_status` on the GET). `status`: `new`,
`approval_pending`, `running`, `done`, `error`, `denied`.

### 112.2 The steps, each recorded and skipped when done

The request's key is a hash of (owner, kind, space, connection, target repo, folder); the state lives in
`code_new_projects` (the ERI Code store). Sending the same request again never duplicates anything and resumes
after a failure.

1. **Repository.** `scratch`: `POST /user/repos` (or `/orgs/{o}/repos`) with a first commit (`auto_init`, the
   optional license and `.gitignore` templates; Forgejo `readme`/`license`/`gitignores`). `fork`: `POST
   /repos/{o}/{r}/forks {name}` (GitHub and Forgejo alike), then `GET /repos/{login}/{name}` until it answers
   (`CODE_FORK_WAIT_S`, default 60, every `CODE_FORK_POLL_S` = 2; `504 code.fork_pending` = send it again
   later). GitHub answering with an existing fork of the same repository: that one is used.
2. **Folder** in the projects root, through code-runner `POST /projects/prepare {name, kind: clone | init,
   forge?, upstream_url?, git_init}`: clone (the token only in that one git process, `origin` credential-free),
   `upstream` = the original for a fork; or a plain folder. An existing folder whose `origin` is that repository is
   reused; any other: `409 code.folder_taken`.
3. **Brain project** in `space_id`, created as the person (mem0-api decides the rights): links `repo` primary
   (`meta.provider`, and `meta.upstream` = the original for a fork), `code_path` = the folder, `journal_slug`
   (`-2`…`-9` when the slug is taken). A project of the space already holding that folder or that primary is
   reused. `local` with `brain_project: false` skips it.
4. **Chat folder**: personal space — a history folder linked to the project (`brain_project_id`); work space — the
   managed folder of §98 (`sync_space` forced).
5. **First session** (`open_session`): a worktree session on the folder with `task`, opened by the request itself
   (never by the approval executor), recorded so a re-run does not open a second one. A work-space project: the
   client opens it in the space (`X-Brain-Space`).

### 112.3 Approval

Creating a repository or a fork is an outward write: approval kind `code_project` (same store, nonce, limits,
push and `/v1/app/approvals/{id}` as every other kind), verb `create_repo` / `fork`, payload `{key}` only. The
answer is `202 approval_pending` with the card (`approval`, with the nonce for a client allowed to approve), shown
inline at once; the push goes to the phone as well. On approval steps 1-4 run in the background; the client polls
the GET and, for a session, sends the same request again. Deny → `status: denied`. No approval when nothing is
written on a forge: `local`, a fork that already exists (`repo.reused`), or a repo already created by an earlier
run. Checked before anyone is asked: `409 code.name_taken` (the target exists and is not that fork), `404
code.source_not_found`, `422 code.connection_app_publish` («Connetti GitHub» cannot create repositories).
A token without the permission: `403 code.forge_scope` with what to grant.

### 112.4 Clients and the agent

- App: ERI Chat → Code → new session → «Nuovo progetto»; ERI Work → Progetti → «Nuovo progetto» (the three kinds
  next to the existing plain project). Web: ERI Code and the space's projects. Italian and English strings.
- ERI Code's agent (Pi) gets a stable system-prompt line (`NEW_PROJECT_NOTE`): asked to «partire da <repo
  altrui>» or to create a repository/project, it does not fork, clone or call forge APIs itself but proposes this
  flow (kind, URL, name, first task) — the server asks the approval.

### 112.5 Tests

brain-assist `test_code_new_project.py` (mocked forge: fork created after approval, existing fork reused without
approval, name taken, token scope error, idempotent re-run, space connection only, personal context only);
code-runner `test_projects_prepare.py` (init, clone + `upstream`, reuse, refusals, the prompt line); mem0-api
(a project keeps `meta.upstream` and `code_path`); Android form/view-model and API tests; dashboard helpers.

