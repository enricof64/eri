// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Live Brain View — the layer over the Grafo tab (SPEC §221).
 *
 * While ERI answers (from the phone, the Mac, the pill), this layer lights the
 * graph: the memories the turn read, the tool packs, the tools, the sub-agents,
 * the prompt-cache state. It is an OVERLAY: a canvas with `pointer-events:
 * none` on top of the existing d3 SVG, reading its node positions and its zoom
 * transform each frame. `grafo.js` is not rewritten; it only mounts this and
 * hands over a `getGraph()` accessor.
 *
 * Two sources, never at once:
 *  - LIVE: `EventSource('/assist/v1/brain/live')` (owner only, off by default
 *    on the server). Events carry ids and short labels; the memory ids are
 *    turned into graph nodes by `/assist/v1/brain/resolve` (brain-assist, the
 *    browser never talks to mem0-api) and the names stay in THIS browser.
 *  - DEMO: a scripted synthetic stream on a synthetic graph
 *    (live-brain-demo.js), deterministic, with a permanent «synthetic data»
 *    badge. Real data never enters it.
 *
 * All the rules (reducer, fades, mapping fallbacks, the honest cache chip) are
 * in live-brain-model.js and tested without a browser; this file draws.
 */
import { escHtml, icon } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import * as M from './live-brain-model.js';
import * as D from './live-brain-demo.js';

const LIVE_URL = '/assist/v1/brain/live';
const DENSITY_KEY = 'livebrain:density';

const STRIP_LABEL = {
  llm: () => t('live.strip.llm'), memory: () => t('live.strip.memory'),
  tool: () => t('live.strip.tool'), agent: () => t('live.strip.agent'),
};
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

function readPref(key, dflt) {
  try { return localStorage.getItem(key) || dflt; } catch { return dflt; }
}
function writePref(key, v) {
  try { localStorage.setItem(key, v); } catch { /* storage may be blocked: a per-viewer convenience only */ }
}

/** The theme's colours, read from the CSS tokens (no colour literal in JS). */
function readPalette(el) {
  const cs = getComputedStyle(el);
  const v = (name, fb) => cs.getPropertyValue(name).trim() || fb;
  const text = cs.color;
  return {
    mem: v('--aqua', text), tool: v('--amber', text), agent: v('--lilac', text), bad: v('--rose', text),
    ok: v('--green', text), text: v('--t1', text), dim: v('--t3', text), line: v('--line2', text),
    node: v('--t3', text),
  };
}

/**
 * @param {HTMLElement} container  `#graph-container`, `position: relative`
 * @param {{getGraph: () => ({drawn: any[], all: any[], links: any[], transform: {x:number,y:number,k:number},
 *          radius: (n:any)=>number}|null)}} host
 */
export function mount(container, host) {
  const root = document.createElement('div');
  root.className = 'live';
  root.hidden = true;
  root.innerHTML = `
    <div class="live-stage" aria-hidden="true"></div>
    <canvas class="live-canvas" aria-hidden="true"></canvas>
    <div class="live-hud live-hud--top" aria-hidden="true">
      <div class="live-packs"></div>
      <div class="live-badge"></div>
      <div class="live-cache"><span class="live-cache-title">${escHtml(t('live.cache.title'))}</span>
        <b class="live-cache-val">—</b><span class="live-cache-sub"></span></div>
    </div>
    <div class="live-hud live-hud--mid" aria-hidden="true"><span class="live-else"></span></div>
    <div class="live-controls" role="group" aria-label="${escHtml(t('live.controls_label'))}">
      <div class="live-seg" role="group" aria-label="${escHtml(t('live.source_label'))}">
        <button type="button" class="graph-btn" data-live-src="live" aria-pressed="false">${escHtml(t('live.src_live'))}</button>
        <button type="button" class="graph-btn" data-live-src="demo" aria-pressed="false">${escHtml(t('live.src_demo'))}</button>
      </div>
      <div class="live-seg" role="group" aria-label="${escHtml(t('live.density_label'))}">
        <button type="button" class="graph-btn" data-live-density="calm" aria-pressed="true">${escHtml(t('live.calm'))}</button>
        <button type="button" class="graph-btn" data-live-density="eng" aria-pressed="false">${escHtml(t('live.engineer'))}</button>
      </div>
      <span class="live-status" data-live-status></span>
      <button type="button" class="graph-btn graph-btn--icon" data-live-full title="${escHtml(t('live.fullscreen'))}"
              aria-label="${escHtml(t('live.fullscreen'))}">⛶</button>
      <button type="button" class="graph-btn graph-btn--icon" data-live-close title="${escHtml(t('live.close'))}"
              aria-label="${escHtml(t('live.close'))}">${icon('close', { size: 16 })}</button>
    </div>
    <div class="live-hud live-hud--voice" aria-hidden="true"><span class="live-dot"></span><span class="live-voice"></span></div>
    <div class="live-hud live-hud--tool" aria-hidden="true"></div>
    <div class="live-hud live-hud--eng" aria-hidden="true"></div>
    <div class="live-strip" aria-hidden="true"></div>
    <div class="visually-hidden" role="status" aria-live="polite" data-live-aria></div>`;
  container.appendChild(root);

  const $ = sel => root.querySelector(sel);
  const canvas = $('.live-canvas');
  const g2 = canvas.getContext('2d');
  const els = {
    stage: $('.live-stage'), packs: $('.live-packs'), badge: $('.live-badge'), cacheBox: $('.live-cache'),
    cacheVal: $('.live-cache-val'), cacheSub: $('.live-cache-sub'), else: $('.live-else'), status: $('[data-live-status]'),
    voice: $('.live-voice'), dot: $('.live-dot'), tool: $('.live-hud--tool'), eng: $('.live-hud--eng'),
    strip: $('.live-strip'), aria: $('[data-live-aria]'),
  };

  const ctl = { open: false, source: 'live', density: readPref(DENSITY_KEY, 'calm') === 'eng' ? 'eng' : 'calm' };
  let state = M.createState();
  let palette = readPalette(root);
  let raf = 0, W = 0, H = 0, dpr = 1, watchdog = 0, destroyed = false;
  const announcer = M.createAnnouncer(1000);
  let ariaTimer = 0;
  const lastHtml = {};

  // live source
  let es = null, retry = 0, retryTimer = 0, liveGen = 0;
  const resolved = new Map();            // memory id -> node ids, for the session
  let resolverDownUntil = 0;
  // demo source
  let replayer = null, demoStart = 0, demoGraph = null, demoIndex = null, lastDemoT = 0, frozenAt = null;
  // live graph cache
  let gKey = null, gIndex = null, gById = null, gPairs = null;

  const themeObs = new MutationObserver(() => { palette = readPalette(root); wake(); });
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style', 'class'] });
  const onResize = () => { fit(); wake(); };
  addEventListener('resize', onResize);
  addEventListener('pagehide', closeSource);

  // ── sizing ────────────────────────────────────────────────────────────────
  function fit() {
    const r = container.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = Math.max(1, Math.round(r.width)); H = Math.max(1, Math.round(r.height));
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    canvas.style.width = `${W}px`; canvas.style.height = `${H}px`;
    g2.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  // ── source switching: live and demo are mutually exclusive ────────────────
  function reset() {
    state = M.createState(); resolved.clear();
    for (const k of Object.keys(lastHtml)) delete lastHtml[k];
  }

  function setSource(src) {
    ctl.source = src;
    root.dataset.mode = src;
    closeSource();
    reset();
    for (const b of root.querySelectorAll('[data-live-src]')) b.setAttribute('aria-pressed', String(b.dataset.liveSrc === src));
    container.classList.toggle('live-demo', src === 'demo');
    if (src === 'demo') startDemo(); else startLive();
    wake();
  }

  function setDensity(d) {
    ctl.density = d === 'eng' ? 'eng' : 'calm';
    root.dataset.density = ctl.density;
    writePref(DENSITY_KEY, ctl.density);
    for (const b of root.querySelectorAll('[data-live-density]')) b.setAttribute('aria-pressed', String(b.dataset.liveDensity === ctl.density));
    for (const k of Object.keys(lastHtml)) delete lastHtml[k];
    wake();
  }

  function setStatus(key) {
    els.status.textContent = key ? t(key) : '';
    els.status.dataset.state = key || '';
  }

  // ── demo ──────────────────────────────────────────────────────────────────
  function startDemo() {
    demoGraph = D.demoGraph();
    demoIndex = M.graphIndex(demoGraph.nodes, demoGraph.links);
    const q = new URLSearchParams(location.search).get('liveAt');   // freeze a frame (screenshots, recordings)
    frozenAt = q !== null && Number.isFinite(parseFloat(q)) ? parseFloat(q) * 1000 : null;
    newReplayer();
    demoStart = performance.now();
    setStatus('live.status_demo');
    els.badge.textContent = t('live.badge_demo');
    els.badge.hidden = false;
  }
  function newReplayer() {
    state = M.createState();
    replayer = D.createReplayer(D.DEMO_SCRIPT, (ev, at) => {
      M.apply(state, ev, at);
      const items = M.takePending(state);
      if (items.length) M.resolvePending(state, items, D.DEMO_RESOLVE, demoIndex, at);
      note(ev, at);
    });
    lastDemoT = 0;
  }
  function demoTime(ts) {
    if (frozenAt !== null) return frozenAt % M.LOOP_MS;
    return (ts - demoStart) % M.LOOP_MS;
  }

  // ── live ──────────────────────────────────────────────────────────────────
  async function startLive() {
    els.badge.hidden = true;
    const gen = ++liveGen;
    setStatus('live.status_connecting');
    let st = null;
    try { st = await assist('/v1/brain/live/status', { space: false }); } catch { st = null; }
    if (gen !== liveGen || ctl.source !== 'live') return;
    if (!st) { setStatus('live.status_unreachable'); scheduleRetry(gen); return; }
    if (!st.enabled) { setStatus('live.status_off'); return; }
    openSource(gen);
  }
  function openSource(gen) {
    closeSource(false);
    es = new EventSource(LIVE_URL, { withCredentials: true });
    es.addEventListener('open', () => { retry = 0; setStatus('live.status_live'); });
    es.addEventListener('brain', e => {
      let ev = null;
      try { ev = JSON.parse(e.data); } catch { return; }
      onLive(ev);
    });
    es.addEventListener('error', () => {
      // A non-200 (404 off, 429 too many streams) closes the EventSource for good: reconnect by hand.
      if (es && es.readyState === EventSource.CLOSED) { closeSource(false); setStatus('live.status_reconnecting'); scheduleRetry(gen); }
      else setStatus('live.status_reconnecting');
    });
  }
  function scheduleRetry(gen) {
    clearTimeout(retryTimer);
    const wait = Math.min(30000, 1000 * 2 ** Math.min(retry++, 5));
    retryTimer = setTimeout(() => { if (gen === liveGen && ctl.source === 'live' && ctl.open) startLive(); }, wait);
  }
  function closeSource(bump = true) {
    if (bump) liveGen++;
    clearTimeout(retryTimer);
    if (es) { es.close(); es = null; }
  }
  function onLive(ev) {
    const now = performance.now();
    M.apply(state, ev, now);
    note(ev, now);
    const items = M.takePending(state);
    if (items.length) resolveItems(items);
    wake();
  }
  async function resolveItems(items) {
    const ids = [...new Set(items.map(i => i.m))].filter(m => !resolved.has(m));
    if (ids.length && performance.now() >= resolverDownUntil) {
      try {
        const r = await assist('/v1/brain/resolve', { body: { memory_ids: ids.slice(0, 12) }, space: false });
        for (const id of ids) resolved.set(id, (r && r.memories && r.memories[id]) || []);
      } catch {
        resolverDownUntil = performance.now() + 60000;     // not retried in a loop: they count as «elsewhere»
      }
    }
    const idx = liveIndex();
    if (!idx) return;
    M.resolvePending(state, items, resolved, idx, performance.now());
    wake();
  }

  // ── the real graph under the layer ────────────────────────────────────────
  function liveGraph() {
    const g = host.getGraph();
    if (!g || !g.drawn) return null;
    if (gKey !== g.drawn) {
      gKey = g.drawn;
      gIndex = M.graphIndex(g.all || g.drawn, g.links || [], new Set(g.drawn.map(n => String(n.id))));
      gById = new Map(g.drawn.map(n => [String(n.id), n]));
      gPairs = new Set();
      for (const l of g.links || []) {
        const a = String(l.source && typeof l.source === 'object' ? l.source.id : l.source);
        const b = String(l.target && typeof l.target === 'object' ? l.target.id : l.target);
        gPairs.add(`${a}|${b}`); gPairs.add(`${b}|${a}`);
      }
    }
    return g;
  }
  function liveIndex() { return liveGraph() ? gIndex : null; }

  function labelOf(key) {
    if (ctl.source === 'demo') {
      const n = demoGraph && demoGraph.nodes.find(x => x.id === key);
      return n ? n.label : '';
    }
    const n = gById && gById.get(key);
    return n ? String(n.label || n.id) : '';
  }

  function buildView() {
    if (ctl.source === 'demo') return D.demoView(demoGraph, W, H);
    const g = liveGraph();
    if (!g) return null;
    const { x: tx, y: ty, k } = g.transform;
    const at = n => ({ x: n.x * k + tx, y: n.y * k + ty, r: (g.radius ? g.radius(n) : 6) * k });
    return {
      pos: id => { const n = gById.get(id); return n && n.x !== undefined ? at(n) : null; },
      clusterPos: c => {
        let sx = 0, sy = 0, m = 0;
        for (const n of g.drawn) if ((n.cluster ?? n.community) === c && n.x !== undefined) { sx += n.x; sy += n.y; m++; }
        return m ? { x: sx / m * k + tx, y: sy / m * k + ty, r: 8 * k } : null;
      },
      linked: (a, b) => gPairs.has(`${a}|${b}`),
      hub: { x: W / 2, y: H / 2 }, dock: { x: W / 2, y: H - 70 }, size: { w: W, h: H },
    };
  }

  // ── announcements (aria-live, one per second) ─────────────────────────────
  function note(ev, now) {
    const s = M.ariaSentence(ev);
    const out = announcer.offer(s, now);
    if (out) speak(out);
    else if (s && !ariaTimer) ariaTimer = setTimeout(() => { ariaTimer = 0; const w = announcer.tick(performance.now()); if (w) speak(w); }, 1000);
  }
  function speak(item) { els.aria.textContent = t(item.key, item.params); }

  // ── the frame ─────────────────────────────────────────────────────────────
  function wake() {
    if (!raf && ctl.open) raf = requestAnimationFrame(frame);
  }

  function frame(ts) {
    raf = 0;
    if (!ctl.open) return;
    if (!container.isConnected) { destroy(); return; }       // the tab was left: stop everything
    const reduced = reducedMotion();
    let now = ts;
    if (ctl.source === 'demo') {
      const dt = demoTime(ts);
      if (dt < lastDemoT) newReplayer();            // the loop wrapped: frame(15 s) == frame(0)
      lastDemoT = dt;
      replayer.advanceTo(dt);
      now = dt;
    } else {
      now = performance.now();
    }
    M.prune(state, now);
    const view = buildView();
    g2.clearRect(0, 0, W, H);
    let sc = null;
    if (view) {
      sc = M.scene(state, now, view, { reduced });
      if (ctl.source === 'demo') drawDemoBase(view, new Set(sc.nodes.filter(n => n.level > 0.15).map(n => n.key)));
      draw(sc, view, now, reduced);
    }
    updateHud(sc || M.scene(state, now, { pos: () => null, clusterPos: () => null, linked: () => false,
      hub: { x: 0, y: 0 }, dock: { x: 0, y: 0 }, size: { w: W, h: H } }, { reduced }), now);
    // a single loop that sleeps when nothing is happening (the demo keeps playing, unless frozen)
    const keep = ctl.source === 'demo' ? frozenAt === null : (sc ? sc.active : false) || state.pending.length > 0;
    if (keep) raf = requestAnimationFrame(frame);
  }

  function drawDemoBase(view, lit) {
    g2.lineWidth = 1; g2.strokeStyle = palette.line; g2.globalAlpha = 0.5;
    g2.beginPath();
    for (const l of demoGraph.links) {
      const a = view.pos(l.source), b = view.pos(l.target);
      g2.moveTo(a.x, a.y); g2.lineTo(b.x, b.y);
    }
    g2.stroke();
    g2.globalAlpha = 1; g2.fillStyle = palette.node;
    for (const n of demoGraph.nodes) { const p = view.pos(n.id); g2.beginPath(); g2.arc(p.x, p.y, n.r, 0, Math.PI * 2); g2.fill(); }
    g2.font = '11px system-ui, sans-serif'; g2.fillStyle = palette.dim;
    for (const n of demoGraph.nodes) if (n.type === 'Person' && !lit.has(n.id)) { const p = view.pos(n.id); g2.fillText(n.label, p.x + 8, p.y + 4); }
  }

  function draw(sc, view, now, reduced) {
    g2.font = '12px system-ui, sans-serif';
    // edges between simultaneously lit nodes
    g2.strokeStyle = palette.mem; g2.lineWidth = 1.6;
    for (const e of sc.edges) {
      g2.globalAlpha = 0.6 * e.level; g2.beginPath(); g2.moveTo(e.a.x, e.a.y); g2.lineTo(e.b.x, e.b.y); g2.stroke();
    }
    // glows, rings, labels
    for (const n of sc.nodes) {
      const r = n.r + 14 * n.level * (reduced ? 0.4 : 1) * (0.6 + 0.4 * n.score);
      g2.fillStyle = palette.mem;
      for (let i = 4; i >= 1; i--) {                    // a soft glow from stacked discs: alpha only, no colour literal
        g2.globalAlpha = 0.11 * n.level; g2.beginPath(); g2.arc(n.x, n.y, r * (0.5 + i * 0.35), 0, Math.PI * 2); g2.fill();
      }
      g2.globalAlpha = Math.min(1, 0.4 + n.level); g2.beginPath(); g2.arc(n.x, n.y, Math.max(2.5, n.r) + n.level * 2, 0, Math.PI * 2); g2.fill();
      if (n.kind === 'cluster') {                       // a cluster centroid is drawn as a ring, not as a node
        g2.strokeStyle = palette.mem; g2.lineWidth = 2; g2.globalAlpha = n.level; g2.beginPath(); g2.arc(n.x, n.y, n.r + 6, 0, Math.PI * 2); g2.stroke();
      }
      if (n.ring !== null) {
        g2.strokeStyle = palette.mem; g2.lineWidth = 2; g2.globalAlpha = 1 - n.ring;
        g2.beginPath(); g2.arc(n.x, n.y, 6 + n.ring * 34, 0, Math.PI * 2); g2.stroke();
      }
      const label = n.kind === 'cluster' ? '' : labelOf(n.key);
      if (label && n.level > 0.15) { g2.globalAlpha = Math.min(1, n.level + 0.3); g2.fillStyle = palette.text; g2.fillText(label, n.x + 9, n.y + 4); }
    }
    // tool particles from the dock to the hub, pulses on end
    for (const tl of sc.tools) {
      if (tl.progress) {
        g2.globalAlpha = 1; g2.fillStyle = palette.tool; g2.beginPath(); g2.arc(tl.progress.x, tl.progress.y, 4, 0, Math.PI * 2); g2.fill();
      }
    }
    for (const p of sc.pulses) {
      g2.globalAlpha = reduced ? 1 - p.p : (1 - p.p) * 0.9;
      g2.strokeStyle = p.ok ? palette.ok : palette.bad; g2.lineWidth = 2.5;
      g2.beginPath(); g2.arc(view.hub.x, view.hub.y, reduced ? 12 : 8 + p.p * 30, 0, Math.PI * 2); g2.stroke();
    }
    // the sub-agent: a dashed lilac arc from the centre
    if (sc.agent) {
      const R = Math.min(W, H) * 0.33 + sc.agent.wobble;
      g2.globalAlpha = sc.agent.level; g2.strokeStyle = palette.agent; g2.lineWidth = 2; g2.setLineDash([6, 5]);
      g2.beginPath(); g2.arc(view.hub.x, view.hub.y, R, -0.4, 2.2); g2.stroke(); g2.setLineDash([]);
      g2.fillStyle = palette.agent; g2.fillText(sc.agent.name, view.hub.x + Math.min(W, H) * 0.3, view.hub.y - Math.min(W, H) * 0.26);
    }
    g2.globalAlpha = 1;
  }

  // ── HUD (DOM, only touched when its text changes) ─────────────────────────
  function put(key, el, html) {
    if (lastHtml[key] !== html) { lastHtml[key] = html; el.innerHTML = html; }
  }

  function updateHud(sc, now) {
    const eng = ctl.density === 'eng';
    // packs
    put('packs', els.packs, sc.pills.map(p =>
      `<span class="live-pack${escHtml(p.on ? ' is-on' : '')}" style="--lvl:${escHtml(p.level.toFixed(2))}">${escHtml(p.id)}</span>`).join(''));
    // cache chip: honest — n/d when the backend does not report, never a fixed 100 %
    const c = sc.cache;
    els.cacheBox.dataset.tone = c.tone;
    els.cacheBox.hidden = false;
    let val;
    if (c.mode === 'none') val = '—';
    else if (eng) val = c.mode === 'nd' ? t('live.cache.nd') : `${c.pct}%`;
    else val = t(`live.cache.${c.tone}`);
    if (els.cacheVal.textContent !== val) els.cacheVal.textContent = val;
    let sub = '';
    if (c.changed) sub = t('live.cache.changed');
    else if (c.stable === true) sub = t('live.cache.stable');
    if (els.cacheSub.textContent !== sub) els.cacheSub.textContent = sub;
    // elsewhere: other people's memories and unmapped ones are only a number
    const eln = sc.elsewhere.level > 0 ? t('live.elsewhere', { n: sc.elsewhere.count }) : '';
    if (els.else.textContent !== eln) els.else.textContent = eln;
    // voice
    const vtxt = t(`live.voice.${sc.voice}`);
    if (els.voice.textContent !== vtxt) els.voice.textContent = vtxt;
    els.dot.dataset.state = sc.voice;
    // running tool names (static text, also under reduced motion)
    const running = sc.tools.map(x => x.name).filter(Boolean);
    const pulsed = eng ? sc.pulses.map(p => `${p.name} ${p.ms ?? ''}ms`) : [];
    put('tool', els.tool, running.concat(pulsed).map(n => `<span>${escHtml(n)}</span>`).join(''));
    // engineer numbers
    if (eng) {
      const e = M.engineerNumbers(state, now);
      const tok = e.prompt === null ? '—' : `${e.cached === null ? t('live.cache.nd') : e.cached}/${e.prompt}`;
      put('eng', els.eng, [
        `t=${e.t} ms · ${t('live.eng.step')} ${e.step ?? '—'} · ${escHtml(e.lane || '—')} ${escHtml(e.model || '')}`,
        `${t('live.eng.tokens')} ${escHtml(tok)} · ttft ${e.ttft ?? '—'} ms`,
        `${t('live.eng.lit')} ${e.lit} · ${t('live.eng.gaps')} ${e.gaps} · ${t('live.eng.events')} ${e.events}`,
      ].map(lineHtml => `<div>${lineHtml}</div>`).join(''));
    } else put('eng', els.eng, '');
    // timeline strip: width proportional to ms where known
    const widths = M.timelineWidths(state.timeline, Math.max(0, W - 32));
    put('strip', els.strip, widths.map(s => {
      const label = s.name || (STRIP_LABEL[s.kind] || (() => ''))();
      return `<i class="live-seg-${escHtml(s.kind)}" style="width:${escHtml(String(s.w))}px" title="${escHtml(label)}"></i>`;
    }).join(''));
  }

  // ── controls ──────────────────────────────────────────────────────────────
  root.addEventListener('click', e => {
    const src = e.target.closest('[data-live-src]');
    if (src) { setSource(src.dataset.liveSrc); return; }
    const den = e.target.closest('[data-live-density]');
    if (den) { setDensity(den.dataset.liveDensity); return; }
    if (e.target.closest('[data-live-close]')) { close(); return; }
    if (e.target.closest('[data-live-full]')) {
      if (document.fullscreenElement) document.exitFullscreen?.();
      else container.requestFullscreen?.();
    }
  });

  function open() {
    if (ctl.open) return;
    ctl.open = true;
    root.hidden = false;
    container.classList.add('live-on');
    palette = readPalette(root);
    fit();
    setDensity(ctl.density);
    setSource(ctl.source);
    wake();
    // Leaving the tab only detaches the container (no leave hook in showTab): a
    // slow check closes the stream and the loop so no subscriber slot stays taken.
    clearInterval(watchdog);
    watchdog = setInterval(() => { if (!container.isConnected) destroy(); }, 1500);
  }
  function close() {
    clearInterval(watchdog); watchdog = 0;
    ctl.open = false;
    root.hidden = true;
    container.classList.remove('live-on', 'live-demo');
    closeSource();
    cancelAnimationFrame(raf); raf = 0;
    clearTimeout(ariaTimer); ariaTimer = 0;
    if (document.fullscreenElement) document.exitFullscreen?.();
    g2.clearRect(0, 0, W, H);
  }
  function destroy() {
    if (destroyed) return;
    destroyed = true;
    close();
    themeObs.disconnect();
    removeEventListener('resize', onResize);
    removeEventListener('pagehide', closeSource);
    root.remove();
  }
  return { open, close, toggle() { if (ctl.open) close(); else open(); }, destroy, get isOpen() { return ctl.open; } };
}
