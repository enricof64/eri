## 996. Code Mode pilot: `run_code`, read-only tool chains in a sandbox, off by default (2026-12-22, branch `feat/code-mode-pilot`)

**Implemented (pilot, behind a flag that defaults to off).** One tool, `run_code(code)`, lets the model chain many
**read-only** tool calls in one short Python program. The loops, filters and sums run outside the model; only what
the program prints comes back. It is a pack of its own (`code_mode`) that is **not loaded by default**: the model
asks for it with `load_tools` when it expects about eight calls or more, so a turn with few calls does not change and
the schema costs nothing.

### 996.1 Why (and why only a pilot)

Measured offline on a fictional Finance world (24 tasks, the local driver; harness and report in the audit folder of
2026-12-22): on aggregations a program replaced 188k tokens / 38 s of plain tool calls with 25k tokens / 11 s, but the
strict go-thresholds of the evaluation memo were not all met (success +6 points against the +10 asked, failed snippets
0.6-0.8 per run against 0.3). The owner decided on 2026-12-22 to run a **minimal, safe pilot** to measure it on real
use. Nothing here is on by default and nothing here is enabled in production by this change.

### 996.2 Flag

- `CODE_MODE` = `off` (default) | `on`. `CODE_MODE_USERS` (commas) limits `on` to those people, exactly like
  `TOOL_PACKS_USERS` (no list = everybody). Needs `TOOL_PACKS=on` in **dispatch** mode for the person (the tool exists
  only as a pack tool whose text carries the stub module; native mode never gets it), the `chat` profile and a
  configured code-runner. Plain ERI (no agent, no work space) gets it from that alone.
- **Scoped agents** (the Finance agent's case, §692/§745): only the agents named in `CODE_MODE_AGENTS` (commas of agent
  names or ids, default none) get it, and then over THEIR connectors only (the packs `AGENT_TOOL_PACKS` builds); the
  agent's own tool list and `may_call` still decide every bridged call. `_agent_ok` lets `run_code` through only when
  the turn's packs hold it, the way it does for `load_tools`/`use_tool`.
- **Flag off = the pack does not exist**: `run_code` is not in the names `packs.available` receives, so the index,
  the declared tool block and `load_tools` are byte for byte what they were; `load_tools(["code_mode"])` answers
  «Unknown pack». Tested. No router rule or trigger word preloads it: only the model's own `load_tools` does.
- With the flag on, the only visible change is one index line (`code_mode — run ONE Python program over read-only tools: use it when you need to chain about 8
  or more tool calls ... do NOT use it for 1-3 calls`); the declared block is unchanged, so the cached prefix stays.

**Index and nudge.** The pack's index line says to use it to chain about 8 or more calls, loop over results or aggregate over
many items, and NOT for 1-3 calls. `CODE_MODE_NUDGE_AFTER` (default 6, 0 = off): after the model's 6th read-only tool call of a turn
(counted where the loop dispatches the calls the model made: not the router's prefetch, not a program's bridged calls,
not writes), once per turn, the result of that call ends with «Consider load_tools(code_mode)
to batch the remaining calls into one program.», only when the flag is on, the pack is offered and not loaded. It is in the
volatile tail, the prefix is untouched; the log line `code_mode_nudge turn=... calls=6` and the call's entry record it.
`use_tool(name="load_tools", args={packs})` now LOADS those packs and says «call it directly; use_tool is only for tools
already listed in a loaded pack» (the phase-0b benchmark showed the model repeating that call up to the turn cap, even
though its harness already answered with a «call it directly» error: an error alone did not end it); `use_tool(name="use_tool")`
gets the corrective error.

### 996.3 What the program can call

`code_mode.bridge_tools(avail)`: the tools of the packs THIS turn's person is offered (already filtered by owner-only,
features, agent and space) that pass **all** of: declared read-only (built-in: `eval.policy.READ_ONLY`; MCP/OpenAPI:
`read_only is True`), `idempotency == "natural"`, a plain identifier, not on the denylist. **Missing metadata = not
in the bridge** (fail closed). The denylist is never bridged whatever its metadata says: `run_code`, `python`,
`load_tools`, `use_tool`, `ask_user`, `ask_caller`, `consult_agent` (they end the turn or recurse),
`estrai_da_documenti` (may start a job), `share_stage`, and everything that can carry data out or suspend the turn:
`web_search`, `read_url` (a URL is an exfiltration channel that `--network none` does not stop), `location`,
`nearby_places`, `weather`, `percorso`, `isocrona`, `camera_look`, the polling tools and `load_skill`. A write tool is
therefore **unreachable**, also by name, also by hand-writing the bridge call: the boundary is the dispatcher in
`assist/tools/code_mode.py`, not the generated module.

The model sees the tools as a generated, typed Python module (keyword-only signatures, docstrings, enums) listed in
the text of `load_tools(["code_mode"])`. Built-in tools and connectors answer **text**, so every stub is `-> str` and
its docstring says «plain text (not JSON): print a slice first, parse with str methods or re». The module is capped
(`MAX_STUB_CHARS`); a tool beyond the cap is neither shown nor bridged.

### 996.4 Every bridged call goes through ONE dispatcher

`Bridge.call`, in this order: (1) the name must be in the set frozen when the program started; (2) `argcheck` errors
and `coerce`, like `use_tool`; (3) `spaces.tool_allowed`; (4) `ctx.may_call` (agent/turn rules, asked on every call);
(5) the same `_exec_tool` as a normal call: eval policy, privacy guards (finance/health refused on a cloud model),
egress and taint rules, idempotency, per-class policy, timeout, central output cap. Bridged calls do NOT go through
`use_tool` (it would autoload packs and append whole schemas to errors). Results reach the program with our
`<dati_esterni>` wrapper peeled off; the program's final output is wrapped once as a whole, as untrusted data.

**Audit.** The tool log line of a bridged call ends with `via=code_mode step=<uuid8>-<sha256[:8] of the code>`
(`toollog.VIA`), refused and invalid calls included, and one summary line per program (`code_mode step=... calls=...
refused=...`). The program text is never logged. Nothing else changes in the log format. The bridged calls' entries are
NOT added to the turn's timings or `meta.trace` (the program's own `run_code` call is, with its call count): the log is
the audit.

**Result size.** A bridged result is read by the program, not by the model, so it is capped at `RESULT_CHARS` (16000)
instead of the model's-context cap (6000), otherwise a program summing a long list would get wrong totals without any
error. A result over that still ends with the central truncation note, kept as the last line. A connector's own cap
(for example `MCP_RESULT_MAX_CHARS`) is unchanged. What the MODEL reads is only the program's output (≤ 4000).

### 996.5 Limits (hard)

30 s wall clock including the bridged calls' time; 256 MiB (the container's own memory limit, no swap); at most 50
bridged calls per program (the 51st stops the program, even if it catches the exception); at most 2 programs per turn;
the `expensive` rate tier per person; program ≤ 20000 characters; output returned to the model ≤ 4000 characters with a
marker `[output cut: N more characters; ...]`; no environment, no secret, no network, nothing kept after the run (no
scratch, no inputs, no files back).

### 996.6 The sandbox: code-runner `/python/bridge/*` (additive)

`/python/run` is one request and one answer; a program that calls tools needs a conversation. The runner gets a
**step protocol in which every connection is brain-assist's** (so no route from the runner to brain-assist is needed
and nothing is stored in a process that another worker may not have):

    POST /python/bridge/start       {code, prelude, tools, timeout_s, max_calls} -> {id, call} | {id, done, ok, stdout, error, calls}
    POST /python/bridge/<id>/reply  {ok, text}                                   -> the next {call} or {done}
    POST /python/bridge/<id>/abort

The container is the python tool's (`--network none`, read-only root, `--cap-drop ALL`, tmpfs only, no environment but
the language's) with two differences: a **cold** container with `--memory`/`--memory-swap` = `CODE_BRIDGE_MEM`
(default `256m`; a warm pool worker preloads numpy and pandas and could not honour 256 MiB), and the entry point
`eri_bridge` (stdlib only). The runner enforces the wall clock, the call cap and a reaper that kills a run
brain-assist abandoned; it also stops a worker that sends a tool name it was not given. `/python/run`, the pool and
every `session_*` module are untouched. `eri_bridge.py` joins `LIB_FILES`, so the package environment is rebuilt once
(offline) on the first start after the update.

### 996.7 Not done (deliberately)

- Writes, approvals and cards inside a program (needs abort + replay, a phase 2); today a write is refused.
- Crews, ERI Code, the pill and voice, MCP clients: chat profile only (agents only when listed in `CODE_MODE_AGENTS`).
- Typed return shapes: connectors answer text; an `outputSchema` where a server keeps one is not used yet.
- A set of eval cases for it: the arm exists (`python -m assist.eval run --tool-packs dispatch --code-mode on`, recorded as
  `code_mode` in the saved run) but eval turns have no sandbox yet, so it measures what the model chooses to load; the
  benchmark harness of the audit folder is the reference for the token/time numbers until a fixture runner exists.
- Real-container verification of the 256 MiB limit and of the cold start time on the server.
- Redaction of results before a cloud model (`egress`, §945): with a cloud model the finance and health tools are refused as
  always, and nothing else changes.

### 996.8 Trial

`CODE_MODE=on`, `CODE_MODE_USERS=<owner>`, `TOOL_PACKS=on` (already the case in production), plus `CODE_MODE_AGENTS=<agent>`
for an agent; restart brain-assist. **code-runner must be updated first, and that rebuilds its Python environment** (`eri_bridge.py`
joins `LIB_FILES`, so the environment key changes and the warm pool restarts): code-runner is also ERI Code's runner, so
update it when no ERI Code measurement is running. Turn it off with `CODE_MODE=off`: the pack disappears from the next turn on. Telemetry: the tool log lines
`tool=run_code` and `via=code_mode`, and `code_mode step=... calls=... refused=...` per program.
