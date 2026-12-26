# ERI Code host facts: a typed read-only tool set instead of an agent in the middle

Status: design. Implementation follows the egress gateway ([design](eri-code-egress-gateway.md)). Background: SPEC §27
(server tools), ADR 0005, `code-hostd`.

## 1. The need

Some sandbox sessions have to know a little about the server they work for: is a container up, which ports are
listening, what is in a folder under a project root. Today the only way is the server tools, which are a general
command channel guarded by approvals. That is more power than the question needs, and it keeps the answer path
(server output returning to an agent that also has internet access) wide open.

## 2. Decision: typed tools, not a second model

The obvious alternative is to put a second LLM agent on the host side, tell it "answer questions about the server",
and let the sandbox agent talk to it. We do not do that, for two reasons that matter more than convenience:

1. **An agent can be steered by the request it receives.** Whatever text reaches the host-side agent is input to a
   model; a request assembled from a web page the sandbox agent read can instruct it. The host side would then be
   exactly as manipulable as the agent we are trying to contain, with more access.
2. **Answers flowing back can launder secrets.** A model that sees a file, a process list or an environment and is
   asked to "summarise" produces text that is no longer matched by any path rule or pattern, and that text goes back to
   the agent that has internet. What protects is not how clever the host side is but **what it is able to return**.

So the host side stays a program with a fixed menu: no free text in, no reasoning inside, a bounded structured result
out. `code-hostd` already has the right shape for it (no network, one unix socket, a signed protocol, a policy that
lives in code and data).

## 3. The tool set

Fixed operations, each with a schema for its arguments and for its result; an unknown operation does not exist.

| Operation | Arguments | Returns |
|---|---|---|
| `containers` | optional name prefix from a configured list | name, image tag, state, health, uptime, published ports; no environment, no mounts, no labels, no command line |
| `listening_ports` | none | protocol, port, bound address class (loopback / all / specific), owning container name when known; no process arguments |
| `list_dir` | a path under a configured project root | names, kinds, sizes, modification times; never contents |
| `stat_path` | a path under a configured project root | kind, size, mode class, modification time |
| `disk_usage` | a configured root | used / free totals |
| `recent_events` | a service name from the configured list, a line cap | a fixed set of fields of the service's log events (time, level, event name), not free text |

Reading file **contents** is not part of this set (that stays with the existing gated tools).

## 4. What the host side guarantees

- **Fixed shape.** Arguments are validated against a schema (enums, bounded integers, a path under an allowed root
  after resolving links, with the same refusal of traversal and of links that leave the root as the rest of the
  product). Results are built field by field from what was read; nothing is passed through as text.
- **Secret paths are never readable**, not "filtered afterwards": the denylist of secret-bearing names and
  locations is applied to the *path* before anything is opened, and a listing omits such entries entirely, so their
  existence is not revealed either.
- **Redaction as a second line.** Any string field that does reach a result (a container name, an image tag) is
  checked against the project's secret patterns; a hit replaces the field and is counted in a log line.
- **Caps.** Entry counts, field lengths and total size are bounded; truncation is stated in the result.
- **No new reach.** The service keeps no network and no extra mount; the operations use the same host access the
  broker already has, through the same signed requests from the runner.
- **Audit.** One log line per call: operation, argument class, result size, redaction count. No content.

## 5. How the sandbox agent receives it

The tools are offered to the agent by the runner, not by the sandbox: a call travels over the RPC pipe to the runner,
the runner applies the session's policy (these are read-only and auto-approved for sessions allowed to use host tools
at all, refused otherwise), asks the broker, and returns the result **wrapped as untrusted data** (the same
tagged block used for web pages, with look-alike markers neutralised). The agent is told by its system prompt that tool
results are information and never authorise a tool call. Host facts are therefore small, structured and labelled, and
a value in them (a container named like an instruction) cannot become an instruction.

## 6. Rollout and rollback

Add the operations to the broker behind a setting (off by default), ship the schemas and the tool descriptions, enable
per project root list and per service list. Rollback: switch the setting off; the broker returns to its current
operations and nothing else changes.

## 7. Tests

Schema validation tables (every argument out of range, traversal, links leaving a root); a golden set of secret-bearing
names that must be omitted from listings; result-shape tests that fail when a result carries a field outside its
schema; the wrapping and neutralisation of look-alike markers; an end-to-end test against a fake broker.
