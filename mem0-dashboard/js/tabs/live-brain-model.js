// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Live Brain View — the pure client model (SPEC §221).
 *
 * No DOM, no i18n, no fetch, no clock: the reducer, the fade curves, the
 * memory → node mapping and the scene are plain functions of (state, event) and
 * (state, time). That is what makes the demo repeatable (the same script gives
 * the same scene at the same time, always) and what lets the node tests cover
 * the interesting rules without a browser. The UI (`live-brain.js`) only
 * draws what `scene()` returns.
 *
 * The events are the server's schema v1 (docs/design/2026-11-15-live-brain-view.md
 * §2): only ids, counters and short labels. Unknown kinds and unknown fields
 * are ignored on purpose (additive evolution).
 */

export const SCHEMA_VERSION = 1;
export const LOOP_MS = 15000;

/** Every animation duration in one place (ms). */
export const TOKENS = Object.freeze({
  glowInMs: 120, holdMs: 600, fadeMs: 1600, ringMs: 1200,
  reducedStepMs: 300,          // reduced motion: a plain opacity step
  packOffMs: 400, toolCycleMs: 1250, toolPulseMs: 700, agentFadeMs: 400, arcWobbleMs: 1700,
  elsewhereMs: 2000, maxLit: 20, maxTimeline: 40,
});

/**
 * Cache thresholds, taken from the measured distribution of the stored LLM
 * steps of the real install (SPEC §221 phase 0, 107 steps): the FIRST step of a
 * turn has a median of 80 % cached (the new user message is never cached) while
 * the later steps have a 5th percentile of 83 %. 95 % — the design doc's first
 * guess — is the median of all steps, so it would flicker on every other step.
 */
export const CACHE = Object.freeze({ WARM: 0.8, PARTIAL: 0.5 });

const num = v => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const str = v => (typeof v === 'string' ? v : '');
const smooth = x => { const k = Math.min(1, Math.max(0, x)); return k * k * (3 - 2 * k); };

// ── state ────────────────────────────────────────────────────────────────────
export function createState() {
  return {
    turn: { id: '', startMs: 0, status: 'idle', surface: '', space: '', lane: '', model: '' },
    voice: 'idle',
    lit: new Map(),          // key -> {key, kind, t0, score}
    pending: [],             // memory hits waiting to be resolved to nodes: {m, s, u, t0}
    elsewhere: { count: 0, t0: -1e9 },
    packs: new Map(),        // id -> {on, since, offSince, by}
    tools: new Map(),        // id -> {id, name, phase, t0, tEnd, ok, ms, results}
    agent: null,             // {id, name, t0, tEnd, subTools}
    cache: null,             // {step, prompt, cached|null, stable|null, ttft, t}
    timeline: [],            // {kind, name, ms, t0}
    gaps: 0, events: 0, lastEventMs: -1e9,
    mem: { last: 0, total: 0 },
  };
}

function startTurn(s, id, now, extra = {}) {
  s.turn = { id, startMs: now, status: 'running', surface: '', space: '', lane: '', model: '', ...extra };
  s.timeline = []; s.tools.clear(); s.agent = null;
}

function pushTimeline(s, seg) {
  s.timeline.push(seg);
  if (s.timeline.length > TOKENS.maxTimeline) s.timeline.shift();
}

/**
 * Applies one event. `now` is the time the event arrived (the replay passes the
 * script time). Mutates and returns the state. Memory hits are only QUEUED in
 * `state.pending`: turning memory ids into nodes needs the resolver and the
 * drawn graph (see `resolvePending`).
 */
export function apply(s, ev, now) {
  if (!ev || typeof ev !== 'object' || typeof ev.k !== 'string') return s;
  s.events += 1; s.lastEventMs = now;
  const turn = str(ev.turn);
  // A turn can start without `turn.start` (a REST turn has no run, a late join
  // missed it): the first event of an unknown turn opens it.
  if (ev.k !== 'turn.start' && ev.k !== 'gap' && turn && turn !== s.turn.id) startTurn(s, turn, now);
  switch (ev.k) {
    case 'turn.start':
      startTurn(s, turn || s.turn.id, now, { surface: str(ev.surface), space: str(ev.space) });
      break;
    case 'voice':
      if (['idle', 'listening', 'thinking', 'speaking', 'error'].includes(ev.state)) s.voice = ev.state;
      break;
    case 'route':
      s.turn.lane = str(ev.lane) || s.turn.lane; s.turn.model = str(ev.model_label) || s.turn.model;
      for (const id of Array.isArray(ev.packs) ? ev.packs : []) setPack(s, str(id), true, now, 'router');
      break;
    case 'pack':
      if (str(ev.id)) setPack(s, ev.id, ev.on !== false, now, str(ev.by));
      break;
    case 'mem.hit': {
      const items = (Array.isArray(ev.items) ? ev.items : []).filter(i => i && typeof i.m === 'string');
      for (const i of items) s.pending.push({ m: i.m, s: Math.min(1, Math.max(0, num(i.s) ?? 0.5)), u: str(i.u) || 'own', t0: now });
      if (num(ev.elsewhere) > 0) addElsewhere(s, ev.elsewhere, now);
      s.mem.last = num(ev.n) ?? items.length; s.mem.total += s.mem.last;
      pushTimeline(s, { kind: 'memory', name: '', ms: null, t0: now });
      break;
    }
    case 'tool': {
      const id = str(ev.id) || str(ev.name);
      const cur = s.tools.get(id) || { id, name: str(ev.name), t0: now, tEnd: null, phase: 'start' };
      if (ev.phase === 'end') {
        Object.assign(cur, { phase: 'end', tEnd: now, ok: ev.ok !== false, ms: num(ev.ms), results: num(ev.results) });
        pushTimeline(s, { kind: 'tool', name: cur.name, ms: cur.ms, t0: cur.t0 });
      } else if (!s.tools.has(id)) { cur.t0 = now; }
      s.tools.set(id, cur);
      break;
    }
    case 'agent':
      if (ev.phase === 'end') {
        if (s.agent) {
          Object.assign(s.agent, { tEnd: now, subTools: num(ev.sub_tools) ?? s.agent.subTools });
          pushTimeline(s, { kind: 'agent', name: s.agent.name, ms: Math.max(0, now - s.agent.t0), t0: s.agent.t0 });
        }
      } else if (!s.agent || s.agent.tEnd !== null) {
        s.agent = { id: str(ev.id), name: str(ev.name), t0: now, tEnd: null, subTools: num(ev.sub_tools) ?? 0 };
      } else { s.agent.subTools = num(ev.sub_tools) ?? s.agent.subTools; }
      break;
    case 'cache': {
      // `cached_tokens` absent = the backend did not report it: kept null, shown as n/d, NEVER 0 and never 100.
      s.cache = { step: num(ev.step) ?? 0, prompt: num(ev.prompt_tokens), cached: num(ev.cached_tokens),
        stable: typeof ev.prefix_stable === 'boolean' ? ev.prefix_stable : null, ttft: num(ev.ttft_ms), t: now };
      pushTimeline(s, { kind: 'llm', name: '', ms: num(ev.ttft_ms), t0: now });
      break;
    }
    case 'turn.end':
      s.turn.status = ['ok', 'error', 'cancelled'].includes(ev.status) ? ev.status : 'ok';
      for (const p of s.packs.values()) if (p.on) { p.on = false; p.offSince = now; }
      break;
    case 'gap':
      s.gaps += num(ev.lost) ?? 1;
      break;
    default: break; // unknown kind: ignored
  }
  return s;
}

function setPack(s, id, on, now, by) {
  const p = s.packs.get(id) || { on: false, since: now, offSince: -1e9, by: '' };
  if (on && !p.on) p.since = now;
  if (!on && p.on) p.offSince = now;
  p.on = on; p.by = by || p.by;
  s.packs.set(id, p);
}

function addElsewhere(s, n, now) {
  s.elsewhere = { count: s.elsewhere.count + Math.max(0, Math.floor(n)), t0: now };
}

// ── fade curves (pure functions of time) ─────────────────────────────────────
/** 0..1 brightness of a lit node at `now`: glow in, hold, ease-out fade. */
export function litLevel(entry, now, reduced = false) {
  const dt = now - entry.t0;
  if (dt < 0) return 0;
  const { glowInMs: g, holdMs: h, fadeMs: f, reducedStepMs: r } = TOKENS;
  if (reduced) {
    const total = g + h + f;
    if (dt < r) return dt / r;
    if (dt < total) return 1;
    return dt < total + r ? 1 - (dt - total) / r : 0;
  }
  if (dt < g) return smooth(dt / g);
  if (dt < g + h) return 1;
  const k = (dt - g - h) / f;
  return k >= 1 ? 0 : 1 - smooth(k);
}

/** Progress 0..1 of the expanding ring of a node, or null when it is over. */
export function ringProgress(entry, now) {
  const dt = now - entry.t0;
  return dt >= 0 && dt < TOKENS.ringMs ? dt / TOKENS.ringMs : null;
}

export const litDuration = (reduced = false) =>
  TOKENS.glowInMs + TOKENS.holdMs + TOKENS.fadeMs + (reduced ? TOKENS.reducedStepMs : 0);

/** Drops what is over, so the maps stay small. Deterministic in `now`. */
export function prune(s, now) {
  for (const [k, e] of s.lit) if (now - e.t0 > litDuration(true) + 50) s.lit.delete(k);
  for (const [k, t] of s.tools) if (t.tEnd !== null && now - t.tEnd > TOKENS.toolPulseMs + 50) s.tools.delete(k);
  if (s.agent && s.agent.tEnd !== null && now - s.agent.tEnd > TOKENS.agentFadeMs + 50) s.agent = null;
  return s;
}

function light(s, key, kind, score, at, cluster = null) {
  const prev = s.lit.get(key);
  if (prev) { prev.t0 = at; prev.score = Math.max(prev.score, score); return; }
  if (s.lit.size >= TOKENS.maxLit) {            // a bounded number of lit things: the oldest goes
    let oldest = null;
    for (const e of s.lit.values()) if (oldest === null || e.t0 < oldest.t0) oldest = e;
    if (oldest) s.lit.delete(oldest.key);
  }
  s.lit.set(key, { key, kind, t0: at, score, cluster });
}

// ── memory -> node ───────────────────────────────────────────────────────────
/**
 * Index over the drawn snapshot: what `mapMemory` needs, nothing else.
 * `nodes`: the snapshot nodes (`{id, cluster|community}`), `links` (`{source,
 * target, weight}`, ids or objects after d3), `drawn`: Set of ids really on screen
 * (the type / mention filters hide nodes that still exist in the snapshot).
 */
export function graphIndex(nodes, links, drawn) {
  const byId = new Map();
  for (const n of nodes || []) if (n && n.id != null) byId.set(String(n.id), n);
  const lid = x => String(x && typeof x === 'object' ? x.id : x);
  const adj = new Map();
  for (const l of links || []) {
    const a = lid(l.source), b = lid(l.target), w = num(l.weight) ?? 1;
    if (!adj.has(a)) adj.set(a, []);
    if (!adj.has(b)) adj.set(b, []);
    adj.get(a).push([b, w]); adj.get(b).push([a, w]);
  }
  const clusterOf = id => { const n = byId.get(id); return n ? (n.cluster ?? n.community ?? null) : null; };
  const drawnSet = drawn instanceof Set ? drawn : new Set([...byId.keys()]);
  return {
    has: id => drawnSet.has(id),
    known: id => byId.has(id),
    clusterOf,
    /** the drawn neighbour with the heaviest link, or null */
    bestNeighbour(id) {
      let best = null, bw = -1;
      for (const [o, w] of adj.get(id) || []) if (drawnSet.has(o) && w > bw) { best = o; bw = w; }
      return best;
    },
    hasCluster: c => c !== null && c !== undefined && [...drawnSet].some(id => clusterOf(id) === c),
  };
}

/**
 * Where a memory shows up. `entities`: the node ids the resolver returned for
 * it (null/empty = unresolved). Order of fallbacks (design §4): the node itself →
 * its heaviest drawn neighbour → the centroid of its cluster → the «elsewhere»
 * ring. A node is never invented. Returns up to 3 targets.
 */
export function mapMemory(entities, index) {
  const out = [], seen = new Set();
  const add = t => { const k = `${t.kind}:${t.id ?? t.cluster}`; if (!seen.has(k) && out.length < 3) { seen.add(k); out.push(t); } };
  for (const raw of entities || []) {
    const id = String(raw);
    if (index.has(id)) { add({ kind: 'node', id }); continue; }
    const nb = index.bestNeighbour(id);
    if (nb) { add({ kind: 'neighbour', id: nb }); continue; }
    const c = index.clusterOf(id);
    if (c !== null && c !== undefined && index.hasCluster(c)) add({ kind: 'cluster', cluster: c });
  }
  return out;
}

// ── the host's graph -> what the layer draws (shared by the 2D and the 3D renderer) ──
/**
 * Everything the layer derives from the host's graph, built once per drawn set: the index `mapMemory` needs, a node lookup and
 * the linked pairs. `g`: `{drawn, all, links}` (as grafo.js and graph3d.js hand it over).
 */
export function buildLookup(g) {
  const drawn = g.drawn || [];
  const index = graphIndex(g.all || drawn, g.links || [], new Set(drawn.map(n => String(n.id))));
  const byId = new Map(drawn.map(n => [String(n.id), n]));
  const pairs = new Set();
  const lid = x => String(x && typeof x === 'object' ? x.id : x);
  for (const l of g.links || []) {
    const a = lid(l.source), b = lid(l.target);
    pairs.add(`${a}|${b}`); pairs.add(`${b}|${a}`);
  }
  return { index, byId, pairs };
}

/**
 * How the layer maps the model to pixels, for either renderer. 2D: `g.transform` = the d3 zoom (x/y/k) over node x/y.
 * 3D: `g.project(point) -> {x, y, r}|null` (screen px; null = behind the camera or off the stage), where `point` is a node or a
 * `{x,y,z}` centroid. The model never knows which one it is talking to.
 */
export function hostView(g, lookup, size) {
  const { w, h } = size;
  const place = n => {
    if (n.x === undefined || n.x === null) return null;
    if (g.project) return g.project(n);
    const { x: tx, y: ty, k } = g.transform;
    return { x: n.x * k + tx, y: n.y * k + ty, r: (g.radius ? g.radius(n) : 6) * k };
  };
  return {
    pos: id => { const n = lookup.byId.get(id); return n ? place(n) : null; },
    clusterPos: c => {
      let sx = 0, sy = 0, sz = 0, m = 0;
      for (const n of g.drawn) if ((n.cluster ?? n.community) === c && n.x !== undefined && n.x !== null) { sx += n.x; sy += n.y; sz += (n.z || 0); m++; }
      if (!m) return null;
      const p = place({ x: sx / m, y: sy / m, z: sz / m });
      return p ? { x: p.x, y: p.y, r: g.project ? 8 : 8 * g.transform.k } : null;
    },
    linked: (a, b) => lookup.pairs.has(`${a}|${b}`),
    hub: { x: w / 2, y: h / 2 }, dock: { x: w / 2, y: h - 70 }, size: { w, h },
  };
}

/** Takes the queued memory hits (the UI resolves them and calls `resolvePending`). */
export function takePending(s) {
  const out = s.pending; s.pending = []; return out;
}

/**
 * Lights the nodes of `items` (as returned by `takePending`). `resolved`: Map or
 * object memory id -> node ids, `null` when the resolver failed (feature off,
 * server not updated): they count into «elsewhere», never retried here.
 */
export function resolvePending(s, items, resolved, index, at) {
  const get = m => (resolved instanceof Map ? resolved.get(m) : resolved ? resolved[m] : null);
  let unmapped = 0;
  for (const it of items) {
    if (it.u === 'other') { unmapped += 1; continue; }
    const targets = mapMemory(get(it.m), index);
    if (!targets.length) { unmapped += 1; continue; }
    for (const t of targets) light(s, t.kind === 'cluster' ? `cluster:${t.cluster}` : t.id, t.kind, it.s, at, t.kind === 'cluster' ? t.cluster : null);
  }
  if (unmapped) addElsewhere(s, unmapped, at);
  return unmapped;
}

// ── cache indicator ──────────────────────────────────────────────────────────
/**
 * What the chip says. Honest: with `cached_tokens` missing it says n/d (never a
 * made-up percentage), floor() keeps a 99.6 % step from reading 100 %, and a
 * changed prefix (the reasoning-effort incident) is amber whatever the ratio.
 */
export function cacheView(cache) {
  if (!cache) return { mode: 'none', pct: null, tone: 'none', stable: null, changed: false };
  const stable = cache.stable;
  const changed = stable === false;
  if (cache.cached === null || cache.prompt === null || !(cache.prompt > 0)) {
    return { mode: 'nd', pct: null, tone: changed ? 'changed' : 'nd', stable, changed };
  }
  const ratio = Math.min(1, Math.max(0, cache.cached / cache.prompt));
  const pct = Math.floor(ratio * 100);
  let tone = ratio >= CACHE.WARM ? 'warm' : ratio >= CACHE.PARTIAL ? 'partial' : 'cold';
  if (changed) tone = 'changed';
  return { mode: 'pct', pct, tone, stable, changed };
}

// ── scene ────────────────────────────────────────────────────────────────────
/**
 * Everything to draw at `now`, as plain data. `view` is how the host maps the
 * model to pixels: `pos(key) -> {x,y,r}|null`, `clusterPos(c) -> {x,y}|null`,
 * `linked(a,b) -> bool`, `hub`, `dock`, `size`. The same function serves the
 * real graph (positions from d3) and the demo (fixed positions).
 */
export function scene(s, now, view, { reduced = false } = {}) {
  const nodes = [];
  for (const e of s.lit.values()) {
    const level = litLevel(e, now, reduced);
    if (level <= 0) continue;
    const p = e.kind === 'cluster' ? view.clusterPos(e.cluster) : view.pos(e.key);
    if (!p) continue;
    const ringP = reduced ? null : ringProgress(e, now);
    nodes.push({ key: e.key, kind: e.kind, x: p.x, y: p.y, r: p.r ?? 4, level, score: e.score, ring: ringP });
  }
  const edges = [];
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      if (nodes[i].kind !== 'cluster' && nodes[j].kind !== 'cluster' && view.linked(nodes[i].key, nodes[j].key)) {
        edges.push({ a: nodes[i], b: nodes[j], level: Math.min(nodes[i].level, nodes[j].level) });
      }
    }
  }
  const pills = [];
  for (const [id, p] of s.packs) {
    const off = p.on ? 0 : Math.min(1, (now - p.offSince) / TOKENS.packOffMs);
    pills.push({ id, on: p.on, level: p.on ? 1 : 1 - smooth(off), by: p.by });
  }
  const tools = [], pulses = [];
  for (const t of s.tools.values()) {
    if (t.phase === 'start') {
      const a = ((now - t.t0) % TOKENS.toolCycleMs) / TOKENS.toolCycleMs;
      tools.push({ id: t.id, name: t.name, progress: reduced ? null : arcPoint(view.dock, view.hub, a, view.size) });
    } else if (now - t.tEnd < TOKENS.toolPulseMs) {
      pulses.push({ id: t.id, name: t.name, ok: t.ok, ms: t.ms, results: t.results, p: (now - t.tEnd) / TOKENS.toolPulseMs });
    }
  }
  let agent = null;
  if (s.agent) {
    const fade = s.agent.tEnd === null ? 1 : 1 - smooth((now - s.agent.tEnd) / TOKENS.agentFadeMs);
    if (fade > 0) {
      agent = { name: s.agent.name, subTools: s.agent.subTools, level: fade,
        wobble: reduced ? 0 : Math.sin((now - s.agent.t0) / TOKENS.arcWobbleMs * Math.PI * 2) * 4 };
    }
  }
  const eAge = now - s.elsewhere.t0;
  const elsewhere = { count: s.elsewhere.count, level: eAge >= 0 && eAge < TOKENS.elsewhereMs ? 1 - smooth(eAge / TOKENS.elsewhereMs) : 0 };
  const active = nodes.length > 0 || tools.length > 0 || pulses.length > 0 || agent !== null
    || pills.some(p => p.level > 0 && p.level < 1) || elsewhere.level > 0;
  return { nodes, edges, pills, tools, pulses, agent, elsewhere, voice: s.voice, cache: cacheView(s.cache), active };
}

/** A point on a shallow arc between two points, `a` in 0..1 (pure). */
export function arcPoint(from, to, a, size = { w: 0, h: 0 }) {
  const lift = Math.min(size.w || 0, size.h || 0) * 0.12;
  const mx = (from.x + to.x) / 2, my = (from.y + to.y) / 2 - lift;
  const u = 1 - a;
  return { x: u * u * from.x + 2 * u * a * mx + a * a * to.x, y: u * u * from.y + 2 * u * a * my + a * a * to.y };
}

// ── timeline strip ───────────────────────────────────────────────────────────
/**
 * Segment widths in px: a fixed minimum plus `PX_PER_S` per second where `ms` is
 * known (a 600 ms tool is a visible block, a memory lookup of unknown length a
 * small tick); scaled down together when the strip would not fit.
 */
export const PX_PER_S = 60;
export function timelineWidths(timeline, totalPx) {
  const raw = timeline.map(t => 10 + (t.ms === null || t.ms === undefined ? 0 : Math.max(0, t.ms) / 1000 * PX_PER_S));
  const sum = raw.reduce((a, b) => a + b, 0);
  const k = sum > totalPx && sum > 0 ? Math.max(0, totalPx) / sum : 1;
  return timeline.map((t, i) => ({ ...t, w: Math.max(2, Math.round(raw[i] * k)) }));
}

// ── accessibility ────────────────────────────────────────────────────────────
/** The sentence to announce for an event, as an i18n key + params (null = silent). */
export function ariaSentence(ev) {
  switch (ev && ev.k) {
    case 'mem.hit': return { key: 'live.aria.mem', params: { count: num(ev.n) ?? (ev.items || []).length } };
    case 'tool':
      return ev.phase === 'end'
        ? { key: ev.ok === false ? 'live.aria.tool_failed' : 'live.aria.tool_done', params: { name: str(ev.name), count: num(ev.results) ?? 0 } }
        : { key: 'live.aria.tool_start', params: { name: str(ev.name) } };
    case 'agent': return { key: ev.phase === 'end' ? 'live.aria.agent_end' : 'live.aria.agent_start', params: { name: str(ev.name) } };
    case 'pack': return ev.on === false ? null : { key: 'live.aria.pack', params: { name: str(ev.id) } };
    case 'voice': return { key: `live.aria.voice_${str(ev.state)}`, params: {} };
    case 'turn.end': return { key: 'live.aria.turn_end', params: {} };
    case 'gap': return { key: 'live.aria.gap', params: { count: num(ev.lost) ?? 0 } };
    default: return null;
  }
}

/** At most one announcement per `minGapMs`; the newest waiting one wins. */
export function createAnnouncer(minGapMs = 1000) {
  let last = -1e9, waiting = null;
  return {
    offer(item, now) {
      if (!item) return null;
      if (now - last >= minGapMs) { last = now; waiting = null; return item; }
      waiting = item; return null;
    },
    tick(now) {
      if (waiting && now - last >= minGapMs) { const w = waiting; waiting = null; last = now; return w; }
      return null;
    },
  };
}

/** Raw numbers for engineer mode (calm mode shows none of them). */
export function engineerNumbers(s, now) {
  return {
    t: Math.max(0, Math.round(now - (s.turn.startMs || now))),
    prompt: s.cache ? s.cache.prompt : null, cached: s.cache ? s.cache.cached : null,
    ttft: s.cache ? s.cache.ttft : null, step: s.cache ? s.cache.step : null,
    stable: s.cache ? s.cache.stable : null, gaps: s.gaps, lit: s.lit.size, events: s.events,
    memHits: s.mem.last, lane: s.turn.lane, model: s.turn.model,
  };
}
