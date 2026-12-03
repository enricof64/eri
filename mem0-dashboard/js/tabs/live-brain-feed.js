// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Live Brain View — the one place that talks to the live bus (SPEC §221). Used by the Graph tab's overlay (live-brain.js,
 * 2D and 3D) and by the small card on the Home (live-mini.js): the same status check, the same stream, the same back-off, so
 * the two never drift apart. Nothing here knows about drawing.
 *
 * `GET /assist/v1/brain/live/status` says whether the owner's bus is on (BRAIN_LIVE); only then is the EventSource opened
 * (`GET /assist/v1/brain/live`, owner only, one slot per stream on the server). A 404/429 closes an EventSource for good, so the
 * reconnect is by hand with a capped exponential delay. Events are handed to `onEvent` as parsed JSON, untouched.
 *
 * Injectable `assist`, `EventSource`, `setTimeout` so the rules (off → no stream, retry, stop on hidden) run under node.
 */
export const LIVE_URL = '/assist/v1/brain/live';

/**
 * @param {{assist: Function, onEvent: (ev:any)=>void, onStatus?: (key:string)=>void, wanted?: ()=>boolean,
 *          EventSource?: any, timers?: {set: Function, clear: Function}, url?: string}} o
 */
export function createFeed(o) {
  const ES = o.EventSource || (typeof EventSource !== 'undefined' ? EventSource : null);
  const timers = o.timers || { set: (f, ms) => setTimeout(f, ms), clear: id => clearTimeout(id) };
  const wanted = o.wanted || (() => true);
  const status = k => { try { o.onStatus?.(k); } catch { /* a UI callback must not break the stream */ } };
  let es = null, retry = 0, retryTimer = 0, gen = 0;

  function closeSource(bump = true) {
    if (bump) gen++;
    timers.clear(retryTimer); retryTimer = 0;
    if (es) { es.close(); es = null; }
  }
  function scheduleRetry(g) {
    timers.clear(retryTimer);
    const wait = Math.min(30000, 1000 * 2 ** Math.min(retry++, 5));
    retryTimer = timers.set(() => { if (g === gen && wanted()) start(); }, wait);
  }
  function openSource(g) {
    closeSource(false);
    es = new ES(o.url || LIVE_URL, { withCredentials: true });
    es.addEventListener('open', () => { retry = 0; status('live.status_live'); });
    es.addEventListener('brain', e => {
      let ev = null;
      try { ev = JSON.parse(e.data); } catch { return; }
      o.onEvent(ev);
    });
    es.addEventListener('error', () => {
      // A non-200 (404 off, 429 too many streams) closes the EventSource for good: reconnect by hand.
      if (es && es.readyState === ES.CLOSED) { closeSource(false); status('live.status_reconnecting'); scheduleRetry(g); }
      else status('live.status_reconnecting');
    });
  }
  async function start() {
    const g = ++gen;
    status('live.status_connecting');
    let st = null;
    try { st = await o.assist('/v1/brain/live/status', { space: false }); } catch { st = null; }
    if (g !== gen || !wanted()) return;
    if (!st) { status('live.status_unreachable'); scheduleRetry(g); return; }
    if (!st.enabled) { status('live.status_off'); return; }
    openSource(g);
  }
  return { start, stop: closeSource, get isOpen() { return !!es; } };
}
