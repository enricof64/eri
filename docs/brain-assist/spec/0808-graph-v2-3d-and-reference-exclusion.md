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
| Node cap | desktop **3,000** (was 5,000), phone 600. A **frame-rate guard** samples 90 frames after 3.5 s on screen; below **20 fps** with more than 300 nodes it lowers the cap to 60% of what is shown (floor 300, at most 4 times), saves it per device (`maxNodes`) and says so in the panel, with a «Try drawing more nodes» button. `perfGuard: false` in the saved settings turns it off (used for the screenshots below). |
| Fallback | no WebGL, reduced motion, a phone above budget, a library that fails to load, or a lost WebGL context (`webglcontextlost`) → the flat view stays/returns and a visible line under the toolbar says why (`#graph-3d-note`). |

**Measured here (software WebGL, SwiftShader, so a lower bound, not a GPU figure):** 3,000 nodes / ~4,900 links draw, rotate and zoom; the guard, on
this CPU renderer, steps 3,000 → 1,800 → 1,080. **Not measured:** real GPU and phone frame rates (the 3,000 default is a conservative guess until then).
Tests: `mem0-dashboard/tests/graph3d-model.test.mjs` (settings, budget, guard, label priority, collision placement, fit selection).
