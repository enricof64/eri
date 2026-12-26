# ERI Code: MCP guard on the egress proxy

The egress proxy (`code-egress`) holds the owner's MCP bearer and relays a sandbox session's MCP traffic. Until now it
relayed any JSON-RPC for a valid session token, trusting the approval gate in front of the agent. The MCP guard makes
the proxy itself enforce a boundary, so a call that did not pass the gate does not get through.

## What it enforces

| Control | Behaviour |
|---|---|
| Method filter | Only `initialize`, `ping`, `tools/list`, `tools/call` and the client notifications pass. Resources, prompts, sampling, completion, logging, client-side JSON-RPC responses, malformed or oversized batches are refused. |
| Tool allowlist | `tools/call` of a tool on the read allowlist passes (defaults in `code_runner/mcp_guard.py`, extendable with `CODE_MCP_READ_TOOLS`). Any other tool is refused unless it carries a grant. |
| Per-call proof (grant) | After the approval gate lets a call through (or the owner approves it), the runner sends the proxy a signed, one-time grant bound to session, server, tool and a hash of the arguments, valid for a short time. The signing key (`CODE_MCP_PROOF_KEY`) is held by the runner and the proxy only; the sandbox has no way to produce a grant. A different argument, tool, server or session, a replay, or an expired grant is refused. |
| Usage log and cap | Each call is logged with tool name and byte counts, never content. A per-session cap on calls (`CODE_MCP_MAX_CALLS`) and on bytes returned (`CODE_MCP_MAX_BYTES`) raises an ALERT log line and, in enforce mode, refuses further calls. Counters: `STATS["mcp_trips"]` in the proxy. |
| Bound token | With the guard on, the MCP right moves to a token of its own, minted per run, tied to the first network peer that uses it (or one the runner names), optionally short-lived (`CODE_MCP_TOKEN_TTL_S`, per run) and revoked when the run ends. The LLM token no longer carries the MCP right. |

## Configuration

| Variable | Where | Default | Meaning |
|---|---|---|---|
| `CODE_MCP_GUARD` | runner and proxy | `off` | `off`, `audit` or `enforce`. Unknown value = `off`. |
| `CODE_MCP_PROOF_KEY` / `_FILE` | runner and proxy | empty | At least 32 characters; not the egress key. Without it the guard cannot mint grants and the runner stays on the old path. |
| `CODE_MCP_READ_TOOLS` | proxy | empty | Extra read-only tool names (comma separated). |
| `CODE_MCP_MAX_CALLS` | proxy | `300` | Tool calls per session token; 0 = no cap. |
| `CODE_MCP_MAX_BYTES` | proxy | `8388608` | Bytes returned per session token; 0 = no cap. |
| `CODE_MCP_TOKEN_TTL_S` | runner | `0` | Lifetime cap of the MCP token of a run; 0 = as long as the run. |

With `off` (the default) nothing changes: the proxy does not parse the traffic and the control endpoint refuses
everything.

## Rollout

1. Generate a proof key, give it to runner and proxy (same secrets mechanism as the egress key). Keep `CODE_MCP_GUARD=off`.
2. Set `audit` on both. Use ERI Code normally for a few days. The proxy logs `WOULD-DENY` for every call it would
   refuse and the ALERT line if a session would hit a cap; nothing is blocked. Fix what shows up: a read tool missing
   from the allowlist (`CODE_MCP_READ_TOOLS`), a tool whose arguments differ between the gate and the wire.
   `scripts/code-guard-report.sh` summarises the `WOULD-DENY` lines of the proxy log (counts, reasons, servers, sessions)
   and says whether there is enough traffic and no `WOULD-DENY` to flip; the same log carries the coding-scope guard
   (`CODE_EGRESS_CODING_SCOPE`, docs/operate/code-coding-scope.md).
3. Set `enforce` on both (runner first or together: the runner must send grants before the proxy requires them).
4. Rollback: set `CODE_MCP_GUARD=off` on both and restart them. No data or state to undo.

Notes: grants and bindings live in the proxy's memory; a proxy restart drops them, so calls pending an approval at that
moment must be asked again. Reads count against the volume cap, so the cap also limits how much a session can pull.

## Untrusted sessions

A session created with `meta: {"untrusted": true}` (for example a run that reproduces an issue written by a stranger)
gets no `mcp`, `brain` or `scope` claim, no MCP token of its own and no MCP server in its agent config: the proxy
answers 403 to any `/mcp/...` call from it, whatever `CODE_MCP_GUARD` says. The flag can only be set when the session
is created.
