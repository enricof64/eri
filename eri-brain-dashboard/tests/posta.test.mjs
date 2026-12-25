// SPDX-License-Identifier: MPL-2.0
// ERI Mail, the Posta tab (SPEC §941, slice 1): the model, the keyboard, the client against a fake transport, the shell
// entry that exists only while the server has ERI Mail on, the strings in both languages, and the page itself on a tiny fake
// DOM (mail text never becomes markup; the formatted view is a sandboxed frame; links keep rel="noopener noreferrer").
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/mail/model.js';
import { keyAction } from '../js/mail/shortcuts.js';
import { createClient, attachmentUrl, htmlUrl } from '../js/mail/client.js';
import * as SM from '../js/shell-model.js';
import { mount } from '../js/mail/page.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const flat = (o, p = '', out = {}) => { for (const [k, v] of Object.entries(o)) { const key = p ? `${p}.${k}` : k; if (v && typeof v === 'object') flat(v, key, out); else out[key] = v; } return out; };
const EN = flat(JSON.parse(read('../locales/en.json')));
const IT = flat(JSON.parse(read('../locales/it.json')));
const tt = (key, vars) => { if (!(key in EN)) throw new Error('missing i18n key ' + key); return String(EN[key]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : `{${k}}`)); };

const item = (id, o = {}) => ({ id, thread_id: 't' + id, from: { name: 'Anna Rossi', addr: 'anna@example.com' }, to: ['erin@example.com'], cc: [], subject: 'Hello ' + id,
  snippet: 'snippet', date: '2026-12-01T10:00:00+00:00', flags: [], has_att: false, attachments: [], triage: { label: 'unknown' }, ...o });

// ── model ────────────────────────────────────────────────────────────────────
test('the reducer: mailboxes pick the first usable personal one; switching resets the pane', () => {
  let s = M.initialState();
  s = M.reduce(s, { type: 'mailboxes', mailboxes: [{ id: 'bot', owner_kind: 'agent', supported: true }, { id: 'me', owner_kind: 'person', supported: true }, { id: 'old', supported: false }] });
  assert.equal(s.mailbox, 'me');
  s = M.reduce(s, { type: 'list', items: [item('1')], next: 'c', source: 'store' });
  s = M.reduce(s, { type: 'open', id: '1' });
  assert.equal(s.pane, 'thread');
  s = M.reduce(s, { type: 'select-mailbox', id: 'bot' });
  assert.deepEqual([s.mailbox, s.items.length, s.selected, s.pane, s.container], ['bot', 0, '', 'list', 'INBOX']);
  assert.equal(M.reduce(s, { type: 'nonsense' }), s);
});

test('a thread answer for a message that is no longer open is ignored', () => {
  let s = M.reduce(M.initialState(), { type: 'open', id: 'a' });
  s = M.reduce(s, { type: 'open', id: 'b' });
  assert.equal(M.reduce(s, { type: 'thread', forId: 'a', thread: { messages: [] } }).thread, null);
  assert.deepEqual(M.reduce(s, { type: 'thread', forId: 'b', thread: { messages: [] } }).thread, { messages: [] });
});

test('list paging appends without duplicates; a view or a search starts a fresh list', () => {
  let s = M.reduce(M.initialState(), { type: 'list', items: [item('1'), item('2')], next: 'c' });
  s = M.reduce(s, { type: 'list', items: [item('2'), item('3')], next: null, append: true });
  assert.deepEqual(s.items.map(i => i.id), ['1', '2', '3']);
  assert.deepEqual(M.listParams(M.reduce(s, { type: 'select-view', id: 'promo' })), { container: 'INBOX', view: 'promo', q: undefined, unread: false, cursor: undefined, limit: 50 });
  const q = M.reduce(s, { type: 'query', query: 'from:anna invoice' });
  assert.equal(M.listParams(q).q, 'from:anna invoice');
});

test('badges say where the mail is kept, how much ERI may do, who else may use it, and mark agents', () => {
  assert.deepEqual(M.badges({ mode: 'index', depth: 'connect', owner_kind: 'agent', audience: { label: 'chat_read', agents: ['a', 'b'] } }),
    { agent: true, storage: 'index', depth: 'connect', audience: 'chat_read', agents: 2, note: '' });
  assert.equal(M.badges({}).audience, 'only_you');
  assert.equal(M.viewAvailable({ mode: 'live' }, 'needs_reply'), false);
  assert.equal(M.viewAvailable({ mode: 'index' }, 'needs_reply'), true);
  assert.equal(M.viewAvailable({ mode: 'live' }, 'promo'), true);
});

test('threads group in the list and keep the unread mark', () => {
  const rows = M.groupByThread([item('1', { thread_id: 'x', flags: ['seen'] }), item('2', { thread_id: 'x' }), item('3')]);
  assert.deepEqual(rows.map(r => [r.id, r.count, r.unread]), [['1', 2, true], ['3', 1, true]]);
  assert.equal(M.step(rows, '1', 1), 1); assert.equal(M.step(rows, '3', 1), 1); assert.equal(M.step(rows, '', -1), 1); assert.equal(M.step([], '', 1), -1);
});

test('links: only http(s), the real host is shown, trailing punctuation stays outside', () => {
  const segs = M.linkSegments('See https://shop.example.com/a/b?x=1, and javascript:alert(1) or http://example.org.');
  assert.deepEqual(segs.filter(s => s.url).map(s => [s.url, s.host]), [['https://shop.example.com/a/b?x=1', 'shop.example.com'], ['http://example.org', 'example.org']]);
  assert.equal(segs.filter(s => s.url)[0].label, 'shop.example.com/…');
  assert.equal(segs.map(s => s.text || s.url).join('').replace(/,/g, ''), 'See https://shop.example.com/a/b?x=1 and javascript:alert(1) or http://example.org.'.replace(/,/g, ''));
  assert.deepEqual(M.linkSegments('plain'), [{ text: 'plain' }]);
});

test('labels: sizes, risky types, previewable types, dates, the quoted-text note', () => {
  assert.deepEqual([M.sizeLabel(10), M.sizeLabel(2048), M.sizeLabel(3 * 1024 * 1024)], ['10 B', '2 KB', '3.0 MB']);
  assert.ok(M.isRisky('setup.EXE') && M.isRisky('a.docm') && !M.isRisky('invoice.pdf') && !M.isRisky('noext'));
  assert.ok(M.previewable({ mime: 'image/png' }) && M.previewable({ mime: 'application/pdf' }) && !M.previewable({ mime: 'image/svg+xml' }) && !M.previewable({ mime: 'application/zip' }));
  const now = new Date('2026-12-15T12:00:00Z');
  assert.match(M.dateLabel('2026-12-15T09:30:00Z', now, 'en'), /\d/);
  assert.equal(M.dateLabel('', now), '');
  assert.ok(M.hasQuoteNote('x [quoted text omitted: 4 lines] y') && !M.hasQuoteNote('nothing'));
});

// ── keyboard ─────────────────────────────────────────────────────────────────
test('keyboard: the read-only subset, never while typing, `g i` as a two-key sequence', () => {
  const k = (key, target = {}, extra = {}) => ({ key, target, ...extra });
  assert.equal(keyAction(k('j')).action, 'next'); assert.equal(keyAction(k('k')).action, 'prev');
  assert.equal(keyAction(k('Enter')).action, 'open'); assert.equal(keyAction(k('Escape')).action, 'back'); assert.equal(keyAction(k('/')).action, 'search');
  assert.equal(keyAction(k('j', { tagName: 'INPUT' })).action, null);
  assert.equal(keyAction(k('j', { tagName: 'DIV', isContentEditable: true })).action, null);
  assert.equal(keyAction(k('j', {}, { ctrlKey: true })).action, null);
  const g = keyAction(k('g')); assert.deepEqual([g.action, g.seq], [null, 'g']);
  assert.equal(keyAction(k('i'), 'g').action, 'inbox'); assert.equal(keyAction(k('i'), '').action, null);
  for (const w of ['r', 'a', 'f', 's', 'e', '#', 'c', 'x']) assert.equal(keyAction(k(w)).action, null, `${w} is a write shortcut: slice 3`);
});

// ── client ───────────────────────────────────────────────────────────────────
test('client: the read routes, ids encoded, no write verb besides the refresh', async () => {
  const calls = [];
  const c = createClient({ transport: async (path, opts) => { calls.push([path, opts]); return {}; } });
  await c.mailboxes(); await c.folders('gmail-a1'); await c.messages('gmail-a1', { container: 'INBOX', view: 'promo', unread: true, cursor: 'c/1', q: 'from:a b', limit: 50 });
  await c.thread('gmail-a1', 'th~x', ['g:1', 'g:2']); await c.message('gmail-a1', 'g:1', { quotes: true }); await c.source('gmail-a1', 'g:1');
  await c.changes('gmail-a1', 4); await c.usage('gmail-a1'); await c.providers(); await c.sync('gmail-a1'); await c.discover('a@icloud.com');
  assert.deepEqual(calls.map(x => x[0]), [
    '/v1/mail/mailboxes', '/v1/mail/mailboxes/gmail-a1/folders',
    '/v1/mail/mailboxes/gmail-a1/messages?container=INBOX&view=promo&unread=true&cursor=c%2F1&q=from%3Aa%20b&limit=50',
    '/v1/mail/mailboxes/gmail-a1/threads/th~x?open=g%3A1%2Cg%3A2', '/v1/mail/mailboxes/gmail-a1/messages/g%3A1?quotes=true',
    '/v1/mail/mailboxes/gmail-a1/messages/g%3A1/source',
    '/v1/mail/mailboxes/gmail-a1/changes?cursor=4', '/v1/mail/mailboxes/gmail-a1/usage', '/v1/mail/providers',
    '/v1/mail/mailboxes/gmail-a1/sync', '/v1/mail/discover']);
  assert.ok(calls.every(([, o]) => o.space === false), 'mail is the person\'s own: never a work space');
  assert.deepEqual(calls.filter(([, o]) => o.method).map(([p, o]) => [p.split('/').pop(), o.method]), [['sync', 'POST'], ['discover', 'POST']]);
  assert.equal(attachmentUrl('gmail-a1', 'g:1', 'p0', 'preview'), '/assist/v1/mail/mailboxes/gmail-a1/messages/g%3A1/attachments/p0/preview');
  assert.equal(htmlUrl('gmail-a1', 'i:ab.1.2'), '/assist/v1/mail/mailboxes/gmail-a1/messages/i%3Aab.1.2/html');
  assert.match(attachmentUrl('gmail-a1', 'g:1', 'p0', 'download', { confirm: true }), /\/download\?confirm=true$/);
});

test('the sources have no innerHTML, no eval and no token in the browser; only the client names a verb', () => {
  for (const f of ['client.js', 'page.js', 'model.js', 'shortcuts.js', 'dom.js', 'copy-ui.js', 'copy-model.js', 'rules-ui.js', 'rules-model.js', 'organise-ui.js', 'organise-model.js']) {
    const src = read(`../js/mail/${f}`).replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|localStorage|sessionStorage/.test(src), f);
    if (f !== 'client.js') assert.ok(!/method:\s*'(POST|PUT|PATCH|DELETE)'/.test(src), f + ': a screen asks the client, it never names a verb');
  }
  const page = read('../js/mail/page.js');
  assert.ok(!/allow-scripts|allow-same-origin|srcdoc:/.test(page), 'the frame must stay fully sandboxed and load by src');
});

// ── the shell ────────────────────────────────────────────────────────────────
test('shell: Posta is not in the static menu; it appears after Messaggi only when the server has it on', () => {
  assert.ok(!SM.TABS.some(x => x.id === 'posta'));
  assert.deepEqual(SM.navGroups(false).find(g => g.group === 'persone').items.map(x => x.id), ['crm', 'messaggi', 'mappa']);
  const on = SM.navGroups(false, { mail: true }).find(g => g.group === 'persone').items;
  assert.deepEqual(on.map(x => x.id), ['crm', 'messaggi', 'posta', 'mappa']);
  assert.equal(on[2].icon, 'mail'); assert.equal(on[2].beta, true);
  assert.ok(SM.tabAllowed('posta') && SM.tabDef('posta').id === 'posta');
  assert.ok(SM.sheetItems(false, { mail: true }).some(x => x.id === 'posta') && !SM.sheetItems(false).some(x => x.id === 'posta'));
});

test('strings: every key the page and the shell use exists in English and Italian, and both languages have the same keys', () => {
  const src = read('../js/mail/page.js');
  const keys = new Set([...src.matchAll(/t\('(tab\.posta\.[a-z_.-]+)'/g)].map(m => m[1]));
  assert.ok(keys.size > 30);
  for (const k of keys) { assert.ok(k in EN, `en: ${k}`); assert.ok(k in IT, `it: ${k}`); }
  const dyn = { 'tab.posta.mode': ['live', 'index', 'full'], 'tab.posta.mode_hint': ['live', 'index', 'full'], 'tab.posta.depth': ['connect', 'organize', 'host'],
    'tab.posta.aud': ['only_you', 'chat_read', 'chat_read_write'], 'tab.posta.role': ['inbox', 'sent', 'drafts', 'trash', 'spam', 'archive', 'all', 'important', 'starred'],
    'tab.posta.view': M.VIEWS.map(v => v.id), 'tab.posta.error': ['generic', 'needs_reauth', 'rate_limited', 'login_failed', 'unreachable', 'store_unavailable', 'unsupported'],
    'tab.posta.mode_note': ['store_unavailable', 'store_key_missing', 'store_key_invalid', 'full_later'], 'tab.posta.source': ['store', 'provider', 'mixed'],
    'tab.posta.sc': ['next-prev', 'open', 'back', 'list', 'search', 'inbox', 'help'] };
  for (const [p, names] of Object.entries(dyn)) for (const n of names) { assert.ok(`${p}.${n}` in EN, `en: ${p}.${n}`); assert.ok(`${p}.${n}` in IT, `it: ${p}.${n}`); }
  const mine = o => Object.keys(o).filter(k => k.startsWith('tab.posta.') || k === 'nav.tab.posta').sort();
  assert.deepEqual(mine(EN), mine(IT));
  assert.equal(EN['nav.tab.posta'], 'Mail'); assert.equal(IT['nav.tab.posta'], 'Posta');
});

// ── the page, on a tiny fake DOM ─────────────────────────────────────────────
class Node_ {
  constructor(tag, nodeType = 1) { this.tagName = String(tag).toUpperCase(); this.nodeType = nodeType; this.children = []; this.attrs = {}; this.handlers = {}; this._text = ''; this.className = ''; this.value = ''; this.parent = null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  appendChild(n) { n.parent = this; this.children.push(n); return n; }
  removeChild(n) { this.children = this.children.filter(c => c !== n); return n; }
  remove() { if (this.parent) this.parent.removeChild(this); }
  get firstChild() { return this.children[0] || null; }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn); }
  removeEventListener() {}
  focus() { this.focused = true; } blur() {}
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this.nodeType === 3 ? this._text : this._text + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { throw new Error('innerHTML was used: ' + String(v).slice(0, 40)); }
  fire(type, ev = {}) { for (const h of this.handlers[type] || []) h({ target: this, currentTarget: this, preventDefault() {}, ...ev }); }
}
const all = (n, pred, out = []) => { if (pred(n)) out.push(n); n.children.forEach(c => all(c, pred, out)); return out; };
const byClass = (n, cls) => all(n, x => x.nodeType === 1 && (` ${x.className} `).includes(` ${cls} `));
function fakeDom() {
  const handlers = {};
  const doc = { hidden: false, createElement: t => new Node_(t), createTextNode: s => { const n = new Node_('#text', 3); n._text = String(s); return n; },
    addEventListener: (t, f) => { (handlers[t] ||= []).push(f); }, removeEventListener() {} };
  const win = { setInterval: () => 1, clearInterval() {}, confirm: () => true };
  return { doc, win, press: (key, target = {}) => (handlers.keydown || []).forEach(h => h({ key, target, preventDefault() {} })) };
}
const tick = () => new Promise(r => setTimeout(r, 0));

const BOXES = [{ id: 'gmail-a1', label: 'Erin Gmail', address: 'erin@example.com', provider: 'gmail_api', mode: 'index', depth: 'connect', owner_kind: 'person', supported: true, audience: { label: 'chat_read', agents: [] } },
  { id: 'assistant', label: 'Assistant', address: 'assistant@example.com', provider: 'imap', mode: 'live', depth: 'connect', owner_kind: 'agent', supported: true, audience: { label: 'only_you', agents: [] } }];
const EVIL = '<img src=x onerror=alert(1)> QUASAR';
function fakeClient(over = {}) {
  const log = [];
  const c = {
    log,
    mailboxes: async () => ({ mailboxes: BOXES }),
    folders: async () => ({ containers: [{ id: 'INBOX', name: 'INBOX', role: 'inbox', unread: 2, total: 5 }], views: M.VIEWS.map(v => ({ id: v.id, count: v.id === 'promo' ? 1 : 0, available: true })) }),
    messages: async (id, p) => { log.push(['messages', id, p]); return { items: [item('1', { subject: EVIL, flags: [] }), item('2', { flags: ['seen'], has_att: true })], next_cursor: 'n1', source: 'store', status: { state: 'idle', last_sync: 1, version: 2 } }; },
    thread: async (id, tid) => { log.push(['thread', id, tid]); return { messages: [{ ...item('1'), text: null }, { ...item('2', { subject: EVIL }), text: `See https://shop.example.com/x ${EVIL}`, has_html: true, links_changed: 2, attachments: [{ id: 'p0', name: 'invoice.pdf', size: 2048, mime: 'application/pdf' }, { id: 'p1', name: 'setup.exe', size: 10, mime: 'application/octet-stream' }] }], truncated: false }; },
    message: async (id, mid, params) => { log.push(['message', mid, params]); return { ...item(mid), text: 'First message text', attachments: [] }; },
    changes: async () => ({ cursor: 2, changed: false, status: { state: 'idle', last_sync: 1, version: 2 } }),
    sync: async () => ({ status: { state: 'idle', last_sync: 2, version: 3 } }),
    ...over };
  return c;
}
async function boot(over, domOver) {
  const dom = fakeDom();
  const root = new Node_('div');
  const client = fakeClient(over);
  const page = mount(root, { client, t: tt, lang: 'en', doc: dom.doc, win: dom.win, gotoSettings: () => {}, ...domOver });
  await tick(); await tick(); await tick();
  return { root, client, page, dom };
}

test('page: sidebar shows mailboxes with storage, depth and audience badges and the agent mark', async () => {
  const { root } = await boot();
  const text = root.textContent;
  assert.ok(text.includes('Erin Gmail') && text.includes('Index') && text.includes('Read only') && text.includes('ERI Chat: read'));
  const agentBadges = byClass(root, 'pm-badge--agent');
  assert.equal(agentBadges.length, 1);
  assert.ok(text.includes('Inbox') && text.includes('Smart views') && text.includes('Needs reply'));
});

test('page: a subject that looks like markup stays text; rows, unread dot, clip and a «load more» are there', async () => {
  const { root, client } = await boot();
  const rows = byClass(root, 'pm-row');
  assert.equal(rows.length, 2);
  assert.ok(rows[0].textContent.includes(EVIL));
  assert.ok(all(root, n => n.tagName === 'IMG').length === 0, 'no <img> element was created from mail text');
  assert.ok(rows[0].className.includes('unread') && !rows[1].className.includes('unread'));
  assert.equal(byClass(root, 'pm-clip').length, 1);
  assert.ok(byClass(root, 'pm-more').length === 1);
  assert.deepEqual(client.log[0], ['messages', 'gmail-a1', { container: 'INBOX', view: undefined, q: undefined, unread: false, cursor: undefined, limit: 50 }]);
});

test('page: opening a row loads the thread; the cleaned text has links with the real host and rel noopener noreferrer', async () => {
  const { root, page } = await boot();
  byClass(root, 'pm-row')[0].fire('click'); await tick(); await tick();
  assert.equal(page.state.pane, 'thread');
  const a = all(root, n => n.tagName === 'A' && n.className === 'pm-link');
  assert.equal(a.length, 1);
  assert.equal(a[0].getAttribute('rel'), 'noopener noreferrer'); assert.equal(a[0].getAttribute('target'), '_blank');
  assert.equal(a[0].textContent, 'shop.example.com/…'); assert.equal(a[0].getAttribute('href'), 'https://shop.example.com/x');
  assert.ok(root.textContent.includes('2 links were cleaned'));
  assert.equal(all(root, n => n.tagName === 'IMG').length, 0);
  assert.equal(byClass(root, 'pm-msg').length, 2);
});

test('page: «Show original formatting» is a fully sandboxed frame loaded from the server and nothing else', async () => {
  const { root } = await boot();
  byClass(root, 'pm-row')[0].fire('click'); await tick(); await tick();
  const btn = all(root, n => n.tagName === 'BUTTON' && n.textContent === 'Show original formatting')[0];
  btn.fire('click'); await tick(); await tick();
  const fr = all(root, n => n.tagName === 'IFRAME');
  assert.equal(fr.length, 1);
  assert.equal(fr[0].getAttribute('sandbox'), '');                 // empty = every restriction on
  assert.equal(fr[0].getAttribute('src'), '/assist/v1/mail/mailboxes/gmail-a1/messages/2/html');   // the server's sanitised document, never srcdoc
  assert.equal(fr[0].getAttribute('srcdoc'), null); assert.equal(fr[0].getAttribute('referrerpolicy'), 'no-referrer');
  assert.ok(all(root, n => n.tagName === 'BUTTON' && n.textContent === 'Show clean text').length === 1);
});

test('page: attachments go through the server routes; a risky one asks first; previews only for images and PDFs', async () => {
  let asked = 0;
  const { root } = await boot({}, { win: { setInterval: () => 1, clearInterval() {}, confirm: () => { asked++; return false; } } });
  byClass(root, 'pm-row')[0].fire('click'); await tick(); await tick();
  const atts = byClass(root, 'pm-att');
  assert.equal(atts.length, 2);
  const links = all(atts[0], n => n.tagName === 'A');
  assert.equal(links.length, 2);                                    // preview + download
  assert.match(links[0].getAttribute('href'), /^\/assist\/v1\/mail\/mailboxes\/gmail-a1\/messages\/2\/attachments\/p0\/preview$/);
  assert.equal(links[0].getAttribute('target'), '_blank'); assert.equal(links[0].getAttribute('rel'), 'noopener noreferrer');
  const risky = all(atts[1], n => n.tagName === 'A');
  assert.equal(risky.length, 1);                                    // no preview for an executable
  let prevented = false;
  risky[0].fire('click', { preventDefault() { prevented = true; } });
  assert.equal(asked, 1); assert.ok(prevented); assert.ok(!risky[0].getAttribute('href').includes('confirm'));
  assert.ok(atts[1].textContent.includes('Can run programs'));
});

test('page: collapsed older messages open on click and fetch their text; «show quoted text» asks for the full text', async () => {
  const asked = [];
  const { root } = await boot({ message: async (id, mid, params) => { asked.push(params); return { ...item(mid), text: params && params.quotes ? 'full chain' : 'First [quoted text omitted: 3 lines]', attachments: [] }; } });
  byClass(root, 'pm-row')[0].fire('click'); await tick(); await tick();
  byClass(root, 'pm-mhead')[0].fire('click'); await tick(); await tick();
  assert.ok(root.textContent.includes('First [quoted text omitted: 3 lines]'));
  all(root, n => n.tagName === 'BUTTON' && n.textContent === 'Show quoted text')[0].fire('click'); await tick(); await tick();
  assert.ok(root.textContent.includes('full chain'));
  assert.ok(asked.some(p => p && p.quotes === true));
});

test('page: j/k move through the list, Escape goes back, `/` focuses the search; nothing fires while typing', async () => {
  const { root, page, dom } = await boot();
  dom.press('j'); await tick(); await tick();
  assert.equal(page.state.selected, '1');
  dom.press('j'); await tick(); await tick();
  assert.equal(page.state.selected, '2');
  dom.press('k', { tagName: 'INPUT' }); await tick();
  assert.equal(page.state.selected, '2');
  dom.press('Escape');
  assert.equal(page.state.pane, 'list');
  dom.press('/');
  assert.ok(all(root, n => n.tagName === 'INPUT' && n.className.includes('pm-search'))[0].focused);
  dom.press('?');
  assert.ok(root.textContent.includes('Keyboard shortcuts'));
});

test('page: searching sends the person\'s words to the server as a query, nothing else', async () => {
  const { root, client } = await boot();
  const input = all(root, n => n.tagName === 'INPUT' && n.className.includes('pm-search'))[0];
  input.value = 'from:anna invoice';
  input.fire('keydown', { key: 'Enter' }); await tick(); await tick();
  const last = client.log.filter(l => l[0] === 'messages').pop();
  assert.equal(last[2].q, 'from:anna invoice'); assert.equal(last[2].view, undefined);
  assert.ok(root.textContent.includes('Search results'));
});

test('page: a failing provider shows a plain message and, for a lost connection, a way to the settings; a live mailbox says so', async () => {
  const { root } = await boot({ messages: async () => { throw Object.assign(new Error('x'), { status: 409, code: 'mail.needs_reauth' }); } });
  assert.ok(root.textContent.includes('no longer accepts this connection'));
  assert.ok(all(root, n => n.tagName === 'BUTTON' && n.textContent === 'Open settings').length === 1);
  const none = await boot({ mailboxes: async () => ({ mailboxes: [] }) });
  assert.ok(none.root.textContent.includes('No mailbox is connected yet'));
});

test('page: destroy stops the timers and the key handler', async () => {
  let cleared = 0;
  const { page } = await boot({}, { win: { setInterval: () => 7, clearInterval: () => { cleared++; }, confirm: () => true } });
  page.destroy();
  assert.equal(cleared, 1);
});
