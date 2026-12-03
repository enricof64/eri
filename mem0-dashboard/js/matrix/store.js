// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure room store of the web Messaggi view: applies /sync responses and /messages pages, maps bridged rooms to
 * channels, builds the message view-models. No DOM, no network, no storage. Message text only ever lives in this
 * in-memory object; it is dropped on sign-out.
 */

export function newState(userId) { return { userId, since: '', rooms: new Map() }; }

function room(state, id) {
  let r = state.rooms.get(id);
  if (!r) {
    r = { id, name: '', avatar: '', members: new Map(), heroes: [], bridge: null, encrypted: false, isSpace: false,
      notif: 0, highlight: 0, markedUnread: false, tags: {}, timeline: [], prevBatch: '', receipts: new Map(), reactions: 0 };
    state.rooms.set(id, r);
  }
  return r;
}

function applyState(r, ev) {
  const c = ev.content || {};
  switch (ev.type) {
    case 'm.room.name': r.name = typeof c.name === 'string' ? c.name : ''; break;
    case 'm.room.avatar': r.avatar = typeof c.url === 'string' ? c.url : ''; break;
    case 'm.room.encryption': r.encrypted = true; break;
    case 'm.room.create': r.isSpace = c.type === 'm.space'; break;
    case 'm.bridge': case 'uk.half-shot.bridge': {
      const id = c.protocol && c.protocol.id;
      if (id) r.bridge = { protocol: String(id), name: String((c.protocol && c.protocol.displayname) || ''), bot: String(c.bridgebot || ''), channel: String((c.channel && c.channel.id) || '') };
      break;
    }
    case 'm.room.member':
      if (c.membership === 'join' || c.membership === 'invite') r.members.set(ev.state_key, { name: typeof c.displayname === 'string' ? c.displayname : '', avatar: typeof c.avatar_url === 'string' ? c.avatar_url : '' });
      else r.members.delete(ev.state_key);
      break;
    default:
  }
}

function addTimeline(r, ev, { prepend = false } = {}) {
  if (!ev || !ev.event_id) return;
  const txn = ev.unsigned && ev.unsigned.transaction_id;
  const i = r.timeline.findIndex(e => e.event_id === ev.event_id || (txn && e.local && e.txn === txn));
  if (i >= 0) { if (r.timeline[i].local) r.timeline[i] = ev; return; }   // our echo becomes the real event
  if (ev.type === 'm.room.redaction') { markRedacted(r, ev.redacts || (ev.content && ev.content.redacts)); return; }
  if (ev.type === 'm.reaction') { r.reactions++; return; }
  if (ev.type !== 'm.room.message' && ev.type !== 'm.room.encrypted' && ev.type !== 'm.sticker') return;
  if (prepend) r.timeline.unshift(ev); else r.timeline.push(ev);
}
function markRedacted(r, id) { if (id) r.redacted = new Set([...(r.redacted || []), id]); }

export function applySync(state, resp) {
  if (!resp || typeof resp !== 'object') return state;
  for (const ev of (resp.account_data && resp.account_data.events) || []) if (ev.type === 'm.direct') state.direct = ev.content || {};
  const join = (resp.rooms && resp.rooms.join) || {};
  for (const [id, j] of Object.entries(join)) {
    const r = room(state, id);
    for (const ev of (j.state && j.state.events) || []) applyState(r, ev);
    const tl = (j.timeline && j.timeline.events) || [];
    for (const ev of tl) { if (ev.state_key !== undefined) applyState(r, ev); addTimeline(r, ev); }
    if (j.timeline && j.timeline.prev_batch && !r.prevBatch) r.prevBatch = j.timeline.prev_batch;
    if (j.summary && Array.isArray(j.summary['m.heroes'])) r.heroes = j.summary['m.heroes'].filter(h => typeof h === 'string');
    const n = j.unread_notifications || {};
    if (n.notification_count !== undefined) r.notif = Number(n.notification_count) || 0;
    if (n.highlight_count !== undefined) r.highlight = Number(n.highlight_count) || 0;
    for (const ev of (j.account_data && j.account_data.events) || []) {
      if (ev.type === 'm.marked_unread' || ev.type === 'com.famedly.marked_unread') r.markedUnread = !!(ev.content && ev.content.unread);
      if (ev.type === 'm.tag') r.tags = (ev.content && ev.content.tags) || {};
    }
    for (const ev of (j.ephemeral && j.ephemeral.events) || []) if (ev.type === 'm.receipt') {
      for (const [eventId, byType] of Object.entries(ev.content || {})) for (const u of Object.keys((byType && byType['m.read']) || {})) r.receipts.set(u, eventId);
    }
  }
  for (const id of Object.keys((resp.rooms && resp.rooms.leave) || {})) state.rooms.delete(id);
  if (resp.next_batch) state.since = resp.next_batch;
  return state;
}

/** One /messages page (dir=b: newest first) goes in front of the timeline; returns false when there is no more. */
export function applyMessagesPage(state, roomId, page) {
  const r = room(state, roomId);
  for (const ev of ((page && page.state) || [])) applyState(r, ev);
  for (const ev of ((page && page.chunk) || [])) addTimeline(r, ev, { prepend: true });
  r.timeline.sort((a, b) => (a.origin_server_ts || 0) - (b.origin_server_ts || 0));
  r.prevBatch = (page && page.end) || '';
  return !!r.prevBatch;
}

/** Local echo of an outgoing message (status sending), replaced by the real event when the sync brings it. */
export function addLocalEcho(state, roomId, content, txn, now = Date.now()) {
  const r = room(state, roomId);
  r.timeline.push({ event_id: `~${txn}`, local: true, txn, status: 'sending', type: 'm.room.message', sender: state.userId, origin_server_ts: now, content });
}
export function settleLocal(state, roomId, txn, eventId) {
  const r = state.rooms.get(roomId); const e = r && r.timeline.find(x => x.local && x.txn === txn);
  if (!e) return; if (eventId) { e.status = 'sent'; e.sent_id = eventId; } else e.status = 'failed';
}
export function dropLocal(state, roomId, txn) { const r = state.rooms.get(roomId); if (r) r.timeline = r.timeline.filter(x => !(x.local && x.txn === txn)); }
export function retryLocal(state, roomId, txn) { const r = state.rooms.get(roomId); const e = r && r.timeline.find(x => x.local && x.txn === txn); if (e) e.status = 'sending'; return e ? e.content : null; }
export function removeEvent(state, roomId, eventId) { const r = state.rooms.get(roomId); if (r) markRedacted(r, eventId); }

// ── channel mapping (same rules as the phone app: protocol.id, then bridge name / bot) ──
export function channelOfRoom(r) {
  const b = r.bridge;
  if (!b) return 'matrix';
  const id = b.protocol.toLowerCase();
  if (id === 'whatsapp') return 'whatsapp';
  if (id === 'gmessages' || id === 'gmessages-rcs' || id === 'gmessages-sms') return 'sms';
  if (id === 'instagram' || b.name.trim().toLowerCase() === 'instagram') return 'instagram';
  const bot = (b.bot.replace(/^@/, '').split(':')[0] || '').toLowerCase();
  if (bot === 'instagrambot' || bot === 'instagram') return 'instagram';
  return 'matrix';
}

const isBot = uid => /bot(:|$)/i.test(String(uid).replace(/^@/, '')) ;

/** Which rooms the list shows: bridged portals and real chats; not spaces, not WhatsApp status, not a bridge-bot DM. */
export function isListed(r, userId) {
  if (r.isSpace) return false;
  if (r.bridge) return !/status@broadcast/.test(r.bridge.channel) && !r.bridge.channel.startsWith('status');
  const others = [...r.members.keys()].filter(u => u !== userId);
  if (others.some(isBot)) return false;
  return others.length > 0 && (r.timeline.length > 0 || !!r.name);
}

const OWN_SUFFIX = /\s*\((WA|SMS|RCS|IG|Instagram)\)\s*$/i;
export function roomName(r, userId) {
  if (r.name) return r.name.replace(OWN_SUFFIX, '').trim();
  const other = (r.heroes.length ? r.heroes : [...r.members.keys()]).filter(u => u !== userId)[0];
  if (other) { const m = r.members.get(other); return (m && m.name) || other.replace(/^@/, '').split(':')[0]; }
  return '';
}
/** Avatar mxc of the room (a bridged DM portal carries the contact's picture); else the other member's. */
export function roomAvatar(r, userId) {
  if (r.avatar) return r.avatar;
  const other = [...r.members.entries()].find(([u]) => u !== userId);
  return (other && other[1].avatar) || '';
}

// ── message view-models ──
const MEDIA = { 'm.image': 'image', 'm.video': 'video', 'm.audio': 'audio', 'm.file': 'file' };
export function stripReplyFallback(body) {
  const lines = String(body || '').split('\n');
  if (!lines[0].startsWith('> ')) return String(body || '');
  let i = 0; while (i < lines.length && lines[i].startsWith('>')) i++;
  if (lines[i] === '') i++;
  return lines.slice(i).join('\n');
}
function clip(s, n = 90) { const a = Array.from(String(s || '').replace(/\s+/g, ' ').trim()); return a.length > n ? a.slice(0, n).join('') + '…' : a.join(''); }

export function messageKind(ev) {
  if (ev.type === 'm.room.encrypted') return 'encrypted';
  if (ev.type === 'm.sticker') return 'image';
  const c = ev.content || {};
  if (c.msgtype === 'm.audio') return c['org.matrix.msc3245.voice'] !== undefined ? 'voice' : 'audio';
  if (MEDIA[c.msgtype]) return MEDIA[c.msgtype];
  if (c.msgtype === 'm.notice') return 'notice';
  if (c.msgtype === 'm.text' || c.msgtype === 'm.emote') return 'text';
  return 'other';
}

/** Applies m.replace edits and redactions, returns the ordered view-models. `names` resolves sender -> display name. */
export function viewMessages(r, userId, now = Date.now()) {
  const redacted = r.redacted || new Set();
  const edits = new Map();
  for (const ev of r.timeline) {
    const rel = ev.content && ev.content['m.relates_to'];
    if (rel && rel.rel_type === 'm.replace' && rel.event_id && ev.sender && ev.content['m.new_content']) edits.set(rel.event_id, { sender: ev.sender, c: ev.content['m.new_content'] });
  }
  const byId = new Map(r.timeline.map(e => [e.event_id, e]));
  const out = [];
  for (const ev of r.timeline) {
    const c = ev.content || {};
    const rel = c['m.relates_to'];
    if (rel && rel.rel_type === 'm.replace') continue;
    const id = ev.local && ev.sent_id ? ev.sent_id : ev.event_id;
    if (redacted.has(id) || redacted.has(ev.event_id)) continue;
    const kind = messageKind(ev);
    if (kind === 'other' && !c.body) continue;
    const ed = edits.get(ev.event_id);
    const cc = ed && ed.sender === ev.sender ? ed.c : c;
    const replyId = rel && rel['m.in_reply_to'] && rel['m.in_reply_to'].event_id;
    let reply = null;
    if (replyId) {
      const t = byId.get(replyId);
      reply = { id: replyId, sender: t ? senderName(r, t.sender) : '', text: t ? previewOf(t) : '' };
    }
    const info = cc.info || c.info || {};
    out.push({
      id, eventId: ev.event_id, txn: ev.txn || '', sender: ev.sender, senderName: senderName(r, ev.sender),
      direction: ev.sender === userId ? 'out' : 'in', ts_ms: ev.origin_server_ts || now, kind,
      body: kind === 'encrypted' || kind === 'other' ? '' : (replyId ? stripReplyFallback(cc.body) : String(cc.body || '')),
      mxc: typeof c.url === 'string' ? c.url : '', thumbMxc: (info.thumbnail_url && typeof info.thumbnail_url === 'string') ? info.thumbnail_url : '',
      mime: String(info.mimetype || ''), size: Number(info.size) || 0, durationMs: Number(info.duration || (c['org.matrix.msc1767.audio'] || {}).duration) || 0,
      filename: String(c.filename || c.body || ''), reply, edited: !!ed, status: ev.local ? ev.status : 'sent',
      read: false,
    });
  }
  // read receipts: an outgoing message is read when another member's receipt points at it or at a later one
  const idx = new Map(out.map((m, i) => [m.eventId, i]));
  idx.forEach((i, eid) => { if (out[i].id !== eid) idx.set(out[i].id, i); });
  let maxRead = -1;
  for (const [u, eid] of r.receipts) if (u !== userId && idx.has(eid)) maxRead = Math.max(maxRead, idx.get(eid));
  out.forEach((m, i) => { if (m.direction === 'out' && m.status === 'sent' && i <= maxRead) m.read = true; });
  return out;
}
function senderName(r, uid) { const m = r.members.get(uid); return (m && m.name) || String(uid || '').replace(/^@/, '').split(':')[0]; }
function previewOf(ev) {
  const k = messageKind(ev);
  if (k === 'text' || k === 'notice') return clip(stripReplyFallback((ev.content || {}).body));
  return k;   // image / voice / file ... the view maps it to a label
}

export function lastPreview(r, userId) {
  const msgs = viewMessages(r, userId);
  const m = msgs[msgs.length - 1];
  return m ? { kind: m.kind, text: clip(m.body), ts_ms: m.ts_ms, mine: m.direction === 'out' } : { kind: 'text', text: '', ts_ms: 0, mine: false };
}

export function unreadOf(r) { return r.notif > 0 ? r.notif : (r.markedUnread ? 1 : 0); }

/** The list model: one row per listed room, newest first, with channel filter + text filter + per-channel counts. */
export function listModel(state, { channel = 'all', q = '' } = {}) {
  const uid = state.userId; const needle = String(q || '').trim().toLowerCase();
  const rows = [];
  for (const r of state.rooms.values()) {
    if (!isListed(r, uid)) continue;
    const p = lastPreview(r, uid);
    rows.push({ id: r.id, key: r.id, name: roomName(r, uid), avatar: roomAvatar(r, uid), channel: channelOfRoom(r), unread: unreadOf(r),
      highlight: r.highlight > 0, encrypted: r.encrypted, last_ts_ms: p.ts_ms, last_kind: p.kind, last_body: p.text, last_direction: p.mine ? 'out' : 'in',
      pinned: !!(r.tags && r.tags['m.favourite']), archived: !!(r.tags && r.tags['u.eri.archived']) });
  }
  const counts = { all: 0 };
  for (const x of rows) if (!x.archived) { counts.all++; counts[x.channel] = (counts[x.channel] || 0) + 1; }
  const shown = rows.filter(x => !x.archived && (channel === 'all' || x.channel === channel)
    && (!needle || x.name.toLowerCase().includes(needle) || x.last_body.toLowerCase().includes(needle)));
  shown.sort((a, b) => (b.pinned - a.pinned) || (b.last_ts_ms - a.last_ts_ms));
  return { rows: shown, counts, unread: rows.reduce((s, x) => s + (x.archived ? 0 : x.unread), 0) };
}

/** Image/audio/video bytes are only shown when the leading bytes agree with a known media container. */
export function sniffMedia(bytes) {
  const b = bytes || new Uint8Array(0);
  const at = (i, s) => [...s].every((ch, k) => b[i + k] === ch.charCodeAt(0));
  if (b[0] === 0x89 && at(1, 'PNG')) return 'image/png';
  if (b[0] === 0xff && b[1] === 0xd8) return 'image/jpeg';
  if (at(0, 'GIF8')) return 'image/gif';
  if (at(0, 'RIFF') && at(8, 'WEBP')) return 'image/webp';
  if (at(0, 'OggS')) return 'audio/ogg';
  if (b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return 'video/webm';
  if (at(4, 'ftyp')) return 'video/mp4';
  if (at(0, 'ID3') || (b[0] === 0xff && (b[1] & 0xe0) === 0xe0)) return 'audio/mpeg';
  return '';
}
