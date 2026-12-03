## 808. Graph v2: 3D graph of memories, pages and entities, with reference material excluded (2026-12-01, branch `docs/track-wiki-specs`)

Design and plan; **nothing is implemented**. Code facts read on `origin/main` (32a21ae8f) on 2026-12-01.

### 808.1 Today

- The dashboard Graph tab is a **2D SVG** drawn with D3 v-force (`mem0-dashboard/js/tabs/grafo.js`, 960 lines; `vendor/d3/`): ego view, legend as type
  filter, a «minimum mentions» slider (1-15), zoom, saved positions, force parameters derived from the node count (`graph-layout.js`
  `forceParams`: charge -200..-450, distance 70..130, collide 22). No size, label, spacing or density controls; no third dimension.
- Data: `GET /v1/graph/snapshot` (mem0-api `graph.py`): entity nodes extracted from memories (`Person|Organization|Place|Project|Technology|Product|Event|Concept`,
  else `Entity`) plus **`Document` nodes from SiYuan** (`_siyuan_docs_for_graph`, `graph.py:182`, up to 300 documents, `graph.py:616`). Retired memories
  (`superseded`/`archived`) are already excluded (§728).
- **Finding that motivates the exclusion rule:** every SiYuan document, including an imported manual, becomes a `Document` node today and its
  text is fed to entity extraction (`graph.py:561-569`). A 500-page vehicle manual imported as a wiki therefore pollutes the graph with
  hundreds of part names. There is no flag anywhere that keeps a document out.

### 808.2 Renderer: 3D with WebGL, 2D kept as fallback

**Choice: `3d-force-graph`** (Vasturiano, **MIT**, three.js/WebGL, d3-force-3d physics;
<https://github.com/vasturiano/3d-force-graph>), vendored under `mem0-dashboard/vendor/` like `d3`, with its three.js dependency (MIT) pinned and listed in
`THIRD_PARTY_NOTICES.md`. Read from its README: `nodeVal`/`nodeRelSize` for size, `nodeLabel`/`linkLabel`, `nodeVisibility`/`linkVisibility`
as filters (a hidden link keeps its force), `d3Force('link', …)` to set link distance, `warmupTicks`/`cooldownTicks`/`cooldownTime`,
`pauseAnimation`, `nodeResolution` for cost. Not read, so not assumed: instancing (the README does not mention it); the budget below is
therefore measured in G1, not promised.

Alternatives considered: stay on 2D D3 (cheap, but cannot give the «points higher, more spread» feel and has no depth), `react-force-graph`
(same author, adds React, which the dashboard does not use), Sigma.js/WebGL 2D (fast for 10k+ nodes but 2D), Kuzu-based viewers (Kuzu is our
storage engine, not a viewer; an explorer would add a service, rejected). Obsidian's graph and Logseq's graph are 2D force layouts with
filters, groups and a local graph; their sources are in the design note. We take the *controls* from them, not code.

Rules: **WebGL absent, `prefers-reduced-motion`, or a phone below a node budget → the 2D view stays** (same data, same filters); a
**list/table view of the same nodes** exists for accessibility (screen readers cannot use a canvas); the camera never auto-rotates
when reduced motion is on; labels are real text (sprites) with a contrast rule in both themes; colours come from the existing design
tokens (the type → hue mapping already lives in `css/components.css`, no hex in JS).

### 808.3 Controls (one panel, remembered per device)

| Control | What it does | Implementation note |
|---|---|---|
| **Spread** (spacing) | link distance and charge strength together | `d3Force('link').distance`, `d3Force('charge').strength`; presets Compact / Normal / Airy |
| **Height** («points a bit higher, more spread») | separates kinds along the vertical axis: each kind gets a layer (z-plane or y-band), the slider sets the gap; 0 = free 3D | a `forceY` per kind target; off by default so the graph is not artificially layered |
| **Node size** | by degree, by mentions, or uniform; scale slider | `nodeVal` from `count`/degree, `nodeRelSize` |
| **Labels** | never / hover / by importance (top-N by degree, more as the camera comes close) / always | sprite labels, culled by distance; the existing `labelVisible` rules of `graph-layout.js` are reused |
| **Density** | minimum mentions (exists), **top-N nodes by degree**, hide leaves, hide isolated nodes | filter before the layout, so physics runs on the visible set |
| **Kinds** | tick boxes: memory, page, entity, person, project (+ `document` for legacy SiYuan) | the legend stays as the filter |
| **Focus** | ego view at depth 1-3 (local graph), also embedded in a wiki page (§806 W11) | the existing ego code, extended to depth |
| **Reference material** | «Show reference material» (off by default) | §808.4 |
| **Freeze / reset** | pause the simulation; reset the camera | `pauseAnimation` |

### 808.4 Node kinds and the exclusion mechanism

**Kinds** (`kind` field added to every snapshot node; additive; the existing `type` for entities stays):

| `kind` | Source | Notes |
|---|---|---|
| `memory` | a live memory (not superseded/archived) | linked to the entities it mentions; large graphs show it only when asked (density) |
| `page` | a native wiki page (§806) | edges = `[[links]]`, embeds, `project:` links, shared tags |
| `entity` | extracted concept/place/technology/organization/event | existing nodes |
| `person` | entity of type `Person` (and CRM contacts) | split out of `entity` so it can be hidden by privacy mode |
| `project` | first-class project (§51) | hub node: its pages, memories, chats count |
| `document` | legacy: SiYuan document, Paperless/Nextcloud when ever added | kept as today |

**Exclusion of reference material: default OFF the graph, by four rules in this order (first match wins), all read at snapshot time:**

1. **Page flag:** front matter `graph: false` (or `reference: true`).
2. **Wiki/collection flag:** `.wiki.yml` `graph: false`, and wiki `kind: reference` implies it. A SiYuan **notebook** can be flagged the same way in a small table
   `graph_exclusions(scope, source, ref, reason, set_by)`, so the existing SiYuan data (which has no front matter) can be excluded without touching it.
3. **Importer rule (automatic):** an import that is a **manual or handbook** (a PDF split into pages, a document set above a size threshold, or an import
   with `import_kind: manual`) is created with `kind: reference` + `graph: false` and the page says so in a banner («reference material: not shown in the graph;
   searchable»). Heuristic thresholds are configurable (default: more than 100 pages from one import, or a single PDF over 40 pages). The user can flip it in one click.
4. **Source rule:** `GRAPH_EXCLUDE_SOURCES` (server setting) lists RAG sources never fed to the graph.

What excluded means: the page/document is **not a node, its text is not sent to entity extraction, and edges to it are dropped from the
snapshot**; it stays in search, RAG and the assistant tools. The owner's example (a vehicle-manual wiki) is covered by rules 2 and 3 and
needs no manual step on a fresh import; for the **already imported** manual in SiYuan, one entry in `graph_exclusions` (rule 2) excludes
the notebook. A reader who opens the toggle «Show reference material» sees those pages as grey `document`/`page` nodes for that
session only; the toggle never persists on the server.

**Snapshot cost:** the exclusion is applied in `_build_graph` before extraction, so it also **saves LLM calls** (today every SiYuan document is extracted, `graph.py:561`).

### 808.5 Performance and safety

Budget (to be **measured in G1**, not claimed): interactive up to ~5,000 visible nodes on a laptop; above it the panel forces a density
filter (top-N by degree). Layout runs in the same thread as `3d-force-graph`; cooldown stops the simulation after convergence
(`cooldownTime`) so an idle tab does not burn the battery. The snapshot is precomputed server-side (as today, `/v1/graph/snapshot`, 05:30
cron) and the new fields are additive, so old clients keep working. Persisted layout (saved positions today) is kept per kind of view
(2D / 3D) separately. No third-party network call: the library and its textures are vendored.

### 808.6 Phases (each one PR)

| Phase | PR | Notes |
|---|---|---|
| G1 | **Exclusion rules and `kind` in the snapshot** (server only): `graph_exclusions`, `graph: false` read from SiYuan notebook flags, `GRAPH_EXCLUDE_SOURCES`, extraction skip, tests with a synthetic manual | smallest, immediately fixes the pollution |
| G2 | 3D renderer + controls panel behind a toggle (2D stays default until G2 is accepted), vendored library, accessibility list view | dashboard |
| G3 | Local graph (depth 1-3) component reusable inside a wiki page | needs wiki W2 |
| G4 | Page nodes and `[[link]]` edges from the wiki index; person privacy mode | needs wiki W2 |
| G5 | Memory nodes on demand, project hub nodes, presets saved per person | dashboard + server |

**First implementation PR: G1.** (Overall first PR of this whole plan is wiki W1 in §806.11 if the owner wants the wiki first; G1 is
independent and can go first because it corrects a defect that exists today.)

### 808.7 Tests and what is verified

Verified by reading: `graph.py`, `grafo.js`, `graph-layout.js`, the 3d-force-graph README. Not verified: WebGL performance on the
phones in use (G1/G2 measure it), Obsidian/Logseq graph controls beyond their public descriptions.

### 808.8 G2 fix: the 3D view drew nothing (2026-12-02, verified in headless Chromium with software WebGL)

**Root cause (instrumented, not guessed).** `applyData()` called `d3ReheatSimulation()` right after `graphData()`. In 3d-force-graph the force
layout (`state.layout`) is built by the library's own first digest, one frame later; `d3ReheatSimulation` sets `engineRunning = true` immediately, so
the first animation frame ran `layout.tick()` on `undefined` and threw «Cannot read properties of undefined (reading 'tick')» inside
`_animationCycle`. An exception there stops the `requestAnimationFrame` chain: no render, no controls, a permanently empty canvas. Fix: the first
data set is not reheated (`graphData` starts the engine itself) and later reheats wait for the first engine tick. A second `mount()` while the first
still awaited the library is now cancelled (`mountSeq`), and a failing `FG()(stage)` (no WebGL context) is surfaced to the caller instead of leaving a half-built view.

**Other defects found while looking at it, all fixed:**

- Node colours were all grey: `.g3 [data-type]` re-declared `--tone` inside the element that holds the colour probe and beat the `.graph [data-type=…]` tokens. The rule is gone.
- `translate(NaN,NaN)` on 3D→2D: the 2D simulation kept running behind the hidden SVG and its `end` event ran `fitView` against an SVG with no extent, and
  d3's zoom transition interpolates against that extent. Now the 2D simulation is stopped while 3D is on, a stale `end` is ignored, `fitView` returns on a
  hidden SVG or a non-finite transform, and the redrawn 2D view is fitted after a toggle (it used to start at the identity transform, off-screen).
- The camera framed far stragglers, so the graph was a speck: `fitIds()` frames the central 92% (by distance from the median); a weak gravity force keeps
  isolated nodes from being thrown out of the box; node size and hairline links (`linkWidth(0)`, thousands of cylinders are not affordable) are legible.

**Presentation rules (now normative).**

| Topic | Rule |
|---|---|
| Labels | default «Most connected»: **30** labels (up to 80 when zoomed in), no box, a text halo; a greedy collision pass (`placeLabels`) drops any label that overlaps a more important one; every other node shows its name on hover (tooltip). «Always» is capped at 150. |
| Panel | an overlay on the **right edge, collapsed to one line** («3D view · N of M nodes») by default; it never covers the stage until opened. |
| Node cap | desktop **3,000** (was 5,000), phone 600; the person can raise it (see §808.9).  A **frame-rate guard** samples 90 frames after 3.5 s on screen; below **20 fps** with more than 300 nodes it lowers the cap to 60% of what is shown (floor 300, at most 4 times), saves it per device (`maxNodes`) and says so in the panel, with a «Try drawing more nodes» button. `perfGuard: false` in the saved settings turns it off (used for the screenshots below). |
| Fallback | no WebGL, reduced motion, a phone above budget, a library that fails to load, or a lost WebGL context (`webglcontextlost`) → the flat view stays/returns and a visible line under the toolbar says why (`#graph-3d-note`). |

**Measured here (software WebGL, SwiftShader, so a lower bound, not a GPU figure):** 3,000 nodes / ~4,900 links draw, rotate and zoom; the guard, on
this CPU renderer, steps 3,000 → 1,800 → 1,080. **Not measured:** real GPU and phone frame rates (the 3,000 default is a conservative guess until then).
Tests: `mem0-dashboard/tests/graph3d-model.test.mjs` (settings, budget, guard, label priority, collision placement, fit selection).

### 808.9 The node limit is the person's (2026-12-02; supersedes the «maxNodes can only lower it» rule of §808.8)

**Decision.** 3,000 stays the *automatic* budget on a desktop (600 on a phone), but it is a default, not a wall. A **«Max nodes»** select in the 3D panel offers
`Auto (3,000)`, 1,000 / 2,000 / 3,000 / 5,000 / 8,000 / 12,000 (only the steps below the snapshot's size) and **`All (N)`**. A chosen number may be **above** the
budget (up to `MAX_NODES` = 50,000); `All` draws every node of the snapshot. `topN` (the density box) shares the same ceiling. A phone keeps its own, lower budget
and can only lower it (above 600 nodes it gets the flat view anyway, §808.10).

**The frame-rate guard stays, and is separate from the choice.** Settings gained `allNodes` (bool), `guardCut` (0 = none) next to `maxNodes` (0 = auto, the person's own cap).
Below 20 fps over 90 frames the guard writes `guardCut` = 60% of what is shown (floor 300, at most 4 times per mount) and says so **under the toolbar** (`#graph-3d-note`, not
only inside the collapsed panel) with a **«Try drawing more nodes»** button that clears `guardCut` and gives the person's own choice back. A value the old guard saved in `maxNodes`
is still read as a cap. `budgetFor(env, settings, total)`: `allNodes` → `total`; else `maxNodes || 3000`; then `min(…, guardCut)`; never below 300.

**Behaviour at 5,108 nodes / 7,071 links (the real snapshot, measured 2026-12-02, §808.12).** `All` renders all of them (hairline links, one mesh per node). On a CPU renderer
(SwiftShader) that is ~3 fps, so the guard cuts to 3,064 within seconds and says so; on the host's Intel UHD 770 it is **35-38 fps**; at 3,000 it is 63-69 fps. The frame is mostly
**not fill-bound**: at a third of the pixels (1000×450) 5,108 nodes ran at 42 fps against 35-38 at 1500×900, only ~15% faster. The likely limiter (an inference from that and from the per-object scaling, not a profile) is the **~12,000 scene objects (5,108 node meshes + 7,071 link lines) = ~12,000 draw calls a frame** driven by one JS thread (the container used ~2.2 cores on the iGPU
and 6 on SwiftShader). Raising the limit is therefore cheap to offer and honest to guard.

**Proposal, NOT implemented: a server-side precomputed layout path for graphs above ~10,000 nodes.** The browser's d3-force-3d engine is the other limit (a 5,000-node layout
needs ~500 ticks of an O(n log n) Barnes-Hut pass on the main thread; its duration on a weak CPU is not measured), and a 10,000+ node graph also has too many draw calls. Plan, in order of payoff:

1. **Instanced rendering (client).** Nodes as one `InstancedMesh`, links as one `LineSegments`: ~2 draw calls instead of ~12,000, per-instance colour/scale, picking by a colour-id pass or a grid. This lifts the
   rendering ceiling by an order of magnitude on any GPU and is independent of the rest. (Needs dropping the library's per-object nodes: `3d-force-graph` supports custom `nodeThreeObject`, but a real instanced path means using three.js directly for the draw while keeping d3-force-3d, or a thin wrapper.)
2. **Precomputed positions (server).** The nightly refresh (`05:30`, the one that builds `/v1/graph/snapshot`) also computes a 3D layout of the snapshot (a force-directed layout in a compiled library, e.g. igraph's DrL/FR 3D or a Barnes-Hut implementation; seconds for 10k nodes) and
   stores it next to the snapshot **keyed by `hash`**: float16 x/y/z in snapshot node order, 6 bytes a node (60 KB at 10k), served as a binary with an ETag by `GET /v1/graph/layout3d?hash=`.
   The client treats it exactly like a restored layout (§808.11: `static` mode, the engine is not run), so first open is instant on every device, not only on one that already ran the engine. New nodes since the last build are seeded next to their heaviest neighbour; existing nodes are seeded at their previous place (stability across snapshots).
3. **Level of detail above ~10k.** The snapshot already has communities (1,469 in the real one): draw each community of more than ~N nodes as one supernode (size = members, position = centroid of the precomputed layout) and expand a community when the camera comes close or it is selected. Labels stay at the §808.8 limits.
4. **Positions follow the person across devices** (optional): the same layout payload keyed by `hash` can ride the server, so a second device skips the engine too; today each device computes and keeps its own (§808.11).

Tests: `mem0-dashboard/tests/graph3d-live-prefs.test.mjs` (limit, guard cut and «try more», filter at 5,108 nodes).

### 808.10 «Graph view: 2D / 3D» is a saved choice, 2D until the person picks 3D (2026-12-02)

**Where.** A two-button group **2D | 3D** in the Graph tab's toolbar (`#btn-2d`, `#btn-3d`, `aria-pressed`). The choice is `enabled` in the existing key **`graph3d:settings:v1`** (unchanged, so a device that saved «3D on» before keeps it) in
`localStorage`. **Server-side storage was considered and not done.** The existing per-person store is `GET/PUT /v1/app/chat/prefs` (§37.3, shared with the apps; it already carries a few UI-only fields such as `animations` and `work_mode`), so it *could* hold a `graph_view`. It was left out because it needs a new field, a brain-assist release and the apps to tolerate it for one boolean that is also a per-device capability (a laptop with a GPU and a phone should not share it). Judgment call: adding `graph_view` there is a small, additive change if the person wants the choice to follow them across devices.

**Default: 2D.** Reasons: the 3D view's frame rate has been measured only on a software renderer and on one integrated GPU (§808.12), not on the devices the person uses; 3D is opt-in by design (§808.2); and the flat view is the one with
the saved layout, the legend and the keyboard path. Switching the default to «3D where the device is good» needs a real-device measurement first (e.g. the first-run guard's frame rate) and is a one-line change in `DEFAULTS` plus `viewDecision`.

**Fallbacks (`viewDecision`, tested).** Whatever the saved choice, 2D is shown, with a visible line under the toolbar and the 3D button disabled (its title says why) when: no WebGL, reduced motion, a phone and more than 600 nodes. A failure *in this session*
(the library does not load, the WebGL context is lost) also falls back with a line, but the 3D button stays clickable to retry and **the saved choice is not overwritten** (before, a failed load turned the preference off for good); the next visit tries 3D again.

### 808.11 The 3D layout is saved per snapshot (2026-12-02)

`localStorage` key `graph3dpos:v1:<user>:<snapshot hash>` = `{v:1, hash, sig, n, p:{id:[x,y,z]}}`, coordinates rounded to 0.1 (~39 bytes a node: 198 KB for the 5,108-node snapshot), at most 8,000 nodes (the best connected win), **one snapshot kept**:
writing a new one deletes the others (this is the invalidation when the snapshot's `hash` changes; the flat view's `graphpos:` keys are not touched). `sig` = spacing preset + layer gap: changing them invalidates the layout.
`restorePlan`: ≥98% of the drawn nodes placed → **`static`** (the engine is not run: the view opens instantly and identical; measured 1,000 of 1,350,000 pixels differ between the first and the reopened view), ≥50% → `seed` (the engine runs from there, only newcomers move far), else `none`.
A filter or a limit change seeds from where the nodes are now instead of a fresh random layout. **A layout is saved only when the engine really ran** (≥250 ticks, not the wall-clock cap): on a slow GPU the cap can stop it after a few dozen ticks and a half-run layout would come back identical and bad. The engine now ends on 500 ticks (cap 25 s). A local graph (focus) is neither saved nor restored. Storage absent, full or blocked → the view works without it.

### 808.12 Measured: frame rate on the host's integrated GPU and on a software renderer (2026-12-02)

Method (full tables in `docs/benchmarks/graph-3d-igpu.md`): headless Chromium 140 in a throw-away container that is given **only** the Intel UHD 770 render node (`/dev/dri/renderD129` = `pci-0000:00:02.0`), `--use-gl=angle --use-angle=gl-egl` (Mesa iris, WebGL2 reports «Intel, Mesa Intel(R) Graphics (RPL-S)»),
versus the same browser on SwiftShader; the real 5,108-node snapshot, static layout, 1500×900, hairline links, rAF counted over 8 s, frame-rate limit off, perf guard off; two runs on the iGPU.

| nodes | iGPU (2 runs) | SwiftShader (CPU) |
|---|---|---|
| 5,108 (All) | 38.0 / 35.5 fps | 3.4 fps |
| 3,000 | 68.9 / 62.6 fps | 4.4 fps |
| 1,000 | 172 / 194 fps | 7.7 fps |

What it says and does not: the iGPU renders the 3D view **headless on this host** at a usable rate; ANGLE-Vulkan is not usable headless (it needs window-system surface extensions and silently fell back to SwiftShader). These are a fast desktop CPU (i7-14700K) plus an iGPU
with a single-user scene, **not** a normal user device: a mid laptop or a phone has a slower JS thread, which is what bounds this scene (§808.9). Not measured: any real phone, any discrete or Apple GPU, interaction (orbit/zoom) cost, the engine's layout time on a weak CPU.

