## 167. Fast lane for everyday requests: measured first, fewer rounds, clearer data (2026-11-06, branch `feat/fast-lane`)

**Why.** The owner's everyday requests («ricordami il latte», «che tempo fa domani», «accendi la luce», «metti un timer», «cosa ho in calendario domani», «quanto ci metto a…») should answer in 2–5 s. The answer-quality eval (§162) gave p50 ~38–50 s overall, but that figure is dominated by document questions. The reasoning settings are the owner's choice (base model via `eri-nothink`, thinking on, level high) and are not changed here.

### 167.1 Measured, per phase

A second, server-only set of 22 everyday intents (7 categories: reminders/tasks, weather, home, timer, calendar, route, small talk) next to the owner's set (§162.2). The eval run now keeps, per case, where the time went (`assist/eval/runner.py`): `first_visible_ms` (first visible text streamed, what the person perceives), `phases` (router ms, prefetch ms, every tool with its ms and whether it was prefetched, the hidden reasoning ms of every step, first token per step) and the prefix fingerprint of each LLM step (prompt cache diagnosis).

Three runs of the set, before (main) and after (this branch), alternated in time on the same stack (side container, same image, eval policy: nothing recorded, row counts unchanged):

| where the time goes | measured |
|---|---|
| hidden reasoning | **the dominant cost**: 1.3–5 s per step for «grazie» or «che giorno è», 4–20 s for a light or a weather answer, up to 45 s once; it varies 2–4× for the same question from run to run |
| prompt cache | stable: the prefix (tools + system, ~14.6k tokens) is byte-identical across turns and 96–99% cached; misses only on the very first turn after idle (~15–18 s of prefill) and whenever thinking is switched on/off (the reasoning instruction is rendered at byte 0) |
| router + prefetch | 2–30 ms; weather 80–150 ms, calendar 560–720 ms, `agenda_brief` 2.2 s; the memory fast lane is skipped already when a specific intent is present |
| tool rounds | a write (timer, task, home) is two model steps; a home command was three (home_state → home_control → answer); «ricordami il latte» explored the task lists for 4–5 steps; «aggiungi il pane alla lista della spesa» is a consult of ERI Chef (7–27 s) |
| one bug | an all-day event that spans several days was listed with its start day only: «what do I have tomorrow» returned «Fri 6 Nov, all day, <trip>» for Saturday's range, and the model reasoned **27–45 s** on the contradiction |

### 167.2 Changes

- **Multi-day events say their span** (`_fmt_when`): «from venerdì 6 novembre to domenica 8 novembre (2026-11-06 → 2026-11-08, all day, 3 days)»; a timed event across midnight says where it ends. One-day events are unchanged.
- **Home commands read the devices before the model** (`router._prefetch`): a write verb plus a device word (lights, plugs, heating, TV, blinds… — not «casa» alone) prefetches `home_state` with the request as the query (read-only, ~400 characters), «tutte le luci» the light list. The model calls `home_control` at step 1: one round fewer. The read path (`only_on`) is unchanged.
- **The day overview is read whole**: «cosa ho da fare?», «che devo fare (oggi)?», «com'è la mia giornata?» prefetch `agenda_brief` and `task_list` together (the overview lists only the due tasks; with either alone the model always fetched the other).
- **`task_add.list`**: «only when the person names one; omitted = their default list (do not look the lists up first)» (the schema changes once, the prefix stays stable afterwards).

### 167.3 Before / after (3 runs each, seconds, whole turn)

| category (cases) | p50 before → after | p95 before → after | model steps |
|---|---|---|---|
| calendar (3) | 14.2 → 10.0 | 42.5 → 19.9 | 1 → 1 («domani»: 35–45 → 7–11) |
| reminders/tasks (4) | 21.0 → 18.9 | 31.4 → 36.0 | 2.3 → 1.8 |
| home (3) | 6.6 → 7.3 | 15.4 → 26.8 | 2.1 → 1.4 |
| weather (4) | 6.7 → 7.4 | 16.4 → 12.1 | 1 → 1 |
| timer (2) | 4.2 → 4.2 | 4.9 → 5.3 | 2 → 2 |
| route (2) | 6.4 → 5.7 | 8.6 → 9.8 | 2 → 2 |
| small talk (4) | 3.5 → 3.2 | 4.8 → 5.6 | 1 → 1 |
| all (22) | 6.5 → 7.1 | 31.7 → 25.4 | |

Outside the calendar fix and the removed rounds, the differences are within the run-to-run spread of the hidden reasoning (e.g. the same light command: 11, 20 and 32 s after; 12, 18 and 12 s before — the model deliberates which of four lights «la luce» means). The owner's set (§162): **23/28 as before** (documents 8/12, routing 6/7, server 4/4, agents 2/2, arithmetic 2/2, clarify 1/1), p50 38.1 → 37.6 s, p95 429 → 329 s. The two document cases that changed (one each way, plus two improvements) do not touch the changed code: their prefetch is identical on main and branch; document answers already varied 20–23/28 between runs of §162. `routing-presa` (switch off a named plug) now answers in one step «è già spenta» from the prefetched state instead of asking: it still fails its `home_control` expectation (the owner decides whether an already-off device must be commanded anyway).

### 167.4 What would make them instant — owner's decision, not done

The same 22 cases with thinking off for the turn (same model, `thinking: false`, cases only): **p50 6.5 → 2.5 s, p95 31.7 → 10.6 s**, weather 1.5 s, calendar 2.6 s, home 3.3 s, small talk 1.0 s, 22/22 on the tool checks. A «fast lane» that turns thinking off only for the intents the router recognises (weather, timer, home, calendar, route, small talk) would get there, but it changes the reasoning setting and the prompt prefix (the reasoning instruction is at byte 0: both variants must stay cached, which the two slots + host cache allow). Also open: a built-in shopping-list tool (the `/v1/tasks/shopping` proxy already exists) would avoid the ERI Chef consult (7–27 s) for «aggiungi X alla lista della spesa»; a short cache of calendar reads would save ~0.6 s on repeated questions only.

**Tests.** `test_router.py` (a light/plug command prefetches the matching devices, «tutte le luci» the light list, «casa» alone prefetches nothing, the day overview prefetches `agenda_brief` + `task_list` and a write never does), `test_dates.py` (multi-day all-day span, one-day unchanged, timed event over midnight), `test_eval.py` (an eval turn still reaches no Home Assistant *write*; the read-only prefetch may read the states), personal goldens regenerated for the `task_add` schema text.

