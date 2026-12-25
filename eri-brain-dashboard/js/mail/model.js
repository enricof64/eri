// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (SPEC §941.6), the pure side: state and reducers, smart views, badges, thread grouping, labels, link
 * segments. No DOM (one pure import, `safe-text.js`): the node tests drive it directly. Mail text is DATA: nothing here builds HTML.
 */

/** The smart views of the sidebar (SPEC §941.6.1): the §820 triage labels as saved filters. `agg` = needs the store. */
import { cleanText } from './safe-text.js';

export const VIEWS = [
  { id: 'people', agg: false }, { id: 'needs_reply', agg: true }, { id: 'transactional', agg: false },
  { id: 'notification', agg: false }, { id: 'newsletter', agg: false }, { id: 'promo', agg: false },
  { id: 'spam', agg: false }, { id: 'unknown', agg: false }, { id: 'attachments', agg: false }, { id: 'unread', agg: false },
];

export function initialState() {
  return { mailboxes: null, error: '', mailbox: '', container: 'INBOX', view: '', query: '', unread: false,
    folders: null, items: [], next: null, source: '', unavailable: '', loading: false, status: null,
    selected: '', thread: null, openIds: [], pane: 'list', changes: 0 };
}

/** One reducer for the whole page. `a.type` names what happened; unknown types change nothing. */
export function reduce(s, a) {
  switch (a.type) {
    case 'mailboxes': {
      const list = a.mailboxes || [];
      const keep = list.some(m => m.id === s.mailbox) ? s.mailbox : (list.find(m => m.supported && m.owner_kind !== 'agent') || list.find(m => m.supported) || list[0] || {}).id || '';
      return { ...s, mailboxes: list, mailbox: keep, error: '' };
    }
    case 'error': return { ...s, error: a.error || 'error', loading: false };
    case 'select-mailbox':
      return a.id === s.mailbox ? s : { ...s, mailbox: a.id, container: 'INBOX', view: '', query: '', unread: false, folders: null,
        items: [], next: null, source: '', unavailable: '', selected: '', thread: null, openIds: [], pane: 'list', changes: 0, status: null };
    case 'select-container': return { ...s, container: a.id, view: '', query: '', items: [], next: null, selected: '', thread: null, pane: 'list' };
    case 'select-view': return { ...s, view: a.id, query: '', items: [], next: null, selected: '', thread: null, pane: 'list' };
    case 'query': return { ...s, query: a.query, view: '', items: [], next: null, selected: '', thread: null, pane: 'list' };
    case 'unread': return { ...s, unread: !!a.on, items: [], next: null };
    case 'loading': return { ...s, loading: true };
    case 'folders': return { ...s, folders: a.folders };
    case 'list': {
      const items = a.append ? [...s.items, ...a.items.filter(i => !s.items.some(x => x.id === i.id))] : a.items;
      return { ...s, items, next: a.next || null, source: a.source || '', unavailable: a.unavailable || '', loading: false,
        status: a.status || s.status };
    }
    case 'open': return { ...s, selected: a.id, thread: null, openIds: [], pane: 'thread' };
    case 'thread': return s.selected !== a.forId ? s : { ...s, thread: a.thread };
    case 'expand': return { ...s, openIds: s.openIds.includes(a.id) ? s.openIds : [...s.openIds, a.id] };
    case 'message-text': {
      if (!s.thread) return s;
      return { ...s, thread: { ...s.thread, messages: s.thread.messages.map(m => (m.id === a.message.id ? { ...m, ...a.message } : m)) } };
    }
    case 'pane': return { ...s, pane: a.pane };
    case 'back': return { ...s, pane: s.pane === 'thread' ? 'list' : s.pane === 'list' ? 'sidebar' : 'sidebar' };
    case 'changes': return { ...s, changes: a.cursor, status: a.status || s.status };
    default: return s;
  }
}

/** The query of the list call for the current state. */
export function listParams(s, cursor) {
  const p = { container: s.query ? undefined : s.container, view: s.view || undefined, q: s.query || undefined, unread: s.unread, cursor: cursor || undefined, limit: 50 };
  if (s.query && s.container !== 'INBOX') p.container = s.container;
  return p;
}

/** Sender line of a row: the name, else the address; the person's own mail reads «To: …» (translated by the caller). */
export function senderLabel(item) {
  const f = (item && item.from) || {};
  return cleanText(f.name || f.addr || '').trim();
}

/** A short date: today = time, this year = day and month, else the year too. `lang` is a BCP-47 tag. */
export function dateLabel(iso, now = new Date(), lang = 'en') {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return '';
  const sameDay = d.toDateString() === now.toDateString();
  try {
    if (sameDay) return new Intl.DateTimeFormat(lang, { hour: '2-digit', minute: '2-digit' }).format(d);
    if (d.getFullYear() === now.getFullYear()) return new Intl.DateTimeFormat(lang, { day: 'numeric', month: 'short' }).format(d);
    return new Intl.DateTimeFormat(lang, { day: 'numeric', month: 'short', year: 'numeric' }).format(d);
  } catch { return iso.slice(0, 10); }
}

export function sizeLabel(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export const isUnread = item => !(item.flags || []).includes('seen');

/** File types that can run programs: the download asks for a confirmation that names the risk (SPEC §941.6.4). */
const RISKY = new Set(['exe', 'scr', 'bat', 'cmd', 'com', 'msi', 'js', 'jse', 'vbs', 'vbe', 'wsf', 'ps1', 'jar', 'apk', 'dmg', 'app', 'lnk', 'hta', 'cpl', 'reg', 'sh', 'bin', 'pkg', 'iso', 'docm', 'xlsm', 'pptm']);
export function isRisky(name) {
  const m = /\.([A-Za-z0-9]{1,8})$/.exec(String(name || ''));
  return !!m && RISKY.has(m[1].toLowerCase());
}

/** Can the browser show this attachment inline? An image or a PDF (the server decides for real: 404 means download). */
export function previewable(att) {
  const mime = String((att && att.mime) || '').toLowerCase();
  return (mime.startsWith('image/') && mime !== 'image/svg+xml') || mime === 'application/pdf';
}

/**
 * The badges of a mailbox in the sidebar (SPEC §941.3.6, §941.5D): where the mail is kept, how much of a client ERI is
 * here, who else may use it, and the agent mark. Keys are i18n suffixes; `agents` is a count.
 */
export function badges(m) {
  const a = (m && m.audience) || {};
  return { agent: !!(m && m.owner_kind === 'agent'), storage: (m && m.mode) || 'live', depth: (m && m.depth) || 'connect',
    audience: a.label || 'only_you', agents: Array.isArray(a.agents) ? a.agents.length : 0,
    note: (m && m.mode_note) || '' };
}

/** A view that needs the store is greyed out in live mode, and says so (SPEC §941.6.1). */
export function viewAvailable(m, view) {
  const v = VIEWS.find(x => x.id === view);
  return !!v && (!v.agg || (m && m.mode === 'index'));
}

/** Thread rows for the list: the newest message of each thread, with how many messages the page holds of it. */
export function groupByThread(items) {
  const seen = new Map();
  const out = [];
  for (const it of items) {
    const key = it.thread_id || it.id;
    if (seen.has(key)) { seen.get(key).count += 1; if (isUnread(it)) seen.get(key).unread = true; continue; }
    const row = { ...it, count: 1, unread: isUnread(it) };
    seen.set(key, row);
    out.push(row);
  }
  return out;
}

/** Index of the next or previous row (j / k), clamped; -1 when the list is empty. */
export function step(items, currentId, dir) {
  if (!items.length) return -1;
  const i = items.findIndex(x => x.id === currentId);
  if (i < 0) return dir > 0 ? 0 : items.length - 1;
  return Math.max(0, Math.min(items.length - 1, i + dir));
}

const URL_RX = /https?:\/\/[^\s<>"')\]]+/gi;
/** Real host of a URL, or '' when it is not http(s). */
export function hostOf(url) {
  try { const u = new URL(url); return /^https?:$/.test(u.protocol) ? u.hostname : ''; } catch { return ''; }
}
/**
 * Split cleaned text into plain pieces and links: `[{ text }, { url, host, label }]`. Only http(s) links are links;
 * trailing punctuation stays outside; the label shows the REAL host (the link text is never what we print).
 */
export function linkSegments(text) {
  const out = [];
  let last = 0;
  const s = String(text || '');
  for (const m of s.matchAll(URL_RX)) {
    let url = m[0];
    const trail = /[.,;:!?]+$/.exec(url);
    if (trail) url = url.slice(0, -trail[0].length);
    const host = hostOf(url);
    if (!host) continue;
    if (m.index > last) out.push({ text: s.slice(last, m.index) });
    out.push({ url, host, label: host + (new URL(url).pathname.length > 1 ? '/…' : '') });
    last = m.index + url.length;
  }
  if (last < s.length) out.push({ text: s.slice(last) });
  return out.length ? out : [{ text: s }];
}

/** Does the cleaned text contain the cleaner's «quoted text omitted» note (so the page offers «show quoted text»)? */
export const hasQuoteNote = text => /\[quoted text omitted: \d+ lines\]/.test(String(text || ''));
