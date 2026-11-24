## 448. App: share an agent with chosen people from «Edit agent» (2026-11-24, branch `feat/app-agent-share`)

### Problem

SPEC 447 gave the Studio the audience `people` (with `shared_with`), the share plan `POST /v1/agents/share-plan` and the `share_household` / `share_servers` fields of create/patch. The Android app's «Edit agent» still offered only «Only me» and «Everyone on this server», so the administrator had to open the web to share.

### Decision

#### Models (shared code, `commonMain`, no platform API)

- `ChatAgent` gets `sharedWith` (`shared_with`) and `publish` (what a save did with the services); `AgentWrite` gets `sharedWith` and `shareHousehold`. All have defaults: an older server, which sends neither, still decodes.
- New `SharePlan` / `SharePerson` / `ShareServer` / `AgentPublish` (kotlinx serialization) and `AgentPublish.issues()`, the list of what did not happen (`refused`, `held`, `not_members`, `household_pending`).
- `AgentsApi.sharePlan(tools, sharedWith)`; the body of create/patch sends `shared_with` only with `people`, and `share_household` only with `people` or `everyone`.

#### Editor

- Third chip «Only chosen people». It, and the whole sharing section, appear only if the share plan answered: a 403 (not an administrator) or 404 hides everything without an error. An existing `people` agent keeps its chip for a non-administrator, who cannot change the audience anyway.
- With `people`: checkbox list of the persons from the plan; at least one is required to save.
- With `people` or «Everyone»: per service its state (automatic / already shared / already shared as it is / administrator only) and, for a service that runs on the administrator's own access, «Share as it is» with a confirmation dialog («the people you share with will use YOUR access»). The confirmed slug goes in `share_household`.
- The plan is re-read when the tools or the chosen persons change.
- After a save, a dialog lists what did not happen: refused (administrator only), held (left with the administrator), persons not in the shared group, services waiting for confirmation.

### Tests

`AgentFormTest` (people validity and body), `AgentsApiTest` (bodies, plan and `publish` decoding).

### Limits

The persons are shown by display name; the «not in the shared group» message lists their ids. Only `values` (English) and `values-it` exist in the app.

#### Update (SPEC 465)

The Studio editor, publishing and sharing screens are shared Compose (`core/chatui`) and run on iOS too; the tool sources and skills tabs stay Android and web.
