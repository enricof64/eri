// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The channel OUT of an OpenUI card (#354): the ONLY messages the dashboard
 * accepts from an artifact frame. Pure helpers (unit-tested in node) plus
 * the listener; the panel (artifacts-panel.js) never posts anything back.
 *
 * A card's own script (render.py UI_BOOT, nonce'd) sends
 * `{eri: 'card/1', type: 'followup', text}` when a follow-up is tapped and
 * `{eri: 'card/1', type: 'action', id, form}` when an action is. A message is
 * used only if ALL of these hold:
 * - it comes from THE frame of the artifact shown now (`event.source`), and
 *   that artifact is a `ui` card — never an `html` artifact, which runs the
 *   model's own script;
 * - its origin is `'null'`: the viewer is sandboxed without
 *   `allow-same-origin`, so anything else did not come from it;
 * - its shape is exactly the schema below (no extra keys), the text is at
 *   most MAX_TEXT characters AND is one of the follow-ups frozen with the
 *   card by the server (`followups` in the artifact content); an action's id
 *   is one of the card's frozen `actions`, its form at most MAX_FIELDS short
 *   strings;
 * - the limiter lets it through (one per second, six per minute).
 * A follow-up then goes into the chat as if the person had typed it. An
 * action only becomes a request to the server (`POST …/action`), which checks
 * it all again and turns it into an approval: the card never runs anything.
 *
 * Cards shown INSIDE the messages (inline-cards.js) are many frames at once:
 * each one is registered with the artifact and version it was created for
 * (`createFrameRegistry`), and a message is checked against the card of the
 * frame that sent it — never against another message's card. Those frames
 * also send `{eri, type: 'size', h}` (their height, an integer up to
 * MAX_REPORTED_H): used only to size that frame, never limited by the
 * follow-up/action limiter and never needing the card's lists.
 */

export const CARD_PROTOCOL = 'card/1';
export const MAX_TEXT = 300;
export const MIN_INTERVAL_MS = 1000;
export const MAX_PER_MINUTE = 6;
export const MAX_FIELDS = 4;
export const MAX_FIELD = 200;
export const MAX_REPORTED_H = 20000;

const norm = s => String(s).replace(/\s+/g, ' ').trim();

/** The follow-ups frozen in a `ui` artifact's content (JSON), [] when none. */
export function followupsOf(content) {
  try {
    const f = JSON.parse(content || '{}').followups;
    return Array.isArray(f) ? f.filter(x => typeof x === 'string').map(norm).slice(0, 4) : [];
  } catch { return []; }
}

/** The ids of the actions frozen in a `ui` artifact's content, [] when none. */
export function actionsOf(content) {
  try {
    const a = JSON.parse(content || '{}').actions;
    return Array.isArray(a) ? a.map(x => x && x.id).filter(id => typeof id === 'string' && /^a[1-9]\d?$/.test(id)) : [];
  } catch { return []; }
}

/** A validated message from a card frame, or null. */
export function parseCardMessage(data, { followups = [], actions = [] } = {}) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  if (data.eri !== CARD_PROTOCOL) return null;
  const keys = Object.keys(data);
  if (data.type === 'followup') {
    if (keys.length !== 3 || keys.some(k => !['eri', 'type', 'text'].includes(k))) return null;
    if (typeof data.text !== 'string' || data.text.length > MAX_TEXT) return null;
    const text = norm(data.text);
    if (!text || !followups.includes(text)) return null;
    return { type: 'followup', text };
  }
  if (data.type === 'size') {
    if (keys.length !== 3 || keys.some(k => !['eri', 'type', 'h'].includes(k))) return null;
    if (!Number.isInteger(data.h) || data.h < 1 || data.h > MAX_REPORTED_H) return null;
    return { type: 'size', h: data.h };
  }
  if (data.type === 'action') {
    if (keys.length !== 4 || keys.some(k => !['eri', 'type', 'id', 'form'].includes(k))) return null;
    if (typeof data.id !== 'string' || !/^a[1-9]\d?$/.test(data.id) || !actions.includes(data.id)) return null;
    const f = data.form;
    if (!f || typeof f !== 'object' || Array.isArray(f)) return null;
    const fk = Object.keys(f);
    if (fk.length > MAX_FIELDS) return null;
    const form = {};
    for (const k of fk) {
      if (!/^[a-z_]{1,20}$/.test(k) || typeof f[k] !== 'string' || f[k].length > MAX_FIELD) return null;
      form[k] = f[k];
    }
    return { type: 'action', id: data.id, form };
  }
  return null;
}

/** true when one more message may pass now (`now` injectable for tests). */
export function createLimiter({ now = () => Date.now(), minMs = MIN_INTERVAL_MS, perMinute = MAX_PER_MINUTE } = {}) {
  const hits = [];
  return () => {
    const t = now();
    while (hits.length && t - hits[0] >= 60000) hits.shift();
    if (hits.length && t - hits[hits.length - 1] < minMs) return false;
    if (hits.length >= perMinute) return false;
    hits.push(t);
    return true;
  };
}

/**
 * The frames of the cards shown inside the messages, each bound to the
 * artifact and version it was created for. `lookup(source)`: the entry of the
 * frame whose window sent a message, or null (unknown or no longer on the page).
 */
export function createFrameRegistry() {
  const byWin = new WeakMap();
  return {
    add(frame, { id, version }) {
      if (frame && frame.contentWindow) byWin.set(frame.contentWindow, { frame, type: 'ui', id, version });
    },
    lookup(source) {
      const e = source ? byWin.get(source) : null;
      return e && e.frame.isConnected !== false && e.frame.contentWindow === source ? e : null;
    },
  };
}

/**
 * Listen for card messages. `current(source)` returns the artifact of the
 * frame that may have sent it: `{frame, type, id, version, card: () =>
 * Promise<{followups, actions}>}` or null (the panel: the one shown now; the
 * messages: the registered frame of that window). `onSize(h, at)`: a card's
 * reported height. Returns the function that stops listening.
 */
export function listenCardFrames({ win = window, current, onMessage, onSize, limiter = createLimiter() }) {
  const handler = async e => {
    const c = current(e.source);
    if (!c || c.type !== 'ui' || !c.frame || e.source !== c.frame.contentWindow) return;
    if (e.origin !== 'null') return;
    if (e.data && e.data.type === 'size') {
      const s = parseCardMessage(e.data);
      if (s && onSize) onSize(s.h, { id: c.id, version: c.version, frame: c.frame });
      return;
    }
    let card;
    try { card = await c.card(); } catch { return; }
    const now = current(e.source);
    // the panel may have moved on (or the message re-rendered) while the list was loading
    if (!now || now.frame !== c.frame || now.id !== c.id || now.version !== c.version) return;
    const m = parseCardMessage(e.data, card || {});
    if (!m || m.type === 'size' || !limiter()) return;
    onMessage(m, { id: c.id, version: c.version });
  };
  win.addEventListener('message', handler);
  return () => win.removeEventListener('message', handler);
}
