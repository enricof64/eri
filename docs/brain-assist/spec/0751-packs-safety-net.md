## 751. Tool packs safety net: a request that needs a tool never ends in «I have no tool» (2026-11-30, branch `feat/packs-safety-net`)

Hard requirement of the owner, 2026-11-30: with packs on (the owner, and Chiara on `locale-1`) a request that needs a tool
must never end with the model saying it has no tool. Packs were made for local models; a local model that does not call
`load_tools` was the one case §180 left to chance. This section closes the gaps with deterministic code, behind two
flags that default **on**.

### 751.1 Where the model could miss the tool today (analysis)

1. **Pack not preloaded** (router miss): the tier-1 triggers (§180.4) are deliberately narrow (they carry the negatives of
   the tests). A paraphrase («Si gela in cucina») preloads nothing; the pack is only in the system prompt's index.
2. **`load_tools` not called**: the model answers from the index without loading, or says «non ho lo strumento».
3. **Wrong pack name** in `load_tools` («calendar», «email», a tool name): answered «Unknown pack».
4. **`use_tool` with wrong arguments**: already answered with a corrective error (`argcheck`), the model retries; not changed.
5. **A tool called by an undeclared name**: a pack tool by its own name already runs (`_pack_call`); any other name got a bare
   «tool not available».
6. **A turn that ends with no call** while a pack was needed: nothing happened.

### 751.2 Contract

- **Router tier 2** (`TOOL_PACKS_GENEROUS`, default on; `off` = §180 only): besides the tier-1 words and rules, the router's
  groups map to packs (`tasks`/`calendar`→agenda, `home`/`camera`→home, `ops`→server, `files`→filing, …) and a looser word
  list per pack preloads it. Better one pack too many (0.3-2.2k tokens of text, once per conversation) than one too few.
- **Fallback** (`PACKS_FALLBACK`, default on; `off` = nothing below): in a turn with packs, when a step ends **with no tool
  call and either says a tool/ability is missing (`says_no_tool`, IT/EN, wide on purpose) or is empty**, the server loads the
  pack(s) the request needs (tier-2 match on the question and on what the model said it lacks; else every unloaded built-in
  pack; if all are loaded, a listing of what is callable), records it as a `load_tools` call and its result in the turn
  (so it persists and replays like the model's own), drops the refusal, and runs the step again. **Once per turn**, not
  charged to the step budget, trace key `packs_fallback: {loaded, why: refusal|empty}`.
- **The refusal is not shown**: while the net can still fire, the first 120 characters of a streamed answer are held back
  (about one second); a text that does not look like a refusal then streams as before, and a held text with no refusal is
  flushed at the end of the step.
- `load_tools` resolves a wrong pack name (`resolve_id`: tool name, prefix/substring, the pack's trigger words).
- A refused undeclared tool call is answered with how to reach packs and what is loaded.

### 751.3 Measures (synthetic, the bundled chat eval sets: 263 questions, 31 negatives, 20 router misses)

| | tier 1 | tier 2 |
|---|---|---|
| packs preloaded per question / ≈ tokens of pack text | 0.62 / 674 | 0.79 / 848 |
| on the 31 negatives | 0.03 / 21 | 0.19 / 107 |
| router-miss questions with some pack preloaded | 3 of 20 | 10 of 20 |

The other half of the misses is what the fallback is for. Tests (`test_packs_safety_net.py`): for agenda/tasks, mail, home,
documents and places a fake model that answers «non ho uno strumento…» then sees the pack and calls the tool (the old code ends
with the refusal: 22 of the new tests fail on it), core tools (web) after a refusal, one attempt only, flag off = old behaviour,
streaming over the WebSocket never shows the refusal, wrong pack names, the refusal detector with negatives.

### 751.4 Not verified / not done

- **No real model**: how often a local model refuses, and whether it then uses the tools it is shown, is unmeasured. The
  eval set `packs` (14 cases, each forbidding the «no tool» family) is ready for a run on `locale-1`/`eri-nothink` with
  `PACKS_FALLBACK` on and off, `TOOL_PACKS_GENEROUS` on and off, when the GPU is free.
- `server` and `code` packs are not exercised in the fallback tests (their tools are not registered in the test install);
  the detector and the pack choice are the same code. The phone's tools are never in a pack (covered by the `pill` set).
- The detector is regex: a refusal phrased in an unforeseen way is not caught (add to `_NOTOOL`); a legitimate «non posso
  accedere a…» costs one extra step with more tools in view.
- A model that answers with plain text asking the person to do it themselves is not caught.

### 751.5 Rollback

`PACKS_FALLBACK=off` and/or `TOOL_PACKS_GENEROUS=off`, restart brain-assist. Nothing is stored beyond the usual turn
history (the fallback's `load_tools` call looks like the model's own).
