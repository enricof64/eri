// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: the pure modules (router, prefs, model, keys), the markup builders on the real catalogs, the demo
// source, and the hosting lines (Dockerfile copy, nginx redirect). The DOM behaviour is the browser smoke test's.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeH, flatCatalog } from './_mail-app-h.mjs';
import { parseRoute, routeHref, FOLDERS } from '../js/mail-app/router.js';
import { loadPrefs, savePref } from '../js/mail-app/prefs.js';
import * as M from '../js/mail-app/model.js';
import { keyAction, KEY_SHEET } from '../js/mail-app/keys.js';
import { shellHtml, helpHtml } from '../js/mail-app/shell.js';
import { accountBarHtml, viewStripHtml, groupsHtml, bulkHtml } from '../js/mail-app/list.js';
import { errorHtml, errorKind, soonHtml, skeletonHtml } from '../js/mail-app/states.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource, demoAllowed } from '../js/mail-app/source.js';
import { items, thread, ACCOUNTS } from '../js/mail-app/fixtures.js';

const h = makeH('en');
const NOW = new Date('2026-12-23T12:00:00Z');
const rows = () => M.toRows(items(NOW.getTime()));

test('router: opaque ids only, anything unknown is the inbox, never a query', () => {
  assert.deepEqual(parseRoute('#/inbox/gmail-a1/th~x'), { name: 'inbox', mailbox: 'gmail-a1', id: 'th~x' });
  assert.deepEqual(parseRoute('#/inbox/gmail-a1'), { name: 'inbox', mailbox: '', id: '' });
  assert.deepEqual(parseRoute('#/nope'), { name: 'inbox', mailbox: '', id: '' });
  assert.deepEqual(parseRoute('#/inbox/a/<script>'), { name: 'inbox', mailbox: '', id: '' });
  assert.deepEqual(parseRoute('#/settings/rules'), { name: 'settings', mailbox: '', id: 'rules' });
  assert.equal(parseRoute('#/settings/zzz').id, 'accounts');
  assert.equal(parseRoute('#/search?q=secret').name, 'search');
  assert.equal(routeHref('inbox', 'gmail-a1', 'i:0a1b.7.42'), '#/inbox/gmail-a1/i%3A0a1b.7.42');
  assert.equal(parseRoute(routeHref('inbox', 'gmail-a1', 'i:0a1b.7.42')).id, 'i:0a1b.7.42');
  assert.equal(routeHref('settings', 'vacation'), '#/settings/vacation');
  assert.ok(!routeHref('search', 'a', 'b').includes('/a'));
});

test('prefs: look and behaviour words only, storage failures are harmless', () => {
  const mk = () => { const m = new Map(); return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v), m }; };
  const local = mk(), session = mk();
  assert.deepEqual(loadPrefs({ local, session }), { density: 'comfortable', split: 'right', keys: true, hidden: false });
  savePref({ local, session }, 'density', 'compact'); savePref({ local, session }, 'split', 'below'); savePref({ local, session }, 'keys', false); savePref({ local, session }, 'hidden', true);
  savePref({ local, session }, 'density', 'evil'); savePref({ local, session }, 'query', 'secret');
  assert.deepEqual(loadPrefs({ local, session }), { density: 'compact', split: 'below', keys: false, hidden: true });
  assert.ok([...local.m.values(), ...session.m.values()].every(v => ['compact', 'below', '0', '1'].includes(v)));
  assert.doesNotThrow(() => loadPrefs({ local: { getItem() { throw new Error('blocked'); } } }));
});

test('model: one row per conversation, smart views, day groups', () => {
  const r = rows();
  assert.equal(r.length, 16);
  assert.ok(r.every((x, i) => i === 0 || Date.parse(r[i - 1].date) >= Date.parse(x.date)));
  assert.deepEqual(M.filterRows(r, { account: 'demo-work' }).map(x => x.mailbox), r.filter(x => x.mailbox === 'demo-work').map(x => x.mailbox));
  assert.ok(M.filterRows(r, { view: 'fyi' }).every(x => ['transactional', 'notification'].includes(x.triage.label)));
  assert.ok(M.filterRows(r, { unread: true }).every(x => x.unread));
  assert.equal(M.viewAvailable('needs_reply', [{ mode: 'live' }]), false);
  assert.equal(M.viewAvailable('needs_reply', [{ mode: 'live' }, { mode: 'index' }]), true);
  assert.equal(M.viewAvailable('nope', []), false);
  const g = M.groupByDay(r, NOW);
  assert.deepEqual(g.map(x => x.id).filter((x, i, a) => a.indexOf(x) === i), g.map(x => x.id));
  assert.equal(g[0].id, 'today');
  // two messages of one thread are one row, unread if any is unread
  const two = M.toRows([{ mailbox: 'a', id: '1', thread_id: 't', date: '2026-12-01T10:00:00Z', flags: ['seen'], subject: 'old' }, { mailbox: 'a', id: '2', thread_id: 't', date: '2026-12-02T10:00:00Z', flags: [], subject: 'new' }]);
  assert.equal(two.length, 1); assert.equal(two[0].subject, 'new'); assert.equal(two[0].count, 2); assert.equal(two[0].unread, true);
});

test('model: selection (toggle, range, all), stepping, bulk ops per mailbox, optimistic effect', () => {
  const order = ['a/1', 'a/2', 'a/3', 'a/4'];
  let s = M.selToggle(M.emptySel(), 'a/2');
  s = M.selRange(s, order, 'a/4');
  assert.deepEqual([...s.keys].sort(), ['a/2', 'a/3', 'a/4']);
  assert.equal(M.selAll(order).keys.size, 4);
  assert.equal(M.step(order, 'a/2', 1), 2); assert.equal(M.step(order, 'a/4', 1), 3); assert.equal(M.step(order, '', -1), 3); assert.equal(M.step([], '', 1), -1);
  const rs = [{ key: 'x/1', mailbox: 'x', id: '1', unread: true, starred: false }, { key: 'y/2', mailbox: 'y', id: '2', unread: false, starred: false }, { key: 'x/3', mailbox: 'x', id: '3', unread: false, starred: false }];
  const ops = M.bulkOps('archive', rs);
  assert.deepEqual(ops, [{ mailbox: 'x', ops: [{ op: 'archive', message_ids: ['1', '3'] }] }, { mailbox: 'y', ops: [{ op: 'archive', message_ids: ['2'] }] }]);
  assert.equal(M.bulkOps('read', rs)[0].ops[0].op, 'read');
  assert.equal(M.bulkOps('read', [rs[1]])[0].ops[0].op, 'unread');
  assert.equal(M.bulkOps('star', rs)[0].ops[0].op, 'star');
  assert.deepEqual(M.applyLocal(rs, 'trash', ['x/1']).map(r => r.key), ['y/2', 'x/3']);
  assert.equal(M.applyLocal(rs, 'read', ['x/1'])[0].unread, false);
});

test('model: read-only accounts say why', () => {
  const rw = ACCOUNTS[0], ro = ACCOUNTS[2], agent = ACCOUNTS[4];
  assert.equal(M.whyNot([rw], [{ mailbox: rw.id }]), '');
  assert.equal(M.whyNot([ro], [{ mailbox: ro.id }]), 'operator');
  assert.equal(M.whyNot([agent], [{ mailbox: agent.id }]), 'unsupported');
});

test('keys: single keys have an off switch, never fire while typing, Ctrl/Cmd+K always', () => {
  const ev = (key, o = {}) => ({ key, target: { tagName: 'DIV' }, ...o });
  assert.equal(keyAction(ev('j')).action, 'next');
  assert.equal(keyAction(ev('e')).action, 'archive'); assert.equal(keyAction(ev('#')).action, 'trash'); assert.equal(keyAction(ev('r')).action, 'reply');
  assert.equal(keyAction(ev('j'), '', false).action, null);
  assert.equal(keyAction(ev('Escape'), '', false).action, 'back');
  assert.equal(keyAction(ev('k', { ctrlKey: true }), '', false).action, 'palette');
  assert.equal(keyAction(ev('K', { metaKey: true })).action, 'palette');
  assert.equal(keyAction({ key: 'e', target: { tagName: 'INPUT' } }).action, null);
  assert.equal(keyAction({ key: 'k', ctrlKey: true, target: { tagName: 'INPUT' } }).action, 'palette');
  assert.equal(keyAction({ key: 'e', target: { tagName: 'DIV', isContentEditable: true } }).action, null);
  assert.equal(keyAction(ev('e', { ctrlKey: true })).action, null);
  const a = keyAction(ev('g')); assert.equal(a.seq, 'g'); assert.equal(keyAction(ev('i'), a.seq).action, 'go_inbox'); assert.equal(keyAction(ev('x'), 'g').action, null);
  // the old Posta keys are all still there
  for (const [k, act] of [['j', 'next'], ['k', 'prev'], ['Enter', 'open'], ['o', 'open'], ['u', 'list'], ['/', 'search'], ['?', 'help'], ['e', 'archive'], ['#', 'trash'], ['!', 'spam'], ['s', 'star'], ['I', 'read']]) assert.equal(keyAction(ev(k)).action, act, k);
  assert.equal(KEY_SHEET.length, 3);
});

test('builders on the real catalogs (en and it): no missing key, mail text escaped, hide masks before markup', () => {
  for (const lang of ['en', 'it']) {
    const hh = makeH(lang);
    const prefs = { density: 'comfortable', split: 'right', keys: true, hidden: false };
    assert.ok(shellHtml(hh, parseRoute('#/inbox'), prefs, { demo: true, embed: true }).includes('ma-embed'));
    assert.ok(!shellHtml(hh, parseRoute('#/inbox'), prefs, {}).includes('ma-embed-nav'));
    assert.ok(helpHtml(hh, prefs).includes('data-pref-keys'));
    assert.ok(accountBarHtml(hh, ACCOUNTS, '').includes('data-account="demo-gmail"'));
    assert.ok(!accountBarHtml(hh, ACCOUNTS, '').includes('demo-agent'));
    assert.ok(viewStripHtml(hh, 'all', ACCOUNTS).includes('data-view="needs_reply"'));
    for (const k of ['offline', 'needs_reauth', 'disabled', 'not_found', 'forbidden', 'generic']) assert.ok(errorHtml(hh, k).length > 20, k);
    for (const k of ['search', 'settings', 'agents', 'senders']) assert.ok(soonHtml(hh, k).includes('ma-msg-soon'));
    assert.ok(skeletonHtml(hh).includes('aria-busy'));
    assert.ok(bulkHtml(hh, 3, 'operator').includes('aria-disabled'));
    for (const f of FOLDERS) hh.t(`mail.app.nav.${f.id}`);
    for (const v of M.SMART) hh.t(`mail.app.view.${v.id}`);
  }
  const evil = [{ mailbox: 'demo-gmail', id: 'e1', thread_id: 'e1', key: 'demo-gmail/e1', from: { name: '<img src=x onerror=1>', addr: 'a@b.example' }, subject: '"><script>x</script>', snippet: '<b>s</b>', date: NOW.toISOString(), flags: [], triage: { label: 'promo' }, count: 1, unread: true, starred: false }];
  const ctx = hid => ({ of: r => ({ account: ACCOUNTS[0], active: false, open: false, selected: false, hidden: hid, why: '', lang: 'en', now: NOW }) });
  const out = groupsHtml(h, M.groupByDay(evil, NOW), ctx(false));
  assert.ok(!/<script|<img/i.test(out)); assert.ok(out.includes('&lt;img'));
  const masked = groupsHtml(h, M.groupByDay(evil, NOW), ctx(true));
  assert.ok(!masked.includes('img') && !masked.includes('script') && masked.includes('••••••'));
  const th = thread('demo-gmail', 't1', NOW.getTime());
  const rd = readingHtml(h, { ...th, subject: '<i>x</i>' }, { open: new Set(), hidden: false, lang: 'en', now: NOW, viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: {}, htmlUrl: () => '' });
  assert.ok(!rd.includes('<i>x') && rd.includes('ma-mhead'));
  assert.ok(!readingHtml(h, th, { open: new Set(), hidden: true, lang: 'en', now: NOW, viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: {}, htmlUrl: () => '' }).includes('quarterly plan'));
});

test('errorKind classifies by kind, status and name', () => {
  assert.equal(errorKind({ kind: 'not_found' }), 'not_found');
  assert.equal(errorKind({ status: 404 }), 'not_found');
  assert.equal(errorKind({ status: 404, code: 'mail.disabled' }), 'disabled');
  assert.equal(errorKind({ status: 401, message: 'needs_reauth' }), 'needs_reauth');
  assert.equal(errorKind({ status: 403 }), 'forbidden');
  assert.equal(errorKind(new TypeError('fetch')), 'offline');
  assert.equal(errorKind({ status: 500 }), 'generic');
});

test('demo source: gated to localhost + ?mail-demo=1; actions apply and undo restores', async () => {
  assert.equal(demoAllowed({ hostname: 'localhost', search: '?mail-demo=1' }), true);
  assert.equal(demoAllowed({ hostname: 'mail.example.org', search: '?mail-demo=1' }), false);
  assert.equal(demoAllowed({ hostname: 'localhost', search: '' }), false);
  const s = createSource({ demo: true });
  const accounts = await s.accounts();
  assert.equal(accounts.length, 5);
  const before = (await s.list({ folder: 'inbox' })).items.length;
  const r = await s.act('demo-gmail', [{ op: 'archive', message_ids: ['m5'] }]);
  assert.deepEqual(r.applied, ['m5']); assert.ok(/^u[0-9a-f]{16}$/.test(r.undo));
  assert.equal((await s.list({ folder: 'inbox' })).items.length, before - 1);
  await s.undo('demo-gmail', r.undo);
  assert.equal((await s.list({ folder: 'inbox' })).items.length, before);
  await s.act('demo-gmail', [{ op: 'star', message_ids: ['m3'] }]);
  assert.ok((await s.list({ folder: 'starred' })).items.some(x => x.id === 'm3'));
  assert.equal((await s.thread('demo-gmail', 't1')).messages.length, 3);
  await assert.rejects(s.thread('demo-gmail', 'nope'), e => e.kind === 'not_found');
  assert.equal(s.capabilities().snooze, false);
});

test('demo fixtures are invented: only .example addresses, no real domain', () => {
  const blob = JSON.stringify([ACCOUNTS, items(0), thread('demo-gmail', 't1', 0)]);
  const hosts = [...blob.matchAll(/@([a-z0-9.-]+\.[a-z]+)/g)].map(m => m[1]);
  assert.ok(hosts.length > 5 && hosts.every(x => x.endsWith('.example')), hosts.join(','));
});

test('catalogs: every mail.app key has an Italian twin with the same placeholders', () => {
  const en = flatCatalog('en'), it = flatCatalog('it');
  const keys = Object.keys(en).filter(k => k.startsWith('mail.app.'));
  assert.ok(keys.length > 150);
  for (const k of keys) {
    assert.ok(k in it, 'missing it ' + k);
    assert.deepEqual((en[k].match(/\{\w+\}/g) || []).sort(), (it[k].match(/\{\w+\}/g) || []).sort(), k);
  }
});

test('hosting: mail.html is copied into the image, /mail redirects, the page has no inline script', () => {
  const dock = readFileSync(new URL('../Dockerfile', import.meta.url), 'utf8');
  assert.ok(dock.includes('COPY eri-brain-dashboard/mail.html /usr/share/nginx/html/mail.html'));
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  assert.ok(/location = \/mail\s+\{ absolute_redirect off; return 302 \/mail\.html; \}/.test(conf));
  const page = readFileSync(new URL('../mail.html', import.meta.url), 'utf8');
  assert.ok(!/<script(?![^>]*\bsrc=)/.test(page), 'no inline script (CSP script-src self)');
  assert.ok(page.includes('js/mail-app/boot.js'));
});
