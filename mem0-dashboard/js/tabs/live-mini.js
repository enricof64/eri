// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The small «live brain» card on the Home (SPEC 221.10). A still constellation on a tiny canvas that lights up when ERI answers
 * the owner, off when the live bus is off, the tab is hidden or the page is left. NOT interactive and it carries no names: see
 * live-mini-model.js for why the dots are anonymous. It shares the stream with the Graph tab's layer (live-brain-feed.js) and the
 * reducer/scene (live-brain-model.js); nothing about the protocol is written twice.
 */
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import * as M from './live-brain-model.js';
import * as Mini from './live-mini-model.js';
import { createFeed } from './live-brain-feed.js';
import { readPalette, reducedMotion } from './live-brain-theme.js';

/** @param {HTMLElement} card  the (initially hidden) card with a `.oggi-live-body`; it shows itself only while the bus is connected */
export function mount(card) {
  const body = card.querySelector('.oggi-live-body');
  body.innerHTML = '<canvas class="oggi-live-canvas" aria-hidden="true"></canvas><p class="oggi-live-state" role="status" aria-live="polite"></p>';
  const canvas = body.querySelector('canvas');
  const stateEl = body.querySelector('.oggi-live-state');
  const g = canvas.getContext('2d');
  const dots = Mini.layout();
  let state = M.createState(), palette = readPalette(card), raf = 0, timer = 0, destroyed = false, connected = false;
  let lastVoice = '';

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Mini.BOX.w * dpr; canvas.height = Mini.BOX.h * dpr;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);

  const feed = createFeed({
    assist,
    onEvent: ev => {
      const now = performance.now();
      M.apply(state, ev, now);
      const items = M.takePending(state);
      if (items.length) M.resolvePending(state, items, Mini.resolveSlots(items), Mini.slotIndex, now);
      wake();
    },
    onStatus: key => {
      const on = key === 'live.status_live';
      if (on !== connected) { connected = on; card.hidden = !on; if (on) { palette = readPalette(card); draw(performance.now()); } }
      if (key === 'live.status_off') feed.stop();       // the bus is off on this server: no retry loop, the card stays hidden
    },
    wanted: () => !destroyed && !document.hidden,
  });

  function draw(now) {
    const sc = Mini.frame(state, now, { reduced: reducedMotion(), dots });
    g.clearRect(0, 0, Mini.BOX.w, Mini.BOX.h);
    g.fillStyle = palette.node; g.globalAlpha = 0.55;
    for (const d of dots) { g.beginPath(); g.arc(d.x, d.y, d.r, 0, Math.PI * 2); g.fill(); }
    g.fillStyle = palette.dim; g.globalAlpha = 0.9;
    g.beginPath(); g.arc(sc.hub.x, sc.hub.y, 3.2, 0, Math.PI * 2); g.fill();
    if (sc.hubLevel > 0) {
      g.fillStyle = palette.tool; g.globalAlpha = 0.25 * sc.hubLevel;
      g.beginPath(); g.arc(sc.hub.x, sc.hub.y, 5 + 9 * sc.hubLevel, 0, Math.PI * 2); g.fill();
    }
    g.fillStyle = palette.mem;
    for (const n of sc.lit) {
      g.globalAlpha = 0.12 * n.level;
      g.beginPath(); g.arc(n.x, n.y, 4 + 10 * n.level, 0, Math.PI * 2); g.fill();
      g.globalAlpha = Math.min(1, 0.4 + n.level);
      g.beginPath(); g.arc(n.x, n.y, 3 + 1.5 * n.level, 0, Math.PI * 2); g.fill();
    }
    g.globalAlpha = 1;
    const txt = t(`live.voice.${sc.voice}`);
    if (sc.voice !== lastVoice) { lastVoice = sc.voice; stateEl.textContent = txt; }
    return sc;
  }

  function frame(ts) {
    raf = 0;
    if (destroyed || document.hidden) return;
    if (!card.isConnected) { destroy(); return; }
    M.prune(state, ts);
    const sc = draw(ts);
    if (sc.active || state.pending.length) raf = requestAnimationFrame(frame);       // sleeps when nothing is lit
  }
  function wake() { if (!raf && !document.hidden && !destroyed) raf = requestAnimationFrame(frame); }

  // a hidden tab has no business holding a subscriber slot or a frame loop
  function onVis() {
    if (document.hidden) { feed.stop(); cancelAnimationFrame(raf); raf = 0; }
    else if (!destroyed) { feed.start(); wake(); }
  }
  document.addEventListener('visibilitychange', onVis);
  const watchdog = setInterval(() => { if (!card.isConnected) destroy(); }, 2000);   // leaving the Home only detaches it
  function destroy() {
    if (destroyed) return;
    destroyed = true;
    feed.stop(); cancelAnimationFrame(raf); clearInterval(watchdog); clearTimeout(timer);
    document.removeEventListener('visibilitychange', onVis);
  }
  if (!document.hidden) feed.start();
  return { destroy };
}
