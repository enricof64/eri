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
