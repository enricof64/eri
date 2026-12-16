// SPDX-License-Identifier: MPL-2.0
// SPEC §208: the system browser's half of «Sign in» in ERI Desktop.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { parseParams, callbackUrl, requestTicket, HANDOFF_PATH } from '../js/desktop-login-model.js';

const DASH = new URL('..', import.meta.url).pathname;
const CH = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM';        // RFC 7636 appendix B
const ST = 'abcdefghijklmnop_-ABCDEF';
const TK = 'T'.repeat(43);
const q = o => '?' + new URLSearchParams(o).toString();

test('parseParams accepts the shape the app builds', () => {
  assert.deepEqual(parseParams(q({ port: '49152', state: ST, challenge: CH })), { port: 49152, state: ST, challenge: CH });
  assert.equal(parseParams(q({ port: '1024', state: ST, challenge: CH })).port, 1024);
  assert.equal(parseParams(q({ port: '65535', state: ST, challenge: CH })).port, 65535);
});

test('parseParams refuses everything else', () => {
  const ok = { port: '49152', state: ST, challenge: CH };
  const bad = [
    { port: '1023' }, { port: '65536' }, { port: '80' }, { port: '0x1F90' }, { port: '4915.2' }, { port: '-5000' },
    { port: '' }, { port: ' 49152' }, { port: '049152' },
    { state: 'short' }, { state: ST + '!' }, { state: 'a'.repeat(129) }, { state: '' },
    { challenge: CH.slice(1) }, { challenge: CH + 'a' }, { challenge: CH.replace('E', '+') }, { challenge: '' },
  ];
  for (const b of bad) assert.equal(parseParams(q({ ...ok, ...b })), null, JSON.stringify(b));
  for (const k of Object.keys(ok)) { const { [k]: _, ...rest } = ok; assert.equal(parseParams(q(rest)), null, 'missing ' + k); }
  assert.equal(parseParams(''), null);
  assert.equal(parseParams(undefined), null);
  // a repeated parameter is ambiguous: refused
  assert.equal(parseParams(q(ok) + '&port=2000'), null);
  assert.equal(parseParams(q(ok) + '&state=' + ST), null);
});

test('parseParams ignores (and never returns) other input', () => {
  const r = parseParams(q({ port: '49152', state: ST, challenge: CH, next: 'https://evil.example', host: 'evil.example' }));
  assert.deepEqual(Object.keys(r).sort(), ['challenge', 'port', 'state']);
});

test('callbackUrl is always loopback http and carries exactly ticket and state', () => {
  const u = new URL(callbackUrl({ port: 49152, state: ST }, TK));
  assert.equal(u.origin, 'http://127.0.0.1:49152');
  assert.equal(u.pathname, '/cb');
  assert.deepEqual([...u.searchParams.keys()].sort(), ['state', 'ticket']);
  assert.equal(u.searchParams.get('ticket'), TK);
  assert.equal(u.searchParams.get('state'), ST);
});

test('callbackUrl refuses a ticket that is not a ticket', () => {
  for (const bad of ['', null, undefined, 'x', TK + 'a', TK.slice(1), 'a/b' + TK.slice(3), '&state=1' + TK.slice(8)])
    assert.throws(() => callbackUrl({ port: 49152, state: ST }, bad), /bad ticket/, String(bad));
});

const resp = (status, body, extra = {}) => ({ ok: status >= 200 && status < 300, status, type: 'basic', json: async () => body, ...extra });

test('requestTicket posts the challenge, same origin, no redirect following', async () => {
  let seen;
  const f = async (url, init) => { seen = { url, init }; return resp(200, { ticket: TK }); };
  assert.equal(await requestTicket(f, CH), TK);
  assert.equal(seen.url, HANDOFF_PATH);
  assert.equal(seen.init.method, 'POST');
  assert.equal(seen.init.credentials, 'same-origin');
  assert.equal(seen.init.redirect, 'manual');
  assert.deepEqual(JSON.parse(seen.init.body), { challenge: CH });
});

test('requestTicket classifies the failures', async () => {
  const kind = async f => { try { await requestTicket(f, CH); } catch (e) { return e.kind; } return 'no error'; };
  assert.equal(await kind(async () => { throw new TypeError('x'); }), 'network');
  assert.equal(await kind(async () => resp(0, null, { type: 'opaqueredirect', ok: false })), 'session');
  assert.equal(await kind(async () => resp(401, {})), 'session');
  assert.equal(await kind(async () => resp(403, {})), 'session');
  assert.equal(await kind(async () => resp(429, {})), 'server');
  assert.equal(await kind(async () => resp(500, {})), 'server');
  assert.equal(await kind(async () => resp(200, { ticket: 'short' })), 'bad');
  assert.equal(await kind(async () => resp(200, {})), 'bad');
  assert.equal(await kind(async () => ({ ok: true, status: 200, type: 'basic', json: async () => { throw new Error('html'); } })), 'bad');
});

test('the page: no inline script, nothing happens on load, only same-origin assets', () => {
  const html = readFileSync(join(DASH, 'desktop-login.html'), 'utf8');
  assert.ok(!/<script(?![^>]*\bsrc=)[^>]*>/i.test(html), 'an inline <script> would be refused by the CSP');
  assert.ok(!/\son[a-z]+\s*=/i.test(html), 'no inline event handlers');
  assert.ok(!/(src|href)=["']https?:/i.test(html));
  assert.match(html, /<meta name="referrer" content="no-referrer">/);
  const js = readFileSync(join(DASH, 'js/desktop-login.js'), 'utf8');
  // the handoff is requested from the click handler only
  assert.match(js, /addEventListener\('click', go\)/);
  const outsideGo = js.replace(/async function go\(\)[\s\S]*?\n}\n/, '');
  assert.ok(!/requestTicket\(/.test(outsideGo.replace(/import[^\n]*\n/, '')), 'requestTicket only inside go()');
});

test('every key the page uses exists in both catalogs', () => {
  const html = readFileSync(join(DASH, 'desktop-login.html'), 'utf8');
  const js = readFileSync(join(DASH, 'js/desktop-login.js'), 'utf8');
  const keys = [...html.matchAll(/data-i18n="([^"]+)"/g), ...js.matchAll(/'(desktoplogin\.[a-z_]+)'/g)].map(m => m[1]);
  assert.ok(keys.length >= 8);
  for (const l of ['en', 'it']) {
    const cat = JSON.parse(readFileSync(join(DASH, 'locales', l + '.json'), 'utf8')).desktoplogin;
    for (const k of keys) assert.equal(typeof cat[k.split('.')[1]], 'string', `${l}: ${k}`);
  }
});

test('the image ships the page (the Dockerfile copies the HTML files one by one)', () => {
  const df = readFileSync(join(DASH, 'Dockerfile'), 'utf8');
  assert.match(df, /^COPY eri-brain-dashboard\/desktop-login\.html \/usr\/share\/nginx\/html\/desktop-login\.html$/m);
  assert.match(df, /^COPY eri-brain-dashboard\/js\/ /m);
  assert.match(df, /^COPY eri-brain-dashboard\/css\/ /m);
});
