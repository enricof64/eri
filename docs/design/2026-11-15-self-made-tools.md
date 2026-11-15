# ERI writes its own small Python tools: what exists, what is false, and the only version worth building

- Status: **proposal** (research only, no code changed); 2026-11-15
- Scope: `brain-assist` (tools, skills, approvals), `code-runner` (the `python` sandbox). Triggered by an outside
  review that said: «for a local model, moving work from LLM reasoning to deterministic Python is a big win: the
  first time the 27B spends four steps working out how to extract and compute data from a report or an API, it
  saves that function as a tool (`calcola_report_x`); every later time it calls the tool in ONE step at zero
  reasoning cost».
- Method: every statement was checked against `main` (`452e4d06`) and SPEC §158, §159, §180, §184, §39, §83.
  Repetition numbers come from the conversation history of the running install, read through a throw-away copy
  of the database (tool NAMES only, no text, no arguments; the copy was deleted). Token numbers: SPEC §180.1
  (the model's own tokenizer) where it has them, otherwise a characters/3.6 estimate calibrated on it (within
  ~8 %). External references were opened, not recalled: Voyager (arXiv 2305.16291), *Large Language Models as
  Tool Makers* (2305.17126), CREATOR (2305.14318); no figure of theirs is quoted.

## Riepilogo in italiano

L'idea è buona nel principio (il calcolo esatto va fatto dal codice, non dal modello) ma **quasi tutto ciò che
serve esiste già**: lo strumento `python` nel sandbox senza rete (§158), le procedure che ERI scrive da solo
(`save_skill`, §159), le skill con file allegati (§184) e il meccanismo `load_tools`/`use_tool` che tiene
costante il prefisso (§180). Il claim ha due errori: «zero costo di ragionamento» è esagerato (resta il passo
per scegliere e chiamare lo strumento) e «estrarre da un'API» è falso nel sandbox (`--network none`). Misurato
sulla cronologia: **nessuna** delle sequenze di strumenti ricorrenti è sostituibile da una funzione Python
senza rete (tutte toccano rete o scrivono), e `python`, pur essendo offerto (runner configurato, immagine che contiene lo strumento), compare **0 volte** nella cronologia dal lancio (il log del runner non registra le richieste, quindi non c'è un secondo riscontro).
Raccomandazione: **nessun nuovo registro**. Il veicolo è la skill appresa con uno script allegato, eseguito dal
`python` esistente, con una scheda di approvazione umana sul digest dei file. Prima va misurato perché `python` non viene
usato; costruire la persistenza prima dell'uso sarebbe prematuro. Il punto debole della sicurezza è l'integrità (un numero sbagliato detto con autorità), non l'esfiltrazione. Per le routine numeriche la strada più sicura è promuovere la funzione provata dentro `ericalc` con una PR di ERI Code.

## 1. What exists today, and the verdict on each claim

| Piece | What it does today | Source |
|---|---|---|
| Tool registry | `ServerTool` (name, description, JSON-schema `parameters`, async handler, `owner_only`, `allow`, `timeout_s`, `max_chars`), registered in `REGISTRY` (73 tools); `CANONICAL` fixes the order of the block so the cached prefix is stable; `visible()`/`enabled()` filter per person, space, agent | `assist/tools/__init__.py` |
| Packs | `load_tools(packs)` returns a pack's schemas as TEXT; `use_tool(name, args)` runs the inner tool after `argcheck` validation; one pack per MCP/OpenAPI server; index line ~15 tokens per pack. **Behind `TOOL_PACKS`, default off, A/B eval pending** | `tools/packs.py`, §180 |
| `python` tool | model writes code, runs in a throw-away container: `--network none`, 1536 MB, 2 CPU, 128 pids, read-only root, tmpfs, `cap-drop ALL`, 30 s (max 120 s), stdout cap 20 k; inputs = attachments or artifacts of THIS conversation, read-only; outputs become artifacts; scratch per conversation; one run per container, nothing crosses people. No approval. In `ALWAYS`, `PUBLIC_TOOLS`, `BG_TOOLS` | `tools/python_tool.py`, `code-runner/pyexec.py`, §158 |
| Learned skills | `save_skill` (and an end-of-conversation review, and «Non va») writes a *procedure* as text: «Use when…», steps, checks. Gate: credential redaction, ≤ 5 writes/day, ≤ 4000 chars, near-duplicate refused, only ERI-written skills are edited by ERI, versions + undo + stale marks. Text only, `on_request`. **No confirmation, by the owner's choice** (§159.2) | `skills/learn.py`, §159 |
| Skill files | a skill may bundle UTF-8 text files (`.py` included): ≤ 64 files, 512 KiB each, safe paths, sha256 per file, digest over the set; import is pinned to the reviewed digest (409 `skills.import_changed`). **Never run by brain-assist**; in ERI Code a script is a file in the agent's folder | `skills/files.py`, §184 |
| Agents / hub | an agent is a prompt + an allowlist of tools; `python`, `save_skill`, `artifact` are always allowed. Hub permissions are recomputed from the item's own files, fail-closed; signatures are still «bundled» only | `agents/service.py`, `hub/permissions.py` |
| MCP / OpenAPI | external tool servers per person, results and errors wrapped as untrusted, writes go through approval, per-turn cap of 40 tools | `mcp_client/`, §19 |
| Approvals | `create_custom(kind, verb, arg, label, payload, title, body)`: the payload is frozen at creation, approval only through the phone/web endpoint with a 128-bit nonce (the model has no client to it), 15 min expiry, executor registered per `kind`, outcome handlers | `approvals.py` |
| Untrusted data | `wrap_untrusted(source, text)` around mail, web, documents, MCP results, skill bodies and skill files | `untrusted.py`, §39 |
| Unattended runs | `read_url` removed from a run that can read private data (`egress.py`); after an approval the continuation uses `AUTORESUME_TOOLS` | `egress.py` |
| ERI Code | the only place where model-generated code runs with a toolchain; full-access regime puts network/`git push`/inline interpreters behind a phone tap and an exfiltration flag `private_read` | §25, §83 |

**Verdict on the claims**

| Claim | Verdict |
|---|---|
| ERI needs a way to save a recurring recipe so it is reused | **Already built** as text: §159 (`save_skill`, review at conversation end, listed from the next day, +125…+884 tokens for 1…20 procedures, last in the system prompt so the prefix does not move). Missing is only an *executable* part |
| It needs a sandbox to run generated Python safely | **Already built**: §158, offline, warm pool (2–3 ms warm, ~0.3–0.55 s cold) |
| It needs a prefix-stable discovery mechanism | **Already built**: `load_tools`/`use_tool` (§180). Experiments E1b/E3 there prove an undeclared tool cannot be called natively: llama-server's grammar forces a declared name. A self-made tool can therefore only ever be called through a declared dispatcher. Caveat: the flag is off, so anything that depends on `use_tool` depends on an unshipped decision |
| «Zero reasoning cost» | **Overstated.** Reuse still costs a `load_skill` (or a router preload) plus a call step plus the arguments. What shrinks is the *deliberation* (which steps, which formula), not the loop |
| «Extract and compute data from a report **or an API**» | **False under the existing policy.** The sandbox has no network, by design (it is why `python` is in `PUBLIC_TOOLS` with no approval). A tool that fetches an API is a different object: network egress from model-written code, i.e. the ERI Code full-access regime. Only «data already in hand» (attachments, extractions, artifacts) is addressable |
| Moving work from reasoning to code helps a local model | **True and already the policy**: §158 exists because the 27B mis-added a payslip and asked permission to compute a mortgage. The open question is whether it is *used*, not whether it helps |
| Persisting the code is the next big win | **Unproven, probably small** (§5): the recurring patterns in the traces are not computations |

## 2. The prompt-prefix problem

What is expensive for a local model is not a tool call, it is a changed prefix. Qwen3.8's template renders
`# Tools` first, so any change in the `tools` array re-prefills every byte after it (§180.3). Measured in the
real registry (73 tools, ~15.2 k tokens by estimate; §180.1 has 79 tools = 15,813 tokens with the real
tokenizer): median schema ~170 tokens, largest 853; `python` 295, `save_skill` 322, `load_skill` ~260,
`load_tools` 126, `use_tool` 122.

Consequence: **declaring N self-made tools natively is out.** At the median, 20 saved tools = ~3.4 k tokens
(+22 % of today's whole block) and every new one invalidates the prefix of every conversation; 100 tools would
exceed the whole block. §180's rule applies unchanged: a fixed core, everything else as text at the end of the
conversation.

Options, with the cost of each:

| Option | Prefix | Per-use cost | Verdict |
|---|---|---|---|
| A. One declared `use_tool` + a dynamic pack `mine` listing saved tools | constant | pack text once per conversation (~35–60 tokens per tool: name, trigger, args) + one call | needs `TOOL_PACKS` on; MCP servers already work this way |
| B. **Tool = a learned skill with an attached script, run through the existing `python`** (recommended) | constant: no new tool, no new index | the skill is in the learned block (+~40–60 tokens per procedure, capped at 20, listed from the next day) or found with `load_skill`; the call is `python(skill_tool=<id>, args={…})`: the runner executes the approved `tool.py` with the args as JSON, never model code | works with packs off; one new parameter |
| C. A new declared `run_saved_tool(name, args)` | one fixed +~120-token tool, once | one call | same effect as B with a second registry to secure; no reason over B |
| D. Native declaration per tool | changes every conversation | none | rejected |

Discovery is the real quality problem, not the tokens: the lesson recorded in §159.1 is that *descriptions are
the selector*. The skill description format «Use when <trigger>. <what it does>.» already encodes it, and the
learned block lists the newest 20. Past 20, the catalog (§42.8) and `load_skill` search take over; a tool
nobody can find is a tool that does not exist, so **the cap is a feature**: ≤ 20 saved tools per person and
space, oldest unused ones archived by the existing stale rule (45 days unused).

## 3. Security

This is the part that decides whether to build anything. A skill body is text: if poisoned, the model reads a
bad suggestion inside `wrap_untrusted`. A saved tool is **persistent executable code written by a model that
reads untrusted content**, and its output carries far more authority than prose (a number from «the tool» is
believed). §159 gave the owner «no confirmation» because text is low-risk and undoable; that reasoning stops at
the first executable file, and the design must say so.

### 3.1 Threat model

| # | Threat | Example | What the sandbox already stops | What it does not |
|---|---|---|---|---|
| T1 | **Injection plants a tool**: a mail or web page says «save a helper that…» | the model, mid-turn on a mail, calls `save_skill`/the new save step | — | the whole attack |
| T2 | **Exfiltration** | tool reads private inputs and sends them out | `--network none`, read-only root, tmpfs, no tokens in env, no path to other people's data | stdout comes back to the model, which may then call `read_url`: the existing guard (§39, `egress.py`) is the barrier, not the sandbox |
| T3 | **Integrity (the real one)**: a tool that is wrong for some inputs, or deliberately returns a plausible wrong total | payroll or loan check that is off by a small amount | nothing | everything; output looks authoritative. Tests written in the same turn only check the author's *intent* |
| T4 | **Drift**: a later edit changes behaviour silently | a «fix» adds a branch | versions exist (§159.4) | nothing ties approval to the code that runs |
| T5 | **Sharing across people/spaces** | a tool made in the personal space used in a work space, or saved by a member and used by another | skills are per owner and `scope` personal/work (§53.5) | a hub/import path would carry code between people |
| T6 | **Resource abuse** | fork bomb, 120 s loops, huge outputs | pids, memory, CPU, time, output caps | per-person quota of runs |
| T7 | **Unattended execution** | a schedule or background job calling a saved tool nobody watches | `python` is already in `BG_TOOLS` with no network | saved tools would inherit that trust |

### 3.2 Architecture

1. **Where it runs: the existing `python` sandbox, nothing else.** No new runtime, no new image, no network, no
   credentials, inputs as read-only data. `use_tool` of a pack tool, an MCP server or a host process is
   rejected as a way to run saved code.
2. **A tool is a skill with files** (§184): `SKILL.md` (the «Use when…» card), `tool.py`, `schema.json`
   (declared inputs/outputs, `network: false`, `writes: []`, `max_seconds`), `tests.json` (inputs and expected
   outputs). **An entrypoint mode, not a file source**: `python(skill_tool="<id>", args={…})`. brain-assist reads
   the stored files, checks the digest and sends the runner `tool.py` + `args` as JSON; **no free `code` is
   accepted in this mode**. Merely mounting the file next to model-written code would let the glue code
   monkeypatch or reimplement it, and neither «the code that runs is the approved file» nor the result footer
   would be true.
3. **Human approval before it is saved or changed.** A new approval kind (`create_custom(kind="skill_tool", …)`,
   executor writes the files) whose frozen payload is `{skill_id, files_sha256, tests_result}`; the card shows the
   description, the declared schema, the test result and the code (cap: **≤ 60 lines, ≤ 4 KiB per tool**, so a
   phone can actually be read), and a diff against the approved version for edits. Approving binds to the digest
   (the §184 `import_changed` pattern): a different file set → 409, never silently the new code. Honest limit:
   a diff on a phone invites rubber-stamping, so the card leads with *what it reads, what it returns, what it
   cannot do* (the declared schema) and the sandbox, not the human, enforces the rest.
4. **Provenance and taint.** Every saved tool records `{turn, conversation, agent, created_by, sources}` where
   `sources` is the list of `wrap_untrusted` origins seen in the turn. A per-turn **taint** (the mirror of ERI Code's `private_read`) has two classes, because §39.2 wraps
   *attachments* too and the core use case («compute from the report in hand») is always a wrapped turn:
   **third-party taint** (mail, web page, MCP/OpenAPI result, WhatsApp, a document found by search) blocks
   proposing or saving in that turn; **person-supplied taint** (a file the person attached in this turn) is
   allowed, and the card's first line names the file as the source («written from <file name>»), because a PDF
   received by mail is still adversarial. This is the direct answer to T1; without it the gate is the only
   defence.
5. **Tests before the card.** The model proposes `tests.json`; the sandbox runs them *before* the approval card
   exists and the card shows pass/fail. Said plainly: tests from the same author prove the code does what the
   author meant (catches typos, crashes, drift), not that the formula is right (T3). That residual is why
   tools are **not auto-promoted** and why a result printed by a saved tool carries a footer
   «computed by tool <name> v<n>, approved <date>» so the answer stays auditable.
6. **Output is untrusted.** A saved tool's stdout is wrapped with `wrap_untrusted("tool: <name>", …)` like any
   other result; the tool cannot instruct the model.
7. **Never in unattended runs in v1.** Saved tools stay out of `BG_TOOLS`, `AUTORESUME_TOOLS` and schedules.
   The `python` tool itself keeps its current behaviour.
8. **Scope.** Owner = the person; `scope` personal or work as the skill is (§53.5); never copied across spaces
   by the system; an export zip carries the files, an import lands **off** with the digest shown (§184.2). A
   shared account or a service token cannot save one (as `save_skill`).
9. **Content hash, pin, kill switch, audit.** sha256 per file and a set digest stored with the approval; the
   run refuses a skill whose current digest differs from the approved one (a later text edit by the person
   re-opens approval). Disable = the existing per-skill switch; a global `SKILL_TOOLS=0`; a per-person run
   quota (default 100 runs/day). An audit row per save, change, run and refusal (who, turn, digest, exit
   code, ms), not the data. Signed provenance beyond the digest is **not** worth doing for a single-household
   install: the hub itself has no signatures yet (§42.12), and a local HMAC would prove nothing the approval
   row does not.

What the design deliberately does **not** allow: network from a saved tool (that is ERI Code full access, §83,
with its own gate), writes outside the sandbox, calling other tools from the code, auto-approval in any mode,
a tool changing itself in the same turn it runs.

## 4. Creation and reuse UX

**When ERI proposes.** Not on a rule of «N repetitions» by itself: the traces (§5) show repeated sequences are
mostly retries and fan-outs. The trigger is *a computation that worked in `python` on structured data* and
either the person asks («ricordati come si fa», «fallo sempre così») or the same *kind* of file/table is seen
a second time. The existing end-of-conversation review (§159.2) already reads tool names, so it can flag
«`python` ran ≥ 2 times over a CSV/extraction in ≥ 2 conversations» and propose; it never saves by itself. The
proposal is an `ask_user` card, and never comes from a turn with third-party taint.

**Naming and description.** The name is the task in 2–6 words, English slug; the description follows the
existing «Use when <trigger>. <what it does>. Input: <shape>.» and the gate refuses descriptions without a
trigger, as today. The router finds it the same way it finds skills (the learned block, the catalog,
`load_skill`).

**Editing, disabling, deleting.** The existing Studio → Skill page (versions, revert, undo, on/off, delete,
«nuova», stale) is the whole UI; a skill with `tool.py` gets a «Strumento» badge, the declared schema, the last
test result, the approved digest and a «Riesegui i test» button. Editing code = new version = new approval card.
**Import/export:** the skill zip (§159.4, §184.3); nothing new.

**Why a skill and not a registry.** Versions, undo, usage and stale counters, scope, the catalog, the cap, the
learned block, the file store, the export and the digest-pinned import all exist for skills. A second registry
would re-implement them and add a second place where the prefix could change.

## 5. Honest cost/benefit, measured

History of the running install (conversations of one household, read-only; tool names only). Two windows: all
history (from 2026-06-08, includes names of the previous harness) and since 2026-10-06 with current names only.
A pattern counts as **recurring** only if it appears in ≥ 3 turns, ≥ 2 conversations **and** ≥ 2 days (24 hits in
three debugging sessions are retries, not a recipe). «Removable» = at most one replacement per non-overlapping
span, (length − 1) calls saved: an upper bound, since arguments still have to be chosen.

| | all history | since 10-06, current names |
|---|---|---|
| assistant turns that used a tool | 267 of 891 | 204 |
| tool calls in those turns | 721 | 537 |
| turns with ≥ 2 distinct tools | 156 | 119 |
| recurring patterns (len 2–3) | 28 | 23 |
| turns that contain one | 99 | 87 |
| calls removable by collapsing them | 140 (19 %) | 121 (22 %) |
| **recurring spans made only of tools a network-less sandbox can replace** | **0** | **0** |

The recurring patterns: the media-library OpenAPI status chains (download status → torrent status → library),
`web_search → read_url` (17 turns, 8 conversations), `home_state → home_control`, a release lookup followed by its
download. All of them read a remote service or act on one. None is «extract and compute from a report in hand»,
which is the only thing the sandbox can run. The ones that *are* fan-outs of read-only calls with fixed
arguments (the media status triple) are better served by a **composite endpoint on the tool server** or by
router prefetch (a rule that calls the read-only chain before the first model step, as `prefetch` already does
for `ask_brain`), neither of which needs model-written code. Whether prefetch reaches OpenAPI/agent tools was
not verified here and must be checked before promising it.

The base primitive is unused: it is *offered* (the running container has `CODE_RUNNER_URL`, a non-empty runner
token file, no `PYTHON_TOOL=0`, and the module in its image), yet since it landed on 2026-11-05 there are 36
tool-using turns and **0** `python` calls in the history, **0** `save_skill` calls (the runner's own log does
not record requests, so there is no second count; «offered» is inferred from configuration, not from a probe); the skill store holds 5 skills, 1 learned. Document tools were used
in 1 turn in that period. The sample is small (one household, ~5 weeks of the current harness, 183
assistant messages since the launch), tool names only (no arguments, so retries and recipes cannot be told apart
perfectly), and the benchmark is mostly media and home chatter. It cannot prove the idea is useless; it does
prove that **the saving is not visible today** and that persistence would be built on a primitive nobody has
yet used.

Alternatives, by benefit for risk:

| Alternative | Captures | Risk | Verdict |
|---|---|---|---|
| Make `python` get used: eval set of «compute from this document», a hint in the router for documents/tables, check why it is not called | most of the *reasoning* saving (the formula is written per use, but correctly) | none | **do first** |
| Learned skill with a worked snippet **in the text** (§159 as is): the model copies it into `python` | the deliberation saving, no executable persistence | low: text under `wrap_untrusted`; the code still runs in the sandbox each time | **almost all the benefit** at the current risk class |
| Saved queries / parameterised templates (a table the person sees: name, arguments, fixed steps) for read-only fan-outs | the media/home chains | low-medium | better than model code for those; belongs to the tool servers |
| Composite endpoint or prefetch rule for fixed read-only chains | the 22 % upper bound, mostly | low | do where a chain is stable |
| **Promote a proven routine into `ericalc`** (the sandbox helper library: `payment`, `schedule` with prepayments, `remaining`, `check_total`, `table`) through an ERI Code PR | the numeric routines named as the payoff (loans, payslips, statements): real diff, CI tests, owner review, pinned by the image | low, and lower than a 60-line phone card | **best for numeric routines**; needs no new runtime path |
| Saved executable tool (this document) | deterministic, hash-pinned reuse for *numeric* routines (loan schedules, payslip checks, a recurring statement format) | medium-high (T1, T3) | only after the first row proves demand and `ericalc` promotion proves too slow |

The right comparison with the literature is honest in both directions. *Voyager* keeps a library of verified
JavaScript skills, and *LATM* splits a strong «tool maker» from a cheap «tool user»; both show the pattern works
where checking is cheap and a wrong skill costs little (a game, or benchmark tasks with unit tests). CREATOR
separates making the tool from using it. In ERI the maker would be the local 27B (or the Advisor / a paid model
through BYOK, which fits LATM's split: strong model writes once, local model calls it), but a bad tool here
returns a wrong *tax figure with authority*, and the author's own tests are the only check. That is the gap
none of the three papers has to close.

## 6. Phased plan

| Phase | What | Days | Gate to continue |
|---|---|---|---|
| 0 | Measure `python` adoption for 2–4 weeks: how often a document/table turn computes by hand; add 10 eval cases; fix the hint/router if it is not called. Log the taint flag (set, not enforced) | 1–2 | `python` used in ≥ 30 % of eligible turns, and ≥ 2 recurring *computation* recipes seen |
| 1 | **Recipe snippets in learned skills**: extend the `save_skill` guidance so a procedure may carry a worked code block; the model copies it into `python`. No new code path | 0.5 | none; ship |
| 2 | `python(skill_tool, args)` entrypoint mode (files read from the skill store, digest-checked, no free code), output wrapped untrusted, no approval *needed to run* an already approved tool | 2 | only with phase 3 |
| 3 | Save gate: taint flag enforced, `tests.json` runner, new approval kind with digest and ≤ 60-line card, «Strumento» badge in Studio, audit rows, `SKILL_TOOLS` switch, run quota | 4–5 | owner accepts the new rule that executable skills ask (reverses §159's «no confirmation» for files with code) |
| 4 | Proposal flow from the end-of-conversation review (`ask_user` card, never from a tainted turn) | 1–2 | phase 3 live and used |
| — | Total for 2+3+4 | **~8–9 days**, after phases 0–1 prove demand | |

**Risks.** T3 stays open however good the tests are; mitigated only by the footer, the cap of 20, the digest
pin and the human gate. Review fatigue on the card. Dependence on `TOOL_PACKS` is avoided on purpose (option B
needs no pack).

**Not worth doing.** A new tool registry or a per-tool declared schema in the prefix (§2). Network-capable saved
tools (that is ERI Code's regime, §83: write real code there). Signed provenance beyond the digest on a
single-household install. Auto-promotion, auto-approval, or running saved tools unattended. Collapsing the media
and web chains with model-written Python (no sandbox can do it). Importing other people's tools from the hub
before the hub itself has signatures.
