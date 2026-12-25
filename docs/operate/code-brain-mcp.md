# ERI Code: the Brain MCP stays out of project sandboxes

A coding session needs the code world (tickets, coding-session journal, code graph), not the owner's personal data
(memories, documents, journal, contacts, tasks, finances). The Brain MCP carries the personal data, so a project
session should not have it: text the agent reads (a web page, an issue) could try to steer it into reading it.

## Controls

1. **Runner**: with `CODE_BRAIN_MCP_IN_SANDBOX=0` the session's MCP config lists the Coding MCP only; the Brain MCP is
   not written at all. Sessions of the host projects (`CODE_HOST_PROJECTS`, default `server`, which act outside the
   sandbox by design) keep it. Board children never get it.
2. **Proxy**: with `CODE_EGRESS_BRAIN_REQUIRES_CLAIM=1` `code-egress` refuses every `/mcp/eri-brain` request whose
   session token lacks the `brain` claim, even if the sandbox asks for it. The runner puts the claim only on the tokens
   of sessions allowed the Brain MCP.

| Variable | Where | Default | Meaning |
|---|---|---|---|
| `CODE_BRAIN_MCP_IN_SANDBOX` | runner | `1` | `0` = only host-project sessions get the Brain MCP |
| `CODE_EGRESS_BRAIN_REQUIRES_CLAIM` | proxy | off | `1` = the proxy needs the `brain` claim for the Brain MCP |

Defaults keep today's behaviour.

## Rollout

1. Deploy the runner and proxy with both flags at their defaults (nothing changes).
2. Set `CODE_EGRESS_BRAIN_REQUIRES_CLAIM=1` on the proxy first: the runner already mints the claim for every session
   allowed the Brain MCP, so nothing breaks. Tokens of runs started before the runner upgrade lack the claim and lose
   the Brain MCP until their next run.
3. Set `CODE_BRAIN_MCP_IN_SANDBOX=0` on the runner and restart it. New runs of project sessions get the Coding MCP only.
4. Rollback: set the runner flag to `1` (or remove it) and the proxy flag off; restart both.
