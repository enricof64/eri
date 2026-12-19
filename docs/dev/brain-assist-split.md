# Splitting brain-assist, in stages

`brain-assist` is one package (`assist/`, about 630 modules) in one process. The 2026-12-19 audit called it a monolith with no
internal boundaries. This page is the plan to give it boundaries, in steps that each leave the suite green and the behaviour
unchanged. Every figure below is measured with `python scripts/import_graph.py` (`--areas` for the boundary tables); rerun it
instead of trusting this page when you plan a step.

## Stage 1 (done): the import cycle

**Before:** the old ratchet reported one strongly connected component of 76 modules (101 modules in five cycles). The
measure in `scripts/import_graph.py` is slightly stricter (it also counts that importing `a.b.c` runs `a/__init__` for an
importer outside `a`) and reads the same tree as **three cycles, 97 modules: 82, 9 and 6**. The 82 were `tools/*` plus the
packages that register tools or are reached from them (`agents`, `architect`, `artifacts`, `browser`, `builder`,
`channels`, `code`, `mcp_client`, `skills`, `tickets`, `openui`, `ask_user`, `timers`). It only worked because
`ServerTool` is defined above the registration imports at the bottom of `tools/__init__.py`: an import order the
interpreter finds at run time.

**What was broken, and how**

| Cycle | Cause | Fix |
|---|---|---|
| 82 modules: `tools/*`, `code/*`, `mcp_client/*`, `architect`, `builder/*`, `agents.consult`, `artifacts.tool`, `ask_user`, `browser.*`, `channels.secretary_tools`, `openui`, `skills.*`, `tickets.tools`, `timers` | `tools/__init__.py` defined `ServerTool`, `ToolContext`, `REGISTRY`, `register`, `report`... AND imported 40 modules that import them back. About 80 modules took the registry from the package. | New leaf module `assist/tool_core.py` holds the registry and its types. `tools/__init__.py` re-exports it (`from assist.tools import ServerTool` still works), keeps `enabled()` and the registration imports. Every module that only registers a tool now imports from `tool_core`. |
| `approvals` / `approvals_pkg/*` (9) | The facade `approvals.py` re-exports the pieces; the pieces read the facade at call time (`_ap.x`) because tests patch seams on the facade. | `assist/lazy_facade.py`: `_ap = lazy_module("assist.approvals")`, a handle that resolves the module on first use and reads the CURRENT attribute each time, so patches on the facade still work. |
| `orchestrator` / `orchestration/*` (6) | Same pattern. | Same fix with `lazy_module("assist.orchestrator")`. |

**After:** `assist` 0 cycles under the new measure (`(0, 0, 0)`). `brain_core` 0. `code_runner` keeps one cycle of 3 modules (`session_common`,
`session_model`, `session_text`), outside brain-assist and frozen in the test baseline.

**Guard rails:** `tests/test_import_cycles.py` fails on any new cycle, on a stale baseline, on a new `lazy_module(...)` that
is not declared (it would hide a cycle from the measure), and imports five formerly cyclic modules cold, one per fresh
interpreter.

**What stage 1 did not do (be honest about it)**

- `lazy_module` is a declared late-bound seam, not a removal of the dependency: `approvals_pkg` and `orchestration` still
  depend on their facades at run time. Removing that means moving the test seams off the facades (tests patch
  `approvals._rows`, `orchestrator.llm`...), a mechanical but wide test change. It is stage 5.
- 1,700 or so function-level imports remain. They are not cycles at import time, but they are hidden coupling:
  `--areas` counts them separately from module-level ones.
- Nothing about processes or storage changed.

## Where the boundaries are (measured 2026-12-19)

`assist` has 633 modules. By name prefix, grouped into areas (the map is `AREAS` in
`scripts/import_graph.py`; edit it, rerun `--areas`):

| Area | Modules | Core modules it uses | Imports other areas | Imported by other areas |
|---|---:|---:|---|---|
| core (everything else) | 331 | | | |
| mail | 66 | 37 | agents, approvals, channels, code, finance, mcp | agents, channels, code, finance, schedules |
| code (ERI Code) | 62 | 45 | agents, approvals, channels, mail, mcp, schedules | agents, approvals, mail, schedules |
| agents (+ crews, skills, architect, builder) | 54 | 40 | 8 areas | approvals, code, mail, mcp, schedules |
| schedules (+ timers, followups, proactive) | 34 | 43 | 7 areas | agents, code |
| channels (WhatsApp, Matrix, check-ins, push) | 18 | 28 | mail | 6 areas |
| mcp (client) | 18 | 17 | agents, approvals, channels | 7 areas |
| research (+ web, maps, Kiwix) | 15 | 21 | mcp | agents, schedules, voice |
| voice (+ live STT, earcons) | 14 | 30 | approvals, mcp, research | agents |
| approvals | 11 | 17 | agents, channels, code | 7 areas |
| finance | 10 | 8 | approvals, mail, mcp | mail |

Reading it:

- **finance** and **voice** are the cleanest: one area imports each of them, and they import few core modules (8 and 30).
- **research** is a leaf-ish service: it only reaches `mcp`.
- **mail** and **code** are large but have a clear inside; their problem is the number of areas that call into them
  (`mail`: 5, `code`: 4) and that they call back (`agents`, `approvals`, `channels`).
- **agents**, **schedules**, **approvals** and **mcp** are the hubs. Do not split these first; give them narrow interfaces so
  the others can leave.
- The **core surface** that every area reuses is small and stable: `errors` (used by the most areas), `auth`, `spaces`,
  `brain`, `http`, `config`, `history.service`, `untrusted`, `tool_core`. That list is the future "kernel" package.

## Stages

Each stage is one PR, behaviour unchanged, full brain-assist suite green, `tests/test_import_cycles.py` green.

| # | Stage | Done when | Risk |
|---|---|---|---|
| 1 | Break the import cycle (this page) | `assist` has 0 cycles | low |
| 2 | **Directional rule**: `scripts/import_graph.py --areas` becomes a test with a frozen "area A may import area B" table. Start by forbidding the edges that are not there today (finance -> code, voice -> mail...) and ratchet the others down | a new cross-area import fails the test | low |
| 3 | **Kernel package**: move the stable core surface (`errors`, `auth`, `spaces`, `http`, `config`, `untrusted`, `tool_core`...) under one name, leaving re-export shims, so an area depends on the kernel and nothing else | areas import the kernel; shims have a removal date | medium (wide rename, no logic) |
| 4 | **Isolate finance and voice**: each into its own subpackage with a `Protocol` for what it needs from `approvals`, `mcp` and `mail` (the inbound edge, `mail -> finance`, goes the other way: finance publishes, mail subscribes) | `assist.finance.*` and `assist.voice.*` import only the kernel and their declared protocols | medium |
| 5 | **Isolate mail**: `mailclient`, `mail_*`, `himalaya`, `gmail_*`, attachments. Calls out to `agents`, `approvals`, `channels`, `code` become injected callbacks or protocols; move the facade test seams (the stage 1 leftover) while at it | mail is importable without `code`, `agents`, `channels` | high (66 modules, most tests) |
| 6 | **Isolate research and mcp client**, then **code** | same rule | medium / high |
| 7 | **Process split**, only if still wanted: the isolated areas can run as their own service behind the add-on contract (`/.well-known/eri-addon.json`), because by then they have a narrow interface. The state split (about 45 SQLite files, no cross-store transaction) is a separate decision and is NOT implied by this plan | decided on its own merits | high |

Order rationale: stage 2 first because it stops the coupling from growing while the later stages remove it; finance and voice
before mail because they are small and prove the method; agents, schedules, approvals last, because they are what everyone
else calls.

## How to keep it from regressing

- A module that only needs to REGISTER something (a tool, a route, a schedule) imports from the leaf module that holds the
  registry, never from the package `__init__` that imports the modules registering.
- If you need a late-bound seam, prefer a function-level import. `lazy_module(...)` needs an entry in `LAZY_SEAMS` of
  `tests/test_import_cycles.py` and a reason.
- Run `python scripts/import_graph.py --areas` before and after a change that adds an import between areas.
