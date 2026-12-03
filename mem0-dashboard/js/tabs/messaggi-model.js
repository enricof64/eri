// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers of the Messaggi reply box (SPEC 440). No DOM, no network. */

/** Only a person's number can be answered: 9 digits. `s:` short codes and `a:` sender names cannot. */
export function replyable(key) { return /^\d{9}$/.test(String(key || '')); }

/** One id per composed message: a retry of the SAME send reuses it, so the server sends once. */
export function newClientId(rand = () => Math.random().toString(36).slice(2)) {
  return `w${Date.now().toString(36)}${rand()}${rand()}`.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64).padEnd(8, '0');
}

const KNOWN = ['sms.bridge_disconnected', 'sms.no_room', 'sms.room_ambiguous', 'sms.not_replyable', 'sms.send_disabled',
  'sms.not_configured', 'sms.token_mismatch', 'sms.no_conversation', 'sms.in_progress', 'sms.empty', 'unavailable'];

/** i18n key for a failed send; anything unknown is a generic failure (the server text is never shown). */
export function sendErrorKey(code) {
  return KNOWN.includes(code) ? `tab.messaggi.err.${code.replace('sms.', '')}` : 'tab.messaggi.err.generic';
}

/** Can the box be shown? `cap` is GET /v1/messaging/send-status; any failure means no. */
export function canReply(key, cap) { return replyable(key) && !!(cap && cap.available); }

// ── Conversation UI model (web Messages, phase 1/2). Pure: no DOM, no network, no storage. ──────────

/** Channels the web knows. `live` = a backend source the web may call today; the rest are listed, never faked.
 *  `send`: 'bridge' = POST /v1/messaging/send (SPEC 440); null = no route the web may call. */
export const CHANNELS = Object.freeze({
  sms: { id: 'sms', icon: 'chat', live: true, send: 'bridge', hue: 3 },
  whatsapp: { id: 'whatsapp', icon: 'chat_bubble', live: false, send: null, hue: 4 },
  matrix: { id: 'matrix', icon: 'forum', live: false, send: null, hue: 5 },
  instagram: { id: 'instagram', icon: 'image', live: false, send: null, hue: 6 },
});

export function channelOf(conv) { return CHANNELS[conv && conv.channel] ? conv.channel : 'sms'; }

/** What can be done on a conversation. Everything not backed by a route the web may call is false,
 *  with a reason code (i18n `tab.messaggi.cap.<reason>`). */
export function channelCaps(conv, sendCap) {
  const ch = CHANNELS[channelOf(conv)];
  const key = conv && conv.key;
  const read = !!ch.live;
  const send = ch.send === 'bridge' ? canReply(key, sendCap) : false;
  let reason = '';
  if (!read) reason = 'no_source';
  else if (!send) reason = replyable(key) ? 'send_off' : 'not_replyable';
  return { read, send, quote: false, voice: false, attach: false, reason };
}

/** Stable palette slot 0..7 from any string (FNV-1a): the same contact keeps its colour. */
export function hueSlot(s) {
  let h = 0x811c9dc5;
  for (const ch of String(s || '')) { h ^= ch.codePointAt(0); h = Math.imul(h, 0x01000193) >>> 0; }
  return h % 8;
}

export function displayName(conv) { return String((conv && (conv.name || conv.address || conv.key)) || ''); }

/** Up to two letters of a NAME; a number or a short code has none (the view shows a person icon). */
export function initials(conv) {
  const words = displayName(conv).split(/[\s._-]+/).filter(w => /^\p{L}/u.test(w));
  if (!words.length) return '';
  const first = Array.from(words[0])[0];
  const last = words.length > 1 ? Array.from(words[words.length - 1])[0] : '';
  return (first + last).toUpperCase();
}

export function sortConversations(convs) {
  return [...(convs || [])].sort((a, b) => (b.last_ts_ms || 0) - (a.last_ts_ms || 0));
}

/** Case-insensitive filter on the name/number and the last message. */
export function filterConversations(convs, q) {
  const n = String(q || '').trim().toLowerCase();
  if (!n) return convs || [];
  return (convs || []).filter(c => displayName(c).toLowerCase().includes(n) || String(c.last_body || '').toLowerCase().includes(n));
}

const pad = v => String(v).padStart(2, '0');
export function dayKey(ms) { const d = new Date(ms); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }

/** Oldest first, grouped per local day; inside a day, `first`/`last` mark runs of the same direction within 5 min
 *  (the bubble corner and the time are drawn from them). */
export function groupThread(messages) {
  const sorted = [...(messages || [])].sort((a, b) => (a.ts_ms || 0) - (b.ts_ms || 0));
  const days = [];
  for (const m of sorted) {
    const k = dayKey(m.ts_ms);
    let day = days[days.length - 1];
    if (!day || day.key !== k) { day = { key: k, ts_ms: m.ts_ms, items: [] }; days.push(day); }
    day.items.push({ ...m, first: true, last: true });
  }
  for (const day of days) {
    day.items.forEach((m, i) => {
      const prev = day.items[i - 1]; const next = day.items[i + 1];
      m.first = !(prev && prev.direction === m.direction && m.ts_ms - prev.ts_ms < 300000);
      m.last = !(next && next.direction === m.direction && next.ts_ms - m.ts_ms < 300000);
    });
  }
  return days;
}

/** Split a body into text and http(s) links. Anything else (javascript:, data:, bare www) stays text. The caller escapes every piece. */
export function linkify(text) {
  const out = []; const s = String(text == null ? '' : text);
  const re = /https?:\/\/[^\s<>"'`]+/gi; let last = 0; let m;
  while ((m = re.exec(s))) {
    let url = m[0]; const trail = (url.match(/[).,;:!?]+$/) || [''])[0];
    if (trail) url = url.slice(0, -trail.length);
    let ok = false;
    try { const u = new URL(url); ok = (u.protocol === 'http:' || u.protocol === 'https:') && !!u.hostname; } catch { ok = false; }
    if (!ok) continue;
    if (m.index > last) out.push({ t: 'text', v: s.slice(last, m.index) });
    out.push({ t: 'link', v: url, href: url });
    last = m.index + url.length;
    re.lastIndex = last;
  }
  if (last < s.length) out.push({ t: 'text', v: s.slice(last) });
  return out;
}

/** Newest-first mem0 search hits -> one row per conversation (so the list filter and the server search agree). */
export function hitsToConversations(hits) {
  const seen = new Map();
  for (const h of hits || []) if (!seen.has(h.key)) seen.set(h.key, { key: h.key, address: h.address, last_direction: h.direction, last_body: h.body, last_ts_ms: h.ts_ms, channel: 'sms' });
  return [...seen.values()];
}

/** The homeserver origin the dashboard was configured with (config.js), '' = Matrix off (the SMS-copy view is used). */
export function homeserverFromConfig(cfg) {
  try { const u = new URL(String((cfg && cfg.matrixHomeserver) || '')); return /^https?:$/.test(u.protocol) && !u.username && !u.password ? u.origin : ''; } catch { return ''; }
}
