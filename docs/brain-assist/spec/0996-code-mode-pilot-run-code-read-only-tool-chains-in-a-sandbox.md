## 996. Code Mode pilot: `run_code`, read-only tool chains in a sandbox, off by default (2026-12-22, branch `feat/code-mode-pilot`)

**Implemented (pilot, behind a flag that defaults to off).** One tool, `run_code(code)`, lets the model chain many
**read-only** tool calls in one short Python program. The loops, filters and sums run outside the model; only what
the program prints comes back. It is a pack of its own (`code_mode`) that is **not loaded by default**: the model
asks for it with `load_tools` when it expects about five calls or more, so a turn with few calls does not change and
the schema costs nothing.

### 996.1 Why (and why only a pilot)

Measured offline on a fictional Finance world (24 tasks, the local driver; harness and report in the audit folder of
2026-12-22): on aggregations a program replaced 188k tokens / 38 s of plain tool calls with 25k tokens / 11 s, but the
strict go-thresholds of the evaluation memo were not all met (success +6 points against the +10 asked, failed snippets
0.6-0.8 per run against 0.3). The owner decided on 2026-12-22 to run a **minimal, safe pilot** to measure it on real
use. Nothing here is on by default and nothing here is enabled in production by this change.

### 996.2 Flag

- `CODE_MODE` = `off` (default) | `on`. `CODE_MODE_USERS` (commas) limits `on` to those people, exactly like
  `TOOL_PACKS_USERS` (no list = everybody). Needs `TOOL_PACKS=on` for the person (the tool exists only as a pack
  tool), the `chat` profile (plain ERI, no agent, no work space) and a configured code-runner.
- **Flag off = the pack does not exist**: `run_code` is not in the names `packs.available` receives, so the index,
  the declared tool block and `load_tools` are byte for byte what they were; `load_tools(["code_mode"])` answers
  «Unknown pack». Tested. No router rule or trigger word preloads it: only the model's own `load_tools` does.
- With the flag on, the only visible change is one index line (`code_mode — run ONE Python program ... for 1-2 calls
  use the tools directly`); the declared block is unchanged, so the cached prefix stays.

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
(`toollog.VIA`), refused and invalid calls included; the timings entry carries `via`/`step`. The program text is never
logged. Nothing else changes in the log format.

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
- Agents, crews, ERI Code, the pill and voice, MCP clients: chat profile only.
- Typed return shapes: connectors answer text; an `outputSchema` where a server keeps one is not used yet.
- A `codemode` arm in the evaluation (see the PR): the benchmark harness of the audit folder is the reference until then.
- Real-container verification of the 256 MiB limit and of the cold start time on the server.
- Redaction of results before a cloud model (`egress`, §945): with a cloud model the finance and health tools are refused as
  always, and nothing else changes.

### 996.8 Trial

`CODE_MODE=on`, `CODE_MODE_USERS=<owner>`, `TOOL_PACKS=on` (already the case in production), restart brain-assist; code-runner
updated first. Turn it off with `CODE_MODE=off`: the pack disappears from the next turn on. Telemetry: the tool log lines
`tool=run_code` and `via=code_mode`, and `code_mode step=... calls=... refused=...` per program.
