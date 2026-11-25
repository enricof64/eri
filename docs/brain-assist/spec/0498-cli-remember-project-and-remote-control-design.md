## 498. `remember` ready to use in the `eri` CLI, and the design of phone control (2026-11-25, branch `feat/cli-remember-remote`, stacked on §497)

### 498.1 `remember`, two explicit writes (server `assist/code/cli_brain.py`)

§482 had one write behind `CODE_CLI_BRAIN_WRITE=1`, in the personal tier. It is now two, both **explicit** (the CLI asks the person for every call
and shows the fact), both **only for the token's own person** (`principal.user_id`; `extra="forbid"` turns a `user_id`/`scope` into a 422; never
`family`), both marked `said_by=assistant` / `source_ui=eri-cli` so they land in «Da rivedere», both refused when the text still matches the secret
patterns of §253, both limited to 10 per 10 minutes per token.

| Tool (CLI name / manifest name) | Body | Tier | Filed as |
|---|---|---|---|
| `eri-coding_remember_project` / `remember_project` | `{fact, project}` | **work**: no personal switch | the person's own memory, category `coding` (or `work`), tags `["eri-cli", <slug>]`, `project=<slug>` (lower-cased slug `[A-Za-z0-9._-]{1,80}`); any other category is 422 |
| `eri-brain_remember` / `remember` | `{fact, category?}` | **personal**: needs `X-ERI-Personal: 1` (`eri brain personal on --yes`, never in `-p`/CI) | as in §482 |

`POST /v1/code/cli/brain/remember` is one route; a body with `project` is the work tier, without it the personal tier (so the route set pinned by the
tests does not change). The §482 recall already reads memories filed under `coding`/`work` that mention the project, so the next session in that project
starts knowing the fact. `remember_project` appears in the manifest only with `CODE_CLI_BRAIN_WRITE=1`; the model never sees a write tool the server refuses.
**To enable** (owner): set `CODE_CLI_BRAIN=1` and `CODE_CLI_BRAIN_WRITE=1` on brain-assist and recreate the container; nothing else. In the terminal both tools
ask in Ask/Auto/Plan (no read verb in the name) and run in Bypass, the mode the person chose. `brain.add_memory` gained an optional `project`.

### 498.2 Phone control: design only

`docs/design/2026-11-25-eri-cli-remote-control.md`: outbound-only channel, phone-signed frames against a key pinned on the computer (out-of-band fingerprint
comparison), remote turns always in Ask, approvals with Face ID bound to the command hash, kill switches, audit; five phases (0 read-only live state and a
«eri is waiting for you» push on top of §495's viewer, 2 days; machine registry, Plan-only prompts, approvals, hardening: about 18 more) and the residual risks.
**Nothing of it is implemented.** The parent design's §5.1/§5.2 and `eri-pi/cli/README.md` («After 0.3.1») are updated.

### 498.3 Tests

`brain-assist/tests/test_code_cli_brain.py` (a project fact is work without the personal header; filed under the project as the token's person; Bob's token
writes Bob's; a personal fact still needs the switch; health/finance category, a foreign `user_id`, a path-like project and a secret are refused; the
manifest lists `remember_project` only with writes on), `eri-pi/core/test/brain.test.ts` (the tool sends only `fact` and `project`, no personal header,
and asks). **Not verified:** a real mem0-api accepting `project` on `POST /v1/memories/` (the model in `mem0api/models.py` has the field; the tests fake the route);
that mem0 extraction (`infer=true`) keeps the project tag on the stored memory; a real terminal.
