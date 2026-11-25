## 499. ERI Code on iOS: clone from a forge and «New project» (2026-11-25, branch `feat/ios-code-rest`)

### Problem

«New session» on iOS (SPEC 297, `CodeNewUi`) listed the folders of the server only. Android also starts a session on a fresh clone from GitHub / Forgejo (SPEC §28) and creates a project (SPEC §112: from scratch, from a fork, or a local folder). SPEC 466 listed both as «not on iOS yet».

### Decision

Same server calls as Android (`CodeApi` is already shared), in the shared `CodeController` and screens (`core/chatui`, no Android API). The Android `CodeViewModel` and its tests are untouched.

- **Clone** (`POST /v1/code/sessions`, `mode: clone`, `connection_id`, `repo_owner`, `repo_name`): «Clone from GitHub / Forgejo» on the New session page opens a form (connection chips, owner, repository). `openNew` now keeps `catalog.connections` and `space_projects`; the connection is picked for the person when there is one. The validation is Android's (`CodeRules.validOwnerOrRepo`, `.git` dropped). In a work space the projects without a local folder that the space can clone are chips that prefill owner and repository from the project's primary URL and carry `project_id` + visibility; a work space cannot clone without one picked. An empty session opens on the clone, like every New session.
- **New project** (`POST /v1/code/projects`, polled on `GET /v1/code/projects/new/{key}` by the shared `NewProjectRunner`): the three kinds, the «Where» space row (only with a personal and a work space), the connection of the chosen space, the options of each kind, an optional first session with its task. `NewProjectForm` / `NewProjectFormLogic` / `NewProjectUi` are the shared model Android uses. `422 code.connection_not_linked` returns the form with the hint «not linked to the space; link it in Settings, Spaces, on the web»; any other refusal is an error with Retry. When the creation waits for an approval the page shows its card: **Approve is offered only to an approver with a device lock, and only after the unlock** (`ApprovalGate`, Face ID / passcode, like every Code approval); without a lock nothing is sent (notice «no screen lock»). Deny needs no unlock. «Open session» on the done card opens the session the creation made; closing the page reads the folders again.
- `CodeBackend` gains `connections`, `newProject`, `newProjectStatus`, `decideApproval`, `projectsSpace`, `spaces` with default bodies (nothing offered / unsupported), so a fake that does not care keeps compiling.
- Strings: `code_newproject_strings.xml` (en + it), the words of Android's `new_project_*` and `code_source_clone`.

### Not on iOS

- «New empty repository» by slug (`mode: new` of the Android picker): «New project» covers it.
- «Fresh from origin» of a local repository's remote and the local forks panel (SPEC §86).
- The links «Open in ERI Work» and «Link to the space» of the Android sheet: the iOS app has no work-project screen and no helper to the web base; the hint says where to link on the web.

### Tests

`CodeNewProjectTest` (commonTest): owner / repository rules, the clone request (personal and work), clone start and open, work project prefill and requirement, a refused clone, default space and connections, form validation, approval then done then the session, the approval behind the unlock (refused, no lock, no gate: nothing sent), deny without unlock, `connection_not_linked`, folders read again on close.

### Not verified

Compiled by CI only; nothing was run on a device or simulator.
