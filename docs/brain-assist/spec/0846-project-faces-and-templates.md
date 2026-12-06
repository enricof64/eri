## 846. Project faces and templates (2026-12-06, branch `feat/projects-business`)

Design: `docs/design/2026-12-05-business-projects.md` (sections 3, 8, 12). A project is not one kind of
thing: it carries a **set of faces** (`code, product, business_plan, client, research, launch, comms, event`)
and each face brings a declarative template (Home sections, starter documents, goals, milestones,
routines, suggested link kinds, capability flags). Migration `0029_project_faces` adds two tables and is
applied at startup (`project_faces.ensure_project_faces`); until then the routes answer 503
`project.faces_unavailable` and project views carry no `faces` key (old clients are unaffected).

### 846.1 Contract

mem0-api, errors carry `X-Error-Code`, a non-member gets 404:

- `GET /v1/project-faces`: the vocabulary and what each face brings.
- `GET /v1/spaces/{id}/projects/{pid}/faces` (`projects.read`): `faces` (stored), `effective_faces`
  (stored, or `code` implied by repo/code_path/graph_repo links: no backfill), `applied`, `capabilities`.
- `PUT /v1/spaces/{id}/projects/{pid}/faces` (`projects.write`; `guest_readonly` refused): replaces the
  face set `{faces: [...]}` and applies the template of every face never applied before. Unknown face:
  422 `project.bad_face`, nothing written.
- `POST /v1/spaces/{id}/projects` accepts `faces`; the project view carries `faces` and the face
  capabilities merged into `capabilities` (a face never removes what a link grants).
- The same routes under `/v1/internal/…?as_user=` for brain-assist.

**Applying is once per (project, face)** and idempotent: the `brain_project_template_runs` row is claimed
first (`INSERT … ON CONFLICT DO NOTHING`) and the seeds are created only if the claim succeeded, in the
same transaction, so a retry or a concurrent double submit creates nothing twice, and removing then
re-adding a face does not re-seed. It creates **documents** (kind `doc`, status `draft`, outline only,
English titles) and **goals** (counted against the cap of 5; skipped without `tickets.write`). Milestones,
routines and suggested link kinds come back as `suggestions` only: their stores are not part of this work.
Deleting a project cascades to both tables; the documents a template created follow the existing rule of
§61 (a project with documents is archived, or its documents are deleted first).

### 846.2 Tests and what is verified

Offline: `mem0-api/tests/test_project_faces_api.py` (in-memory double `faces_harness.py`),
`test_project_faces_ensure.py`, `brain_core/scopes/test_project_templates.py`, the static migration test.
Not verified: a live Postgres rehearsal of 0029 and of the concurrent claim (no database in the build
environment); the SQL of `PgFaceStore` is exercised only through the double.

### 846.3 Web: the project Home (branch `feat/projects-home`)

The project page (Panoramica) of the web dashboard gets a **"What this project is"** card
(`js/tabs/progetti.js`, pure part `js/work/faces-model.js`): one toggle chip per face from
`GET /v1/project-faces`; a tap does `PUT …/faces` with the new set and shows what was created
(documents and goals) and the suggestions the server returned (milestones with dates, routines, link
kinds to add). Without `can_write` the chips are disabled; a server that does not know the route (404) hides
the card; 503 `project.faces_unavailable` shows a note. Texts are keys under `tab.progetti.faces.*` in
`en.json` and `it.json`. Not done: face-driven Home sections beyond this card (pinned documents, milestones,
people, editorial calendar need their stores first), Android and iOS (not built, not verified).
