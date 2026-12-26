// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: navigation (hash for the page, memory for the embedded section), and the Posta tab wiring.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { memoryNav, hashNav } from '../js/mail-app/nav.js';

const read = p => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

test('memory nav: never touches a URL, notifies once per change, unsubscribes', async () => {
  const n = memoryNav('#/inbox');
  const seen = [];
  const off = n.listen(() => seen.push(n.get()));
  n.set('#/settings/rules'); n.set('#/settings/rules');           // same value: no event
  await Promise.resolve();
  assert.deepEqual(seen, ['#/settings/rules']); assert.equal(n.memory, true);
  off(); n.set('#/inbox'); await Promise.resolve();
  assert.equal(seen.length, 1);
});

test('hash nav reads and writes the window hash and listens to hashchange', () => {
  const calls = [];
  const win = { location: { hash: '#/inbox' }, addEventListener: (t, f) => calls.push(['add', t, f]), removeEventListener: (t) => calls.push(['rm', t]) };
  const n = hashNav(win);
  assert.equal(n.get(), '#/inbox'); n.set('#/search'); assert.equal(win.location.hash, '#/search');
  const off = n.listen(() => {}); off();
  assert.deepEqual(calls.map(c => c.slice(0, 2)), [['add', 'hashchange'], ['rm', 'hashchange']]);
  assert.equal(n.memory, false);
});

test('app.js navigates only through nav (no direct location writes) and guards the embedded keys', () => {
  const app = read('js/mail-app/app.js').replace(/\/\/.*|\/\*[\s\S]*?\*\//g, '');
  assert.ok(!/location\.hash/.test(app) && !/location\.(assign|replace)/.test(app));
  assert.ok(/getClientRects\(\)\.length === 0/.test(app), 'a hidden embedded tab must not take the keys');
});

test('the Posta tab mounts the new client embedded, keeps the classic page as Legacy and as the fallback, keeps probe/refresh', () => {
  const tab = read('js/tabs/posta.js');
  assert.ok(/export async function probe/.test(tab) && /export function refresh/.test(tab) && /export async function init/.test(tab));
  assert.ok(/embed: true/.test(tab) && /memoryNav/.test(tab) && /legacy: mountClassic/.test(tab));
  assert.ok(/catch \{[\s\S]*mountClassic\(el\)/.test(tab), 'the classic page is the fallback');
  assert.ok(/mail-app\/app\.js/.test(tab) && /mail\/page\.js/.test(tab));
  assert.ok(read('index.html').includes('css/mail-app.css'));
});

test('docs: the dedicated host is documented with an example host only, and listed in the index', () => {
  const doc = readFileSync(new URL('../../docs/operate/mail-web-client.md', import.meta.url), 'utf8');
  assert.ok(doc.includes('email.example.org') && doc.includes('caddyfile') && doc.includes('server_name email.example.org'));
  assert.ok(!/efcc|tailscale\.net|ts\.net/i.test(doc));
  assert.ok(readFileSync(new URL('../../docs/operate/README.md', import.meta.url), 'utf8').includes('mail-web-client.md'));
  assert.ok(existsSync(new URL('../mail.html', import.meta.url)));
});

import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';
import { shellHtml } from '../js/mail-app/shell.js';
import { attachmentHtml, scanBadgeHtml } from '../js/mail-app/reading.js';
import { makeH } from './_mail-app-h.mjs';
import { parseRoute } from '../js/mail-app/router.js';

test('embedded: no tab bar of its own (the Brain has one), the mount result has refresh and destroy', () => {
  const h = makeH();
  const prefs = { density: 'comfortable', split: 'right', keys: true, hidden: false };
  assert.ok(!shellHtml(h, parseRoute('#/inbox'), prefs, { embed: true }).includes('ma-tabbar'));
  assert.ok(shellHtml(h, parseRoute('#/inbox'), prefs, {}).includes('ma-tabbar'));
  const app = read('js/mail-app/app.js');
  assert.ok(/return \{ show, refresh: \(\) => \{[^}]*show\(/.test(app) && /destroy\(\)/.test(app.slice(app.indexOf('return { show, refresh'))));
});

test('css: every selector of mail-app.css is scoped (the file is loaded by the whole dashboard)', () => {
  const css = read('css/mail-app.css').replace(/\/\*[\s\S]*?\*\//g, '');
  const bad = [];
  for (const m of css.matchAll(/(^|\})\s*([^{}@]+)\{/g)) {
    for (const sel of m[2].split(',').map(x => x.trim()).filter(Boolean)) {
      if (!/^(html\[data-theme="light"\] )?(\.ma-|#ma-)/.test(sel)) bad.push(sel);
    }
  }
  assert.deepEqual(bad, []);
});

test('live source: folders by role, accounts without a folder are skipped, search sends only what the server understands', async () => {
  const log = [];
  const item = (id, o = {}) => ({ id, thread_id: `t${id}`, from: { name: 'A', addr: 'a@x.example' }, subject: `s${id}`, snippet: '', date: '2026-12-01T10:00:00+00:00', flags: [], has_att: false, attachments: [], triage: { label: 'unknown' }, ...o });
  const transport = async (path, o = {}) => {
    log.push(`${o.method || 'GET'} ${path}`);
    if (path === '/v1/mail/mailboxes') return { mailboxes: [{ id: 'gmail-a1', supported: true, label: 'G', mode: 'live', write: {} }, { id: 'imap-b2', supported: true, label: 'I', mode: 'live', write: {} }] };
    if (path === '/v1/mail/mailboxes/gmail-a1/folders') return { containers: [{ id: 'INBOX', role: 'inbox' }, { id: '[Gmail]/Sent Mail', role: 'sent' }, { id: 'STARRED', role: 'starred' }] };
    if (path === '/v1/mail/mailboxes/imap-b2/folders') return { containers: [{ id: 'INBOX', role: 'inbox' }] };
    if (path.startsWith('/v1/mail/mailboxes/gmail-a1/messages')) return { items: [item('1', { flags: ['flagged'] }), item('2')], next_cursor: null, next: null };
    if (path.startsWith('/v1/mail/mailboxes/imap-b2/messages')) return { items: [item('3')], next: null };
    return {};
  };
  const src = createSource({ demo: false, client: createClient({ transport }) });
  const accounts = await src.accounts();
  assert.equal(accounts.length, 2);
  const sent = await src.list({ folder: 'sent', accounts });
  assert.equal(sent.items.length, 2, 'only the account that has a Sent folder answers');
  assert.ok(log.some(l => l.includes('container=%5BGmail%5D%2FSent%20Mail')), log.join('\n'));
  assert.ok(!log.some(l => l.startsWith('GET /v1/mail/mailboxes/imap-b2/messages?container=SENT')));
  const starred = await src.list({ folder: 'starred', accounts });
  assert.equal(starred.items.length, 2);
  log.length = 0;
  const r = await src.search('from:a is:starred budget', { accounts });
  const q = decodeURIComponent((log.find(l => l.includes('gmail-a1/messages')) || '').split('q=')[1] || '');
  assert.equal(q.split('&')[0], 'from:a budget', 'is:starred is not sent to the server');
  assert.ok(r.rows.length >= 1 && r.rows.every(x => x.starred), 'is:starred is applied on what comes back');
  const neg = await src.search('-from:zzz', { accounts });
  assert.ok(neg.rows.length === 3);
});

test('attachments without a scan field (the real API) are offered, with a neutral badge; only an explicit scan state restricts', () => {
  const h = makeH();
  const m = { id: 'm1', mailbox: 'gmail-a1' };
  const noScan = attachmentHtml(h, m, { id: 'p0', name: 'invoice.pdf', mime: 'application/pdf', size: 10 }, { hidden: false, mailbox: 'gmail-a1' });
  assert.ok(noScan.includes('Download') && noScan.includes('Preview') && noScan.includes('Checked when you open it') && !noScan.includes('Scanning'));
  assert.ok(scanBadgeHtml(h, undefined, '').includes('ma-scan-on_request'));
  const scanning = attachmentHtml(h, m, { id: 'p0', name: 'a.pdf', mime: 'application/pdf', size: 10, scan: 'scanning' }, { hidden: false, mailbox: 'gmail-a1' });
  assert.ok(!scanning.includes('Preview'));
});

test('snoozed is a coming-soon page, not a list of the inbox', () => {
  const app = read('js/mail-app/app.js');
  assert.ok(/'snoozed'\]\.includes\(S\.route\.name\)/.test(app) && /r === 'snoozed'/.test(app));
});
