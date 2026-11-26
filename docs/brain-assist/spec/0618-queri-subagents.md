## 618. QuERI sub-agents (2026-11-26, branch `feat/queri-subagents`)

The `eri` CLI gets a `task` tool: the model hands a self-contained piece of work to a child `eri` that runs in its own
process, context window and unsaved session, and gets back only the child's final answer. Single (`{agent, task}`) or
parallel (`{tasks:[...]}`, up to 8, four at a time). Not done on purpose: chains, project agents loaded silently, a child
that can ask the person for a yes, IDE panes.

### 618.1 Contract

- Agents are markdown with frontmatter (`name`, `description`, `tools`, `model`, `readonly`). Built in (`eri-pi/core/agents`):
  `scout`, `planner`, `reviewer` (read-only, no bash) and `worker` (all tools). The person's own: `<agentDir>/agents/*.md`
  (same name replaces). A repository's `.eri/agents` is a prompt written by someone else: loaded only if the folder is listed
  in `<agentDir>/subagents.json` (`{"trustedProjects": [...]}`).
- A child never gets more than the parent: it starts with `--access` = the parent's mode at call time (read-only agents:
  always `plan`), runs headless (`-p`), so whatever needs a yes is refused with the reason; it cannot ask.
- Plan mode lets only read-only agents run. The `task` call itself is decided by the approvals layer above the policy
  matrix (`rules.json` and the golden vectors are unchanged).
- If the parent has read the Brain's private data the child starts with the exfiltration guard on (`ERI_STARTS_PRIVATE=1`).
- A child has no `task` tool (`ERI_SUBAGENT_DEPTH=1`), no session mirror, no advisor. Output is cut at 50 KB per child;
  Esc/abort kills the children.
- Adapted from the `subagent` example of Pi (MIT, earendil-works/pi); see THIRD_PARTY_NOTICES.md.

### 618.2 Tests and what is verified

`eri-pi/core/test/subagents.test.ts`: agent discovery and trust, mode clamping, Plan gate, command line and environment of a
child, a real child process (answer, failure, abort), the tool in parallel, the approvals gate. A real run against a
local model is in the PR description.
