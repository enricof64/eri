# Voice turns: speculative prefetch during the utterance, and spoken fillers

Status: design, research only (2026-11-15). Nothing in production code, config or services was changed; no test traffic
was sent. Builds on SPEC §91 (live partials), §161 (real-time voice), §167 (fast lane), §41 (earcons), §180.8 (telemetry).

Question from an outside review: *brain-assist transcribes while the person speaks (`transcribe_partial`) and warms the
KV cache when the socket opens (`prewarm`), but the real tool launch (`fast_lane`, `prefetch`) starts only after the
person finishes. Run `route()` on the partials, launch idempotent read-only tools early, and add «mmh, controllo…»
fillers to mask the local model's time-to-first-token.*

**Short answer.** The first half of the premise is right, but the gain is small and mostly already taken by SPEC §161:
the tools that are prefetched cost 50–160 ms (a few are 0.6–2.2 s but rare), the early transcript already lands
~30 ms before `audio_end` (§161.1), and the dominant costs (LLM first token ≈ 0.4–1.0 s, first TTS piece ≈ 0.1–0.6 s) are not
touched by prefetching. A pre-recorded cue in a voice the owner chose already exists (§41, §161.4); what is missing is gating it by the router's
predicted wait and making it truthful and fadeable. That is worth doing only on the minority of turns that need a tool round (≥ 2.5 s). The two cheap things to do first are instrumentation and a no-side-effect shadow
run of `route()` on partials, which tells us the hit rate with real data before any speculation exists.

---

## 1. The voice turn today, measured

### 1.1 Timeline (code reading)

```
phone: speech ends ── VAD silence ──────────────► audio_end            (client side, not logged)
        │ 160 ms: audio_pause ─► server: early STT (whisper-gpu) ─► `endpoint` hint
        │                                                   (complete → phone closes at 416 ms; unfinished → 960 ms)
server: audio_end ─► take_early() ─► final transcript (STT wait ≈ 0 if only silence followed)
        ─► run_text_turn ─► start_turn:
              route()                       regex, pure                        3–15 ms
              prefetch tools + fast_lane    awaited with asyncio.gather,        1–3 ms none / 50–220 ms typical
                                            BEFORE the first LLM call           (calendar 0.6–0.7 s, agenda_brief 2.2 s)
              system prompt, history, user message ({ctx, brain blocks, text})
              llm.chat step 1 (admission `LLM_MAX_CONCURRENT=2`) ─► first token  434–1055 ms warm
        ─► Speaker.feed: first piece cut at ≤ 44 chars ─► TTS (xtts) ─► first PCM byte   120–600 ms
        ─► phone AudioTrack/Bluetooth latency (not logged)
```

Facts from the code that matter for the design:

- `ws.py` `audio_start` starts `LivePartials` (SPEC §91: a fresh Whisper transcription of the growing audio every
  `STT_PARTIALS_MS`=1000 ms, first at 0.8 s, min 0.5 s of new audio, 20 s windows; one at a time, never queued).
  `audio_pause` stops them and runs `start_early` (SPEC §161.1); `audio_resume` restarts them.
- `Conn.prewarm` (opened with the WebSocket) calls `orchestrator.prewarm`: system prompt + tools + user text `ciao`,
  `max_tokens=1`. It warms **only tools+system**, not the conversation history nor the per-turn context block.
- `start_turn` (orchestrator.py, ~L831–893): if `r.brain_intent` and prefetch is on, `start_speculative_ask(ctx, text)`
  launches the full `/v1/ask` **in parallel with the first LLM call** (only when no more specific group matches), and
  `fast_lane` (memories only, 0.8 s cap) is awaited before the call. `r.prefetch` (from `router._prefetch`: `task_list`,
  `agenda_brief`, `home_state`, `calendar_list`, `weather`) is run with `asyncio.gather` and injected as
  `[Already read (tool): …]` blocks **in the user message** (`brain_block`), never in the system prompt or tool block.
- The LLM call waits for every prefetch tool, so prefetch ms are on the critical path.
- Cancellation: a new `audio_start` calls `cancel_turn()` (the turn task, the speaker); a speculative ask is cancelled in
  `_keep_background`.

### 1.2 Numbers

Sources: SPEC §161 (paired runs 2026-11-05, real stack, synthetic test audio), SPEC §167, the eval runs under
`data/eval/runs` (2026-11-08, pill set, 26 cases, server-only phases), and the 88 stored `meta.trace` records of the
history database (numbers only; no text, no conversation was opened). All times in ms.

| step | measured | source |
|---|---|---|
| phone VAD end silence | 416 (reads finished) / 640 (default) / 960 (unfinished) | §161 |
| STT after `audio_end` | 0 (early at the pause: 210–230) | §161 |
| `route()` | 3–15 | eval phases |
| prefetch phase, nothing to prefetch | 1–3 | eval phases |
| prefetch, `weather` | p50 73, max 159 (n=6) | stored traces |
| prefetch, `home_state` | p50 68, max 98 (n=6, prefetched) | stored traces |
| prefetch, `calendar_list` / `agenda_brief` | 560–720 / 2200 | §167 |
| memory `fast_lane` | ~50, cap 800 | code comment, §167 |
| LLM step 1 first token, warm, voice | 434, 436, 523, 574, 575, 811, 931, 1055 (median 575) | stored traces, 9 `assist/voice` turns, 8–14 Nov |
| same, cold (first turn after idle) | 10 033 | same |
| prompt tokens / cached, voice step 1 | ≈ 6 300 / 6 144 (98%); the uncached ≈ 140 tokens | same |
| first TTS piece → first byte | 120–600 | §161 |
| **end of speech → first voice byte** | **1237–2043, median 1846** (was 2542 before §161) | §161 |
| whole turn, single step, voice, text-only answer | 0.9–1.4 s (LLM time) | traces |
| whole turn with one tool (timer, camera privacy) | 2.1–5.0 s | traces |
| cold-path home command (home_state→home_control) | 11.7 s (the first step was cold) | traces |

Router-level prefetch frequency in the stored traces: 12 of 88 traces carry at least one prefetch call (6 `weather` and 6 `home_state` calls),
none a calendar one; in the 9 voice traces, 1. Use **≈ 14% of turns, mostly the cheap tools** as the working figure.

### 1.3 What is NOT measurable today

- **The user-perceived latency.** `Speaker.first_audio_ms` and the `done.timings` (`stt`, `stt_early`, `route`,
  `prefetch`, `llm_first_token`, `tts_first_audio`) are sent to the phone in the `done` message but only `total`,
  `llm_total` and `steps` are stored in `messages.meta.timings`. The log is quiet (a 72-hour `docker logs` is a handful
  of lines). The numbers in §161 come from a synthetic harness, not from daily use.
- Phone-side VAD close, network, AudioTrack/Bluetooth output delay: never reported to the server.
- Voice volume: 9 traced voice turns in the history since the 8 Nov build (119 assistant messages on the `assist` channel
  since October, text and voice). Any statistics on real voice use are thin; this limits what an A/B can prove (§5.4).
- How stable the partials are and how often `route(partial)` equals `route(final)`: nothing records it.
- Whether the engine really reuses a partially matching prompt on the hybrid model (see §3.6): untested.

### 1.4 Instrumentation to add first (no behaviour change)

1. Persist per voice turn in `meta.trace`: `stt`, `stt_early`, `endpoint_hint`, `route`, `prefetch` (per tool ms),
   `first_piece_ms`, `tts_first_audio`, `llm_first_token` (already per step), speculative hit/miss. Numbers only.
2. A client message `first_audio {turn_id, speech_end_to_first_sample_ms}` (phone measures with its own clock from the
   VAD close to the AudioTrack's first write; feature-flagged in `ready.features`, like `played`). It gives the real
   number the owner perceives.
3. **Shadow mode on partials**: at every partial, compute `route(partial)` and a stability score and record only booleans
   and counts: `(partial_index, audio_ms, stable_words, route_tools_equal_to_final, args_equal_to_final, lead_ms)`.
   Nothing is launched, no text is stored. Two weeks of use answer §3's hit-rate question with real data at zero risk.

---

## 2. What already exists, what is new

| Proposed | Status | Where |
|---|---|---|
| Transcribe while the person speaks | **Exists** (display only: partials never feed the model) | §91, `live_stt.py`, `ws.start_partials` |
| Warm the KV cache when the socket opens | **Exists**, partially: tools+system only | `orchestrator.prewarm`, `ws.py` L698 |
| Early final transcript at the first pause + end-of-utterance hint | **Exists**, saves the STT wait (210–270 → 0 ms) and 224–544 ms of VAD silence | §161.1 |
| Speculative `/v1/ask` running beside the first LLM call | **Exists** (`start_speculative_ask`), but it starts at `start_turn`, after the final text | brain_tools.py L123 |
| Read-only prefetch of weather/home/calendar/tasks before the model | **Exists**, in `router._prefetch`, after the final text | §167 |
| Start the LLM turn on the early transcript | **Considered and rejected in §161.1**: with the hint the turn closes ~30 ms later, so the gain was ~30 ms against the risk of tools run for an unfinished sentence | §161.1 «Not done» |
| Spoken filler | **Partly exists**: the earcon pack is operator-supplied audio that "can be personal — a cloned voice", its entries can carry a spoken `text`, and the `ack` cue plays when a `status` arrives or after 1.5 s of nothing. **New**: gating by the router's predicted wait (tool turns only), clips tied truthfully to the action, fading when the answer's first audio arrives, the THINKING-orb rule, clip choice by language | §41.1, §161.4 `EarconPolicy` |
| `route()` on partial transcripts mid-utterance, early launch of read-only tools, memoised for the real turn | **New** | this document |
| Turn-level prewarm at `audio_start` (history + context block, not only tools+system) | **New** | §3.6 |
| Shadow-mode measurement of partial stability | **New** | §1.4 |

So the reviewer's claim is accurate on the one point that matters: nothing acts on a partial. But the *time budget* that
speculation could recover is already mostly spent by §161, which the review did not know about.

---

## 3. Design: early speculation

### 3.1 Principle: memoise the execution, never the decision

The final turn must be built exactly as today, from the **final** transcript's `route()`. A speculative run is only a
memo for the execution of one tool call:

```
SpecCache[(user, tool, canonical_args)] = Task          # TTL 20 s, max 3 entries per connection
...
start_turn:  for (name, args) in r.prefetch:            # from the FINAL text
                task = SpecCache.pop((user, name, canon(args))) or start now
```

- The answer therefore can never depend on a stale partial: if the final route asks for different args (the person
  corrected themselves, the city came last, «domani» vs «dopodomani»), the speculative result is simply not consumed and
  is dropped. A miss costs only the wasted call.
- The result is injected exactly where prefetch results are today: in the user message after history, so
  **the prompt prefix is untouched**. The hard-won rule from the notes holds (`prefix_fp` = tools + system + history;
  `cached_tokens` ≈ 98% only because those three never change between turns; the reasoning mode, not the per-turn
  blocks, is what invalidates byte 0). A speculative result adds bytes only after the history, so it can change at most
  the 140-token tail that is re-prefilled anyway.
- Never add a block to the prompt because of a partial. If the final route does not ask for the tool, nothing is injected.

### 3.2 When to trigger

Partials are fresh re-transcriptions from scratch, so words can flip. Launch only when all of these hold:

1. The same `(tool, canonical_args)` came out of `route()` on **two consecutive partials** (stability, ≈ 1 s apart),
   and every word the rule matched sits in the part that was identical in both (the *stable prefix*).
2. The args are *determined*: the router's args depend on later words for most tools (calendar's range follows
   «domani»/«settimana», weather's `{}` vs `{location}` depends on whether a city comes last, `only_on` on «accese»).
   A rule with a free argument may speculate only on a *superset call* whose result the final call can reuse; otherwise
   skip. In practice this leaves `home_state` for «luci accese» style phrases, `task_list`, `agenda_brief` + `task_list`
   («cosa ho da fare»), and the memory `fast_lane`.
3. At least 3 words and ≥ 1.5 s of audio, so that a «ehm» or a cough never launches anything.
4. Not within 300 ms of `audio_pause` (the early transcript is about to answer anyway; use it as the trigger instead:
   it is the same code path as the final and has an `endpoint` hint).
5. At most 2 speculative launches per turn; none if the connection is in car mode or an approval is pending.
6. Word-level confidence: the current `transcribe_partial` asks for `response_format=json` (no logprobs). Segment
   `avg_logprob` exists in `verbose_json`; whether the local STT server returns it, and what it costs, is **to verify**.
   It is an optional extra gate, not required for v1: the two-consecutive-partials rule already filters most flips.

### 3.3 Which tools are safe

Allow-list, enforced by the speculation layer itself (a tool must be listed, not merely not excluded):

| Tool | Cost | Verdict |
|---|---|---|
| `home_state` | 46–68 ms, local HA read | allowed |
| `task_list` | local | allowed |
| `agenda_brief`, `calendar_list` | 0.6–2.2 s, goes to CalDAV (the CalDAV backend has rate-limited before) | allowed, rate-limited to 1 per 20 s; this is the only place where speculation buys > 300 ms |
| `weather` | 73–159 ms, external API | allowed only with an explicit city or in the home default; a place name taken from partials of a TV in the room goes out to a third party: acceptable (a city name) but logged as a count |
| memory `fast_lane` | ~50 ms, one embedding call (bge-m3 through LiteLLM/llama-swap) + pgvector | allowed, but the query is the partial text; it stays inside the LAN; wasted embeds can wake bge-m3 on the GPU and compete with the LLM, see §3.5 |
| `start_speculative_ask` (full `/v1/ask`, rerank on CPU) | seconds of CPU | **not speculated early**; it already runs beside the LLM call |
| `web_search`, `read_url`, `consult_agent`, `deep_research`, mail, camera, anything with a side effect, any MCP/OpenAPI tool | | **never** (cost, privacy, or not idempotent) |
| write tools (`home_control`, `timer`, `task_add`, `remember`) | | **never**, also not «preparing» them |

### 3.4 Cancelling and discarding

- `audio_resume`, the arrival of new words that change the stable route, `cancel`, socket close and the next
  `audio_start` all call `SpecCache.drop(conn)`: running tasks are `cancel()`ed; finished ones are dropped.
- Unconsumed results expire after 20 s. They are never reused across turns, users or sessions (the key includes the
  user and a turn id), and never persisted: RAM only.
- A consumed result is marked `prefetch: true, speculative: true` in `timings.tools`, so the trace and the eval
  runner (`runner.py` counts prefetched tools) see it like any prefetch, plus the hit.
- Failure of a speculative task is invisible: `start_turn` re-runs the call as it does today.

### 3.5 Cost on shared resources

- **LLM lanes.** The tool calls do not touch the GPU. They add no request to `llm.py` admission (`LLM_MAX_CONCURRENT=2`,
  one background slot). Only the memory fast lane indirectly does through bge-m3 (30 s TTL on the GPU, CPU copy as
  fallback); cap speculative fast-lane runs at 1 per turn and skip it while `llm.interactive_busy()`.
- **External services.** The CalDAV backend is the sensitive one (it has rate-limited before), hence the 1-per-20 s limit and the choice
  of triggering on `agenda_brief`-type phrases only after the stable-prefix rule. Weather: negligible.
- **CPU.** `route()` is 3–15 ms, at most once per partial.

### 3.6 Better lever than prefetch: can a turn-level prewarm skip the checkpoint restore? (hypothesis, to measure)

On a typical voice step 1, ≈ 6 150 of 6 290 prompt tokens are cached; ≈ 140 are not (per-turn context block, voice note,
transcript, plus a remainder below the cache block size: cached counts move in steps of 128). The first token then costs
0.43–1.06 s warm, and SPEC §161.6 measured 354–378 ms of *prompt time* for 14–45 new tokens, of which the dominant part
is a **fixed cost**: the hybrid model restores a state checkpoint (`cache_source: checkpoint`). The cost is therefore
mostly not per-token (140 tokens at the quoted ~25 ms/token would be 3.5 s, which is not what is observed), so shaving
tokens off the tail gains little; the transcript is always new, so every turn pays the restore unless the engine can
continue from a live state left by a previous request.

Today `prewarm` covers tools+system only. The single question for P3: **does a prewarm at `audio_start` that ends at the
context block (same history and context block as the real turn, `max_tokens=1`) let the real turn skip the checkpoint
restore?** Upper bound: ≲ the restore cost (~0.36 s) if it is skipped, ≈ 0 otherwise. It is unmeasured because:

- recurrent state cannot be truncated like a KV cache; the next request may force a restore regardless
  (slot behaviour of the engine was not tested; this needs the side-container method of §161/§167, never production);
- it occupies an interactive lane for ~0.3–1 s while the person speaks (`LLM_MAX_CONCURRENT=2` is shared with the
  tail of the previous answer and other consumers);
- on a *miss* (history changed, summary condensed) it is pure waste, invisible without the trace field of §1.4.

### 3.7 Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Person corrects themselves («accendi… no, spegni») | speculative args differ | memo not consumed; reads only, no writes |
| Noise, TV, another speaker | partial contains routable words | min 3 words / 1.5 s / two consecutive stable partials; the existing evidence gates of §174 apply to the final |
| Wrong route | wasted call | miss counter; the decision rule below disables the feature when the hit rate is low |
| Partials lag (GPU busy: partials are skipped, never queued) | no early trigger | none needed; falls back to today's path |
| A tool is slower than the LLM would have been | none: the call is awaited exactly like today | |
| Stale snapshot (calendar changed in 20 s) | answer shows data ≤ 20 s old | TTL 20 s; a person speaks and asks within the same turn, so the window is the utterance itself |
| Privacy: partial text of bystanders reaching a service | memory search stays on the LAN; weather gets a city only | allow-list, no text stored, only counters |

### 3.8 Expected gain, defensible estimate

Let `lead` = time between the trigger and the moment today's `start_turn` begins its prefetch. A speculative hit saves
`min(prefetch_ms, lead)`.

- `lead` at a partial: the person's remaining words (0.5–3 s for the phrases that matter) minus partial staleness
  (≈ interval/2 + STT ≈ 0.5–0.8 s) → typically **0.3–2 s**, but ≈ 0 for a trigger word at the very end of the sentence
  (most Italian rules: «…accese», «…domani», «…a Parigi»). The early transcript at the pause (§161) already provides
  the end-of-sentence case (~30 ms, §161.1).
- Saving per hit: `home_state`/`weather`/`fast_lane` 50–160 ms (all of it); `calendar_list` 0.4–0.7 s; `agenda_brief`
  0.4–1.5 s of its 2.2 s.
- Hit rate: unknown (no data). For the estimate assume 30–60% of prefetchable turns, because args that depend on
  late words are excluded by design.
- Frequency: ≈ 14% of turns have a prefetch, almost all cheap tools.

Mean gain per voice turn ≈ 0.14 × (0.3–0.6) × (100–150 ms) ≈ **4–13 ms** for the current mix; **per affected turn**
≈ 50–160 ms for cheap tools and 0.4–1.5 s for calendar/agenda turns. Against a median of 1 846 ms to first voice that is
< 1% overall and ≤ 8% on the turns where it works. Do not build early speculation for the cheap tools.

**Decision rule (is it worth it?).** Build the speculative memo for tool *T* only if, on two weeks of shadow data (§1.4):
`P(T prefetched) × P(args_equal_to_final on the stable partial) × min(median ms(T), median lead) ≥ 150 ms`
(≈ 8% of the median), **and** miss waste on external services ≤ 1 extra call per 5 turns. With the current mix the rule is
expected to fail for every tool but possibly `agenda_brief`/`calendar_list`; the right outcome may be «no code».

### 3.9 Cheaper alternative for the calendar

The calendar/agenda calls take their args from the *default window* (today..+2 days; «domani»/«settimana» are the
exceptions). A **read cache warmed at WebSocket hello** (same moment as `prewarm`, TTL 60 s, owner scope) serves the
default window with no partial involved, no speculation, no stale-partial problem: the pill opens ≥ 2 s before the
question ends. Same saving (0.6–2.2 s) on those turns, one call per session open, and it uses the same memo structure.
Prefer this to partial-driven calendar speculation.

---

## 4. Fillers

### 4.1 What the literature supports (cited narrowly)

- Human turn-taking gaps are short and silence is avoided across languages: Stivers et al. 2009, PNAS 106(26),
  [doi:10.1073/pnas.0903616106](https://pubmed.ncbi.nlm.nih.gov/19553212/) (10 languages; clear evidence of minimising
  silence between turns and of cross-language mean gaps within a range of about 250 ms). The widely quoted
  «≈ 200 ms» median is not verified here.
- Shiwa, Kanda, Ishiguro, Imai, Hagita 2009, Int. J. Social Robotics 1:141–155, «How Quickly Should a Communication
  Robot Respond? Delaying Strategies and Habituation Effects»: impressions of a robot did not change up to about 1 s of
  response time, were best around 1 s, and the authors suggest answering within about 2 s; a *conversational filler*
  (a behaviour signalling the robot will answer) moderated the bad impression of a long delay. Lab study, a robot, Japanese
  speakers: the effect size does not transfer one-to-one.
- Maslych et al., CUI 2025 (as listed by the search; [arXiv 2507.22352](https://arxiv.org/html/2507.22352v1)), LLM-driven virtual agents: delays
  hurt perceived response time and tolerance dropped past about 4 s; natural fillers (voice and gesture) helped,
  an artificial processing icon did not significantly.
- «Making Time Fly: Using Fillers to Improve Perceived Latency in Crowd-Powered Conversational Systems» (HCOMP,
  [AAAI page](https://ojs.aaai.org/index.php/HCOMP/article/view/18935); authors and year not verified here): a search
  summary reports that for shorter delays fillers made time seem shorter.
- A 2023 Springer article on robot fillers (doi 10.1007/s12369-023-01068-z; page not accessible, type, title and authors
  not verified) is reported by a search summary to rate fillers higher on perceived speediness and humanness: treat as
  unverified.
- A Utrecht master's thesis on child-robot interaction reports positive effects; it is a thesis, not a peer-reviewed
  result. A vendor's «up to 40% shorter perceived wait» claim was not traced to a source: ignored.

Honest summary: fillers reduce the *perceived* cost of a delay, mostly in studies of 2–5 s waits; none shows they
shorten the delay, and the evidence is lab studies with robots and virtual agents, not a phone assistant. No source
tested the owner's language and voice.

### 4.2 When a filler helps and when it annoys

Our median is already 1.85 s to first voice, the 1–2 s zone where the lab results show no or small gains, and the
answer's first words are the best filler there. A spoken filler also *costs*: it speaks for 0.5–0.9 s, so the real
answer waits for it or cuts it, and it can collide with the real answer's first word.

Use a filler only when **predicted remaining wait ≥ 2 s**, which the router knows in advance, because the turn needs a
tool round:

| Turn type | Typical time to first voice | Filler? |
|---|---|---|
| small talk, single step | 1.2–1.9 s | **no** (the answer is as fast as a filler) |
| home / weather prefetched, 1 step | 1.5–2.2 s | no |
| timer, camera privacy (2–3 steps) | 2.1–5.0 s | yes, after ~1.2 s |
| calendar/agenda, tasks with a model round | 2–4 s | yes |
| `web_search`, `camera_look` | 1–5 s | yes (they emit a `status` already) |
| `consult_agent`, deep research (minutes) | ≫ 10 s | not a filler: a spoken «I'll tell you when it's ready» and background mode (exists) |
| cold model (first turn after idle, ≈ 10 s) | rare | an honest «un attimo» is right but the cold start is the real fix |

Never when the answer is ≤ N ms away: N = 1 200 ms from the speech end for the *trigger*, i.e. the filler starts only if
no first piece has reached the TTS by then; never twice in 3 turns; never the same clip twice in a row.

### 4.3 Production and playback

- **Pre-rendered clips, not synthesised on demand**: the TTS costs 120–600 ms per piece, which is itself the delay we
  want to hide. Render once at deploy, with the same TTS and voice as the answers (a different voice for «mmh» and the
  answer is jarring), as 8–12 clips of 0.4–0.9 s, in two or three groups by turn type: neutral («mhm», «vediamo»),
  action-linked and **truthful** («guardo il calendario», «controllo la casa», «cerco in rete») chosen from the router's
  group, never a promise the turn will not keep (a filler about the calendar before an answer about a timer is a lie).
- **Language-aware**: one set per language the person uses; the clip's language follows the turn's detected language,
  not the UI.
- **Delivery**: same channel as earcons (`EARCONS_DIR` manifest with a new event `filler`, per-group, with `text` for
  echo removal, §41.5), so the phone, the `enabled` preference per person, Do-Not-Disturb silencing (§41.6) and the
  never-two-in-a-row logic already exist. The server decides **whether** (it knows the route and the model state), the
  phone plays the file it already has: zero network latency and no TTS call.
- **Interrupt**: the real answer's first audio has priority. The phone fades the clip within 80 ms when the first
  answer sample arrives; clips are short so a cut mid-word is rare, and each clip ends on a vowel/breath so a cut is
  tolerable. Never queue the answer behind the filler.
- **Orb**: THINKING mode stays on during and after the filler; the filler does not switch it to SPEAKING (no
  barge-in gate flip), otherwise the person sees «ERI is speaking» then «thinking» again.
- **Echo and barge-in**: the filler plays through the same communication-mode path as answers, so the platform AEC
  applies; `strip_cue_echo` (§41.5) covers the case where the mic picks it up. A barge-in over a filler is a normal
  `audio_start`: cancels the turn; the filler needs no `played` bookkeeping and is not written into the history
  (it is not part of the answer).
- Existing alternative that costs nothing: the ack earcon (the person's own pack) already plays at 1.5 s; lowering
  `ackAfterMs` for turns the router marks as tool turns achieves most of the benefit of a filler with no new words.
  Try that first.

### 4.4 Evaluating

- Metrics per turn: first-audio time (needs §1.4 item 2), barge-in during the first 2 s after the filler,
  «Non va» flags (§152) and thumbs (`chat_feedback`), repeated-question rate («ERI?» within 5 s), turns abandoned
  (cancel before `done`).
- Assignment: a deterministic hash of `turn_id` (not alternating days, which confounds with what is asked on a given
  day), filler on/off in the `meta.trace` (`filler: group|null`).
- Sample size is the problem: tool-needing voice turns are a small fraction of a handful of voice turns per day. A
  statistically meaningful A/B (say 100 turns per arm) would take months. Realistic plan: the eval machinery (§162)
  checks that nothing regresses (answer quality, tool checks, pollution scan); the owner runs a 2-week trial with a
  one-tap «filler: good/annoying» in the feedback sheet, and the objective latency metrics are reported as secondary.
  State this up front: the decision will be qualitative.

---

## 5. Plan

| Phase | What | Effort | Gate |
|---|---|---|---|
| P0 | Instrumentation: persist voice timings in the trace; `first_audio` client message (feature flag); shadow-mode counters on partials (§1.4) | 2 d server + 1 d phone/app release | none; no behaviour change |
| P1 | Two weeks of data; analysis against the §3.8 rule | 0.5 d | the rule |
| P2a | Read cache warmed at WebSocket hello for the calendar/agenda default window (§3.9) | 1.5 d | only if agenda/calendar turns ≥ 5% of voice turns |
| P2b | Speculative memo on stable partials, allow-list of §3.3 | 3 d | only if P1 passes the rule for a tool |
| P3 | Turn-level prewarm experiment on a side container (§3.6): token counts, cached_tokens before/after, 20 paired runs | 1.5 d | keep if ≥ 100 ms median and no lane starvation |
| P4 | `ackAfterMs` shorter for tool turns (existing mechanism), then pre-rendered fillers (render clips, `filler` event, orb rule, trace field, feedback button) | 0.5 d + 3 d | owner's 2-week trial |

Total if everything passes: ≈ 12 days; likely, after the gates: P0 + P1 + P3 + the ack tweak ≈ 5 days.

### 5.1 Risks

- Spending three days on a < 10 ms/turn average gain (P2b) is the main risk: hence the gates.
- A prewarm request that evicts the cache of the previous answer's slot or delays a real turn at `LLM_MAX_CONCURRENT=2`.
- Fillers that sound robotic after the third week (habituation was the point of the second experiment in Shiwa et al.;
  this study's habituation result was not retrievable here).
- Phone-side changes need an APK release; everything else is server-side and flag-gated.

### 5.2 Not worth doing

- Starting the LLM turn (or step 1 generation) on a partial: rejected in §161.1, still right; model steps are not
  idempotent in effect and burn a lane.
- Any speculation of write tools, web, mail, agents, camera, deep research.
- A streaming on-device Italian recognizer just for earlier partials: no official sherpa-onnx Italian streaming model
  (§91.1); the gain is the same ~1 s staleness we gate on anyway.
- Fillers on turns that answer in < 2 s, and verbal fillers that promise an action the turn will not take.
- Speculative prefill with the partial's text as the user message (hybrid model, checkpoint restore: a wrong guess
  costs a re-prefill from the last checkpoint). Test only the history/context prewarm of §3.6.
- Larger levers, listed for context and out of this area: LLM first token (0.43–1.06 s warm, engine side), xtts
  streaming of the first piece (§161.6 projects another 150–400 ms), and removing round trips (§167).
