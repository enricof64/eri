## 856. Classic's parameters: one definition for ERI Chat, ERI Code and QuERI (2026-12-10, branch `feat/classic-parity`)

§855 let Classic stop asking for the session's own work. The owner wants **the same security parameters in ERI Chat, ERI Code (the sandbox runner) and QuERI (the `eri` CLI)**, editable from Settings, per person, and never below a shipped minimum.
This section is the single definition and how the three are kept equal. The Settings screens and their API are §857.

### 856.1 One source of truth

`code-runner/code_runner/classic_params.py` is the **canonical definition**: the fields, their defaults and bounds, the validation, the catalogue of worktree commands, the shipped minimum and the lists the screens show.
`eri-pi/core/policy/classic.json` is **generated** from it (`PYTHONPATH=code-runner python3 eri-pi/core/policy/gen_classic.py`) and read by the CLI's TypeScript port (`core/src/classic.ts`); a pytest (`test_the_shipped_json_is_the_python_definition`) fails when they differ.
`eri-pi/core/policy/classic_golden.jsonl` holds rows decided by the Python implementation (plain GET to a known host, read-only forge CLI, host-name validation); `code-runner/tests/test_classic_params.py` and `eri-pi/core/test/classic.test.ts` run the **same rows**, so a rule changed on one side only fails both
(the pattern of `rules.json`/`golden.jsonl` and `readonly_golden.jsonl`). The patterns of the rules live in `classic.json`, not in two copies of a regular expression.

### 856.2 The parameters

| Field | Values | Default | Bounds |
|---|---|---|---|
| `relaxed` | true/false | true | false = the old Classic (everything it used to ask) |
| `known_hosts_extra` | public host names | none | at most 20; lower case; at least one dot; no IP, no `localhost`, no `.local .internal .lan .home .corp .intranet .test .invalid .example` |
| `own_toolchain` | entries of the shipped catalogue | all | `pytest`, `python_tools`, `linters`, `js_tests`, `js_scripts`, `go`, `cargo`, `make`, `git_read`, `git_local`: a person switches **whole entries**, never types a command |
| `default_autonomy` | `classic`, `plan`, `semi_auto`, `full_auto` | `classic` | the level a NEW session or crew starts at; `semi_auto`/`full_auto` still need their usual confirmation (§25.22, §854.2) |
| `human_gate_default` | true/false | true | whether a crew member at `classic` implies the human gate (§854.11); an explicit `human_gate` on a member always counts |

**Not editable, shown with the reason (read only):** what arms the exfiltration guard (`guard_armed_by`: brain memories, agent memory, the coding sessions journal, tickets and work context, `host_read`, `host_exec`, artifacts, a listing of a denied path)
and what does not (`guard_not_armed_by`: the code graph, offline docs, a listing of a readable folder, §855.2); and the **hard denies** that no setting can lower (`hard_denies`: the deny list, the secret scan, protected paths, the remote-machine rules, the privacy guard).
Nothing in the parameters touches them: a value can only widen the plain-GET list with public host names, narrow or restore the catalogue, or switch the relaxation off.

### 856.3 Where each part applies

| | ERI Code (sandbox runner) | QuERI (`eri` on the person's machine) |
|---|---|---|
| `relaxed`, `known_hosts_extra` | yes (`asklist.verdict`, `_known_hosts`) | yes (`applyMode`, `loadClassicParams`) |
| plain GET to a known host (`net_read`) | free | free |
| read-only forge CLI (`forge_read`) | free | free |
| installs, inline code (`sandbox_local`) | free **in the sandbox** | **asks**: it runs on the person's own machine, outside any sandbox |
| history rewrite after a worktree snapshot (`git_rewrite`) | free | asks |
| the session's own commands on the server (`host_own`, `own_toolchain`) | free | n/a: a local `bash` that the policy allows never asked |
| `default_autonomy`, `human_gate_default` | brain-assist (new sessions and crews) | n/a |

The differences are the **environment**, not the person's choice: a category free only because the sandbox contains it stays an ask where there is no sandbox.

### 856.4 How the values travel

The person's values are stored by brain-assist (§857). For ERI Code, brain-assist sends the validated values with the new session (`meta.classic_params`); the runner validates them again (`classic_params.from_meta`: an invalid or missing value is the defaults, never half applied) and decides each call under them (`_decide`, `_host` set them for the length of the call). A session keeps the values it started with.
QuERI reads them at start from `GET /v1/app/settings/safety` with its token (best effort: offline or an older server = the defaults) and `ERI_CLASSIC_RELAXED=0` can only turn the relaxation off for one run.

### 856.5 Tests and what is not done

`test_classic_params.py` (the shipped JSON, the golden rows, bounded validation, the catalogue switches, and a session decided under a person's values: defaults, an added host, `relaxed: false`, an invalid value ignored); `classic.test.ts` (the same rows, ask mode, noAuto and deny never lifted, the server's values and the fallback).
Not done: a CLI screen to edit the values (they are edited in Settings); the ERI Chat apps reading them (§857).
