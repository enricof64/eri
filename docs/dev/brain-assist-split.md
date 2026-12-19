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

## Stage 4 (done): finance and voice are packages

`assist/finance/` (10 modules, was `finance_*.py` + `tools/finance_setup_tools.py`) and `assist/voice/` (14 modules: `ws`,
`dictation`, `livebus`, `live_routes`, `live_stt`, `stt_filter`, `speech_text`, `earcons`, `style`, `rt`, `metrics`, `cue`,
`profile`, `testfiles`) are subpackages. Files moved with `git mv` and only their imports changed; no logic, no route, no
tool name: the tool registry is the same 121 tools in the same order and the route snapshot test is unchanged.

**The rule, enforced by `tests/test_import_cycles.py::test_area_boundaries`:**

- From outside, import the package (`from . import voice as _voice`) and use a name of its `__init__`. Reaching a module
  (`from .voice import ws`) fails the test. The public API is the docstring and `__all__` of each `__init__`:
  finance has 5 names (`enabled`, `intake_hint`, `register_setup_tools`, `ROUTERS`, `REGISTERS`); voice has 26
  (live-brain events, spoken style, STT clean-up, TTS helpers, health counters, what `main.py` mounts).
- From inside, the area may import only the modules in `AREA_MAY_IMPORT` of that test. The lists are frozen, a second test
  fails when an entry is no longer used (so they can only shrink), and function-level imports count.
- Both `__init__` files import nothing at module level. `finance` because it is a conditional module (`assist/modules.py`
  loads it only when it mounts); `voice` because `llm` imports it and the voice modules import `llm`. `voice` resolves
  each name when it is called (`importlib` in `__getattr__`), so a test that patches `assist.voice.livebus.pack` still
  reaches the caller. The price: the static measure cannot see through `__getattr__`, so `test_voice_exports_resolve_...`
  imports every export and checks that callers use only exported names.

**Measured (`scripts/import_graph.py`, function-level imports included), before -> after:**

| | finance | voice |
|---|---:|---:|
| edges from outside the area into it | 3 -> 4 | 21 -> 13 |
| distinct area modules those edges reach | 2 -> **1** (the package) | 12 -> **1** |
| modules inside the area | 10 | 14 |
| distinct modules outside it the area imports | 16 | 35 |
| import cycles in `assist` | 0 | 0 |

Finance has one more edge because `assist.modules` used to load it from strings the measure could not see and now reads
`finance.ROUTERS`; the number that matters is the second row. The inside of `voice` still reaches 35 outside modules
(`llm`, `orchestrator`, `turns`, `lifecycle`...): `voice/ws.py` is the whole assist WebSocket (1.5k lines), not only audio,
so voice is isolated as a **package** (nothing reaches its inside) but not yet as a **leaf** (its inside reaches the turn
machinery). Making it a leaf means cutting `ws.py` into the audio transport and the turn handler, with the turn handler
injected; that is the next step for this area and not done here.

**Not done, on purpose.** The stage-4 text above asked for a `Protocol` per dependency on `approvals`, `mcp` and `mail`.
Finance has exactly three declared edges to them (`approvals` for cards and executors, `mcp_client` for the person's
connector, `attachment_bridge` for the statement upload) and they are the module's job, not accidents; a Protocol in
front of each would add indirection without removing a dependency. They stay as declared, frozen edges. The inbound
`mail -> finance` edge now goes through `finance.intake_hint`, which is the shape a later "finance publishes, mail
subscribes" change would replace.

## Stages

Each stage is one PR, behaviour unchanged, full brain-assist suite green, `tests/test_import_cycles.py` green.

| # | Stage | Done when | Risk |
|---|---|---|---|
| 1 | Break the import cycle (this page) | `assist` has 0 cycles | low |
| 2 | **Directional rule**: `scripts/import_graph.py --areas` becomes a test with a frozen "area A may import area B" table. Start by forbidding the edges that are not there today (finance -> code, voice -> mail...) and ratchet the others down | a new cross-area import fails the test | low |
| 3 | **Kernel package**: move the stable core surface (`errors`, `auth`, `spaces`, `http`, `config`, `untrusted`, `tool_core`...) under one name, leaving re-export shims, so an area depends on the kernel and nothing else | areas import the kernel; shims have a removal date | medium (wide rename, no logic) |
| 4 | **Isolate finance and voice** (done 2026-12-19, see below): each into its own subpackage with a `Protocol` for what it needs from `approvals`, `mcp` and `mail` (the inbound edge, `mail -> finance`, goes the other way: finance publishes, mail subscribes) | `assist.finance.*` and `assist.voice.*` import only the kernel and their declared protocols | medium |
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
