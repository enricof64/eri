# Live Brain View - design

Status: proposal (research only, no production code touched). Date: 2026-11-15.
Scope: a view in the dashboard that shows, while the person talks to ERI from
the phone or a computer, which memories, tool packs, tools and sub-agents the
turn touches, as it happens. A standalone synthetic mock is in
`docs/design/assets/live-brain-mock.html` (screenshot: `live-brain-mock.png`).

## 0. Summary

- Most of the raw material exists. Tool calls, sub-agent steps and voice
  events already stream to clients; per-step cache numbers exist but only in a
  server-side trace. **Memory fast-lane hits and the router's pack preload are
  not emitted anywhere live today.**
- Graph nodes are **entity names** (`id == label == "Alex"`), not memory ids.
  So "send ids, not content" is not a privacy measure on its own: a node id is
  already a person's name. The design therefore sends **memory ids and opaque
  node keys**, and resolves names only inside the authenticated owner browser.
- Transport: a new **SSE endpoint served by brain-assist** (`/v1/brain/live`),
  authorized exactly like the chat, fed by a non-blocking per-person bus that
  costs one dict lookup per event when nobody watches.
- Rendering: do not rewrite `grafo.js`. Add a pointer-events-none **canvas
  overlay** on the existing SVG graph that shares the d3 zoom transform.
- Demo: hand-authored deterministic script on a synthetic graph. Real
  recorded streams are never replayed or committed.
- Effort: phase 1 (demo-able) about 6 days, whole plan about 15.5 days.

## 1. Telemetry that exists today

| Signal | Where | Live to clients today? |
|---|---|---|
| Step timeline: `reasoning`, `tool` (name, args summary, status running/ok/error, ms, result count), interim `text`, `loop_detected` | `steps.py` `StepLog` (SPEC §23); `{"type":"step","turn_id","step"}`; `TurnRun.emit` keeps the latest version per step id for replay on attach | **Yes** (WebSocket) |
| `consult_agent` | `agents/consult.py`: the tool step carries `agent` and `sub` (that agent's own tool steps, max 12) (SPEC §117) | **Yes**, as an updated step |
| Voice state | `ws.py`: `transcript` (partials, SPEC §91), `endpoint`, `audio_start`, `audio_end`, `status` | **Yes** |
| Turn end + totals | `ws.py` `done` event carries `timings` (the whole dict, ~line 562) | **Yes, at the end only** |
| Per-LLM-step trace | `orchestrator.py` ~1750: `timings["llm"][]` with `ms`, `first_token_ms`, `prompt_tokens`, `completion_tokens`, `prefix_fp` (sha1 prefixes of tools / system / history), `cached_tokens` (only if the backend returns `prompt_tokens_details`) | In `done.timings`, end of turn, engineer-shaped |
| Tool log | `toollog.py`: one INFO line per call (`tool`, `source`, summarized args, `results`, `ms`, `ok`) and the entry appended to `timings.tools`; args are summarized, never copied (secrets, blobs, message bodies omitted) | Log + `done.timings` |
| Memory fast lane | `tools/brain_tools.py` `fast_lane()` (~50 ms, memories only, fan-out over every personal user of the scope); prefetch results land in `timings["tools"]` with `prefetch: true` | **No** |
| Pack preload | `tools/packs.py` (SPEC §180); `timings["tool_packs"]`, `pack_profile`, `packs` (the dict model loads also land in), `tools_tokens`, `tools_offered` | **No** for the router preload; a model-initiated `load_tools` is only a normal tool step |
| Semantic graph | mem0-api `GET /v1/graph/snapshot?user_id=` (per-user JSON on disk, rebuilt nightly): `nodes[{id,label,type,count,cluster,community}]`, `links`, `hash`. Cache table `mem_graph_cache(memory_id, entities, relations)` maps **memory -> entities**. | n/a (snapshot) |
| Egress activity (precedent) | `code-runner/code_runner/activity.py` (SPEC §90): per-session `Tracker`, version counter + `asyncio.Condition`, long poll `GET /activity/{sid}?after=<v>&wait=25`; counters coalesced to 1/s; "nothing here carries prompt text or answers: counts and timings only", one bounded, in-memory, never-stored exception (SPEC §195 headlines) | Yes (ERI Code) |
| Cross-device precedent | `turns.py`: `viewers(user_id, conversation_id)`, `announce()` (SPEC §153.1), `watching(run)` filters on `spaces.person(p) == run.person` so another work-space member never counts | Yes, per conversation |

Caveats found while reading:

1. **`cached_tokens` may be absent.** It is set only when the backend returns
   `prompt_tokens_details`. Whether the local llama-swap path returns it in
   production was not verified here (no test traffic allowed). Phase 0 must
   check one real `done.timings` before the indicator is promised. If it is
   absent, the indicator falls back to `prefix_fp` stability alone.
2. **Two kinds of dashboard routes.** Some `mem0-dashboard/nginx.conf`
   locations inject an admin/REST token for mem0-api (those are not a trust
   boundary). The chat's `BASE='/assist'` calls are different: nginx lets
   through only an allowlisted set of paths (SPEC §169; the test
   `tests/assist-allowlist.test.mjs` fails on any dashboard call outside it),
   blanks `Authorization` / `X-Admin-Token`, and forwards the signed-in
   identity to brain-assist (`X-Forwarded-Email`, proxy secret), where the
   principal is resolved. A bare `/assist/` is 404. The live stream must ride
   this second kind: **served and authorized by brain-assist with the chat's
   principal**, with one new allowlisted path (`/v1/brain/live`) and
   `proxy_buffering off`, never a route that adds an admin token.
   brain-assist also already serves the per-user graph snapshot from
   `brain_app.graph_index()` (cached 10 min), so the overlay needs no new
   mem0-api exposure.

## 2. Event schema (v1, additive)

One JSON object per SSE message, `event: brain`. Every event:
`{"v":1, "seq":int, "t":ms_since_turn_start, "turn":"<turn_id>", "k":"<kind>", ...}`.
`seq` is per subscriber and monotonic; unknown `k` or extra fields must be
ignored by clients (additive evolution; `v` bumps only on a breaking change).

| `k` | Fields | Source hook |
|---|---|---|
| `turn.start` | `surface` (`chat`/`pill`/`car`/`voice`), `lane` (`local`/`api`), `model_label` (short, e.g. `local-27b`), `space` (`personal`/`work`) | `TurnRun` creation |
| `voice` | `state` in `idle\|listening\|thinking\|speaking\|error` (same vocabulary as `<eri-orb>`) | `ws.py` transcript/endpoint/audio_* |
| `route` | `packs:[id]`, `profile` (`chat`/`pill`), `agent` (agent id label or null) | router in `orchestrator.py` (the `timings["tool_packs"]` site) |
| `pack` | `id`, `on` bool, `by` (`router`/`model`), `tools_tokens` | `packs.py` preload and `load_tools` |
| `mem.hit` | `lane` (`fast`/`ask`), `n`, `items:[{m:"<memory uuid>", s:0.0-1.0, u:"own\|family\|other"}]` (max 12) | `fast_lane()` / `ask` result projection |
| `tool` | `id`, `name`, `phase` (`start`/`end`), `ok`, `ms`, `results` (count), `source` (`brain\|home\|web\|device`) | `StepLog.tool_start` / `tool_end` (already exist) |
| `agent` | `id`, `name` (agent label), `phase` (`start`/`end`), `sub_tools:int` | `consult.py` |
| `cache` | `step`, `prompt_tokens`, `cached_tokens` (nullable), `prefix_stable` bool (fp equals previous turn's), `ttft_ms` | `orchestrator.py` ~1750 |
| `turn.end` | `ms`, `steps`, `status` (`ok\|error\|cancelled`) | `ws.py` `done` |
| `gap` | `lost:int` | queue overflow (section 3) |

Deliberate omissions: no prompt, no answer text, no tool arguments, no tool
results, no reasoning text, no memory text, no entity names.

### Privacy model

The stream describes one person's mind. Rules:

1. **Audience.** Only the person who owns the turn. Subscription requires the
   same principal as the chat (session cookie or bearer, same code path as
   `auth.principal_from_headers`). The server filters with the exact
   `turns.watching()` rule: `spaces.person(subscriber) == run.person`. In a work
   space another member sees nothing of someone else's turn, and a work-space
   turn emits only `lane`-level events, never `mem.hit` of personal memories.
   Never a public endpoint, never through a funnel/tunnel route; tailnet or LAN
   plus app auth only, like `assist` itself.
2. **Ids, not names.** `mem.hit.items[].m` is the mem0 memory UUID. The browser
   resolves memory -> graph node(s) through one principal-checked
   **brain-assist** route (batch of <= 12 ids -> entity ids) that calls mem0-api
   server-side over `mem_graph_cache`; the browser never talks to mem0-api for
   this. Entity names therefore only ever travel inside responses the
   owner browser already receives (the snapshot), never in the live stream. This
   also keeps the stream safe to log by accident.
3. **Multi-user scopes.** `fast_lane` fans out over every personal user of the
   scope but the snapshot on screen is one user's. Items carry `u` (own /
   family / other); `other` hits are never resolved to a node, only counted into
   an "elsewhere" ring (`+3`). A memory of another user is thus visible only as
   a number.
4. **Labels.** Pack ids and tool names are product vocabulary (`agenda`,
   `calendar_search`) and are sent as is. Agent labels are the agent's display
   name; custom agent names are owner text, so they are shown only to the owner
   (rule 1) and replaced in demo mode.
5. **No persistence.** The bus keeps nothing: no disk, no log line with an event
   body (a `brain.live` logger logs counts only). A reconnect gets the current
   turn's last state, not history.
6. **Opt-out and kill switch.** `BRAIN_LIVE=off` (default **off** until
   phase 2 passes review) and a per-user setting. When off, the endpoint is 404
   and the hook is a no-op.
7. **Demo/recording mode** uses none of the real stream: it plays a scripted
   file of the same schema against a synthetic graph (section 5). The UI
   shows a permanent "synthetic data" badge, and refuses to start recording
   while a live subscription is attached.

## 3. Transport

**Choice: new SSE endpoint `GET /v1/brain/live` on brain-assist.** Reasons:
one-way; native `EventSource` reconnect; no handshake code; the chat already
has its WebSocket and we do not want to widen its protocol for a second
audience. The WebSocket `hello` pattern is awkward here because the viewer is
frequently a different client from the one speaking. Keyed **by person**, not
by conversation: the phone pill has no conversation id, and "phone talks, Mac
watches" is exactly the case to serve (the existing `viewers()` helper keys on
a conversation or session and would miss it).

Fan-out inside the single process (the container runs `uvicorn --workers 1`;
in-memory fan-out is only valid while that holds, and the doc should be
re-read if workers ever increase):

```
subs: dict[person -> set[Subscriber]]        # Subscriber = bounded asyncio.Queue(256)
def publish(person, ev):                      # called beside TurnRun.emit / StepLog emit
    s = subs.get(person)
    if not s: return                          # nobody watching: one dict lookup
    ev = project(ev)                          # drops everything not in the schema
    for q in s:
        try: q.put_nowait(ev)
        except QueueFull: q.drop_oldest(); q.lost += 1   # next event is a `gap`
```

- **Never await a subscriber on the turn path.** `TurnRun.emit` awaits
  `conn.send`; the live bus must not copy that: a slow dashboard tab must not
  slow ERI's answer. `put_nowait` only.
- **Overhead when idle:** one `dict.get` per event; projection and any
  `cache` computation run only after the check passes. Memory ids are already
  in hand at the `fast_lane` call site; the fast lane's result list is
  projected, not re-fetched.
- **Backpressure:** bounded queue per subscriber, drop-oldest, a `gap` event on
  overflow. Heartbeat comment every 15 s. Coalesce `tool` start/end bursts
  below 50 ms.
- **Cross-device:** the phone turn runs in a `TurnRun` owned by the phone
  connection; the bus publishes under `run.person`; any subscribed dashboard
  of that person receives it. The mac-side chat attach/replay mechanism is
  unaffected.
- **Late join:** on connect the server sends one `snapshot` of the running
  turn (the `steps` already replayed on attach, plus pack state and last cache
  numbers) so a tab opened mid-turn is correct.
- **Multi-user:** one subscriber set per person; a work-space turn publishes to
  its person only; the dashboard never subscribes with another user's
  identity. Subscriber cap per person (e.g. 4) to bound resources.
- **Dashboard subscription:** dashboard JS opens `EventSource('/assist/v1/brain/live')`
  on the same origin and session as the chat's calls (a browser cannot set
  headers on `EventSource`; the nginx-forwarded identity makes that
  unnecessary - verify in phase 0, else a one-time ticket minted by an
  authenticated POST, as for the desktop login). nginx needs the new path in
  the allowlist, `proxy_buffering off` and a long read timeout, like the
  existing `/api/v1/ask/answer` block. The LAN dashboard is therefore usable
  only as far as its own login lets the person in; the live view adds no new
  way in.

## 4. UX

**Where it lives:** an overlay layer on the existing Grafo tab, plus a
full-screen "Live" toggle (kiosk, good for the demo). It is additive: the
tab's current behaviour is untouched when no events arrive.

**Rendering approach.** Today `grafo.js` draws SVG with a d3 force simulation
(120 synchronous ticks on first layout, positions persisted per snapshot
`hash`, mention-count and type filters, a reduced-motion path that runs 300
ticks synchronously). Fine to a few thousand nodes for static viewing; per-frame
animation of many SVG nodes is not. So: **do not rewrite it.** Add one
`<canvas>` above the SVG, `pointer-events: none`, sized to the container,
applying the same `d3.zoom` transform and reading `node.x/y` from the
simulation's nodes. All glows, rings, particles and edges are drawn on the
canvas. On the SVG itself toggle a CSS class on at most about 20 lit nodes
(for label emphasis and accessibility), never animate hundreds. Canvas cost is
O(lit nodes + particles), independent of graph size.

**Mapping memory to node.**
1. Event `mem.hit` items -> browser calls the resolver (section 2 rule 2) ->
   entity ids -> look up in `snapshotData.nodes` by `id`.
2. Node present: light it. Node not in the current snapshot (pruned singleton
   older than the prune window, filtered by the type/mention filters, other
   user): fall back in order to the neighbour with the highest link weight
   that is drawn; else the cluster centroid (the `cluster`/`community` field is
   on every node); else count it in the "elsewhere" ring. Never invent a node.
3. Cache resolutions per memory id for the turn.

**Choreography (timings are defaults, all in one `tokens` object):**
- Memory hit: glow in 120 ms, hold 600 ms, ease-out fade over 1.6 s
  (smoothstep), plus one expanding ring (1.2 s). Edges between simultaneously
  lit nodes brighten and decay with them. Score controls glow radius, capped.
- Pack "constellation": the packs are a fixed row of pills (docked top-left);
  `pack` on lights the pill amber and draws faint tethers to the nodes lit in
  the same turn; off dims in 400 ms.
- Tool call: a small particle travels from a tools dock to the hub along an
  arc while `phase=start`, and returns as a pulse on `end` (green ok, rose
  error); duration label in engineer mode only.
- Sub-agent (`consult_agent`): a dashed lilac arc branches from the centre,
  labelled with the agent; its own tool calls ride on that arc; collapses on
  `end`.
- Voice: the existing `<eri-orb>` mode vocabulary (idle, listening, thinking,
  speaking, error) in a corner; no new visual language.
- **Cache indicator (honest metric):** show `cached_tokens / prompt_tokens` of
  the **last LLM step**, and a second state `prefix stable` when `prefix_fp`
  equals the previous turn's. Green when the stable-prefix ratio is >= 95 %.
  Do not hard-code "100 %": the first step of a turn legitimately has a few
  hundred uncached tokens (the new user message), and a reasoning-effort
  change invalidates the prefix (a known past incident) - that case shows
  amber "prefix changed". If `cached_tokens` is missing, show only the
  stable/changed chip.
- **Timeline strip** at the bottom: one segment per event kind (llm / memory /
  tool / agent), width proportional to `ms` where known; hover = name.
- **Calm mode** (default): glows, labels for lit nodes only, no numbers.
  **Engineer mode**: raw `ms`, tokens, `prefix_fp`, queue `gap` count (what the
  mock shows with `?eng`).
- **Accessibility:** honor `prefers-reduced-motion` (the grafo already does
  via `reducedMotion()`): no rings, no travelling particles, no arc
  oscillation; nodes simply change state with a 300 ms opacity step. All
  information also goes to an `aria-live="polite"` region with sentences
  ("Memory lookup: 4 notes", "Tool calendar_search finished, 2 results"),
  throttled to one per second. Contrast >= 4.5:1 for text; color is never the
  only channel (shape + label).
- **Mobile/desktop app:** the desktop app is the same web content; on a phone
  the view is a compact version (packs row, cache chip, timeline) without the
  full graph; the Android apps are out of scope for v1 (no extra subscription
  on the phone that is already talking).
- **Performance budget:** <= 2 ms/frame canvas work at 60 fps for 20 lit nodes
  and 50 particles; a single `requestAnimationFrame` loop that sleeps when no
  event is active.

## 5. Demo

- **Deterministic replay.** Same schema, but the source is a hand-authored
  script file (`demo/*.json`: `[t_ms, event]` pairs) played by a client-side
  `Replayer` that feeds the same `apply()` as the live source. The graph is a
  **synthetic fixture** with a fixed seed and **fixed node positions** (no force
  layout at demo time), whose memory ids are fixed fake UUIDs resolving to it.
  The mock in `docs/design/assets/live-brain-mock.html` is exactly this idea in
  about 150 lines of canvas; `?at=<seconds>` freezes any frame for screenshots.
- **Never replay real recordings.** A recorded live stream carries memory ids
  and timing patterns of a real person and will not map onto a synthetic
  graph anyway. Recording of live data is therefore not a feature.
- **Recording a clean 15 s GIF/video.** Verified on this server: no Chromium or
  ffmpeg on the host, but the existing browser-agent image
  contains Playwright with a Chromium headless shell and Playwright's ffmpeg
  (WebM recording). Recipe, using a throwaway container with no network and
  the demo file mounted read-only (it touches no running service):
  `docker run --rm --network none -v demo:/m:ro -v out:/out <browser-agent image> python3 record.py`
  where `record.py` opens the page at 1280x720 with `record_video_dir`, waits
  one loop, closes. Convert WebM to an optimized GIF or MP4 on a machine with
  ffmpeg (the Mac): `ffmpeg -i demo.webm -vf "fps=20,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse" demo.gif`. Alternatively a
  plain screen capture on the Mac of the demo page. Keep it under ~3 MB (GIF)
  or ship MP4/WebM with a poster for the README (GitHub renders MP4 in
  `<video>` only via user-attachments upload; a GIF is simplest).
- **Mock verification done for this document:** the mock was loaded in that
  container (`--network none`), two frozen frames were screenshotted, a live
  run produced no page errors, and its script passes `node --check`.
- **README placement.** Immediately under the title and one-line pitch, above
  "What you get": the GIF (<= 3 MB) with the caption "Synthetic data. Every
  glow is a memory, tool or agent ERI used for this answer." Link to this
  document for how it works.
- **Launch post needs:** the GIF; one paragraph on the privacy model (stream
  carries ids not text, owner-only, off by default); one honest sentence on
  what the lights are (real events, not decoration) and what they are not (not
  a proof of correctness); a 60 s live capture of the real thing **only** if
  taken on a purpose-built demo account with fictional data; a link to the
  event schema (it is also an integration surface for other UIs).

## 6. Phased plan

| Phase | Deliverable | Days |
|---|---|---|
| 0 | Verify `cached_tokens` presence in a real `done.timings`; verify EventSource auth path; decide memory -> entity resolver route | 0.5 |
| 1 (MVP, demo-able) | Client-only: overlay canvas + Replayer + synthetic fixture + cache chip + packs row + timeline, driven by the **existing** `step`/`done` events replayed from a script; recording script; README GIF | 6 |
| 2 | Server: bus + `publish` hooks (`turn.*`, `tool`, `agent`, `voice`, `cache`), `/v1/brain/live` SSE with auth, caps, kill switch (default off), tests (zero-subscriber cost, overflow, wrong-person isolation, work-space isolation) | 4 |
| 3 | New live signals: `mem.hit` projection at `fast_lane`/`ask`, `pack` at router preload, resolver route in mem0-api over `mem_graph_cache`, node fallback rules | 3 |
| 4 | Engineer/calm modes, reduced motion and aria-live, mobile compact view, settings toggle | 2 |
| **Total** | | **~15.5** |

Phase 1 is deliberately independent of the server: it can ship a README GIF
before any live plumbing exists.

## 7. Risks and what not to do

- **Leaking personal data through "just ids".** Graph ids are names; memory
  text is in the `fast_lane` result. Project at the source and add a test that
  fails if any event contains a string from a denylist of fixture names.
- **Exposing the stream beyond the owner.** No public route, no admin-token
  proxy, no unauthenticated dashboard path; work-space isolation tested.
- **Slowing the answer.** Any awaited send on the turn path is a bug; test with
  a stalled subscriber.
- **Decoration passed as signal.** Lights must correspond to real events; do not
  animate when idle, do not fake "100 %".
- **Multi-worker.** In-memory fan-out breaks silently with `--workers > 1`;
  assert at startup when the feature is on.
- **Rewriting `grafo.js`.** Not needed; overlay it. Large graphs: the overlay
  scales with lit nodes, but the underlying SVG remains the limit for views of
  many thousands of nodes (filters already help; a canvas graph is a separate
  project).
- **Recording real sessions** for demos. Do not.
- **Coupling to prompt layout.** The cache chip reads numbers the orchestrator
  already computes; it must never influence the prompt or pack placement
  (cached prefix stability is a performance asset).
