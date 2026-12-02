// SPDX-License-Identifier: AGPL-3.0-only
// Audit V7-M2: nosniff / no-referrer / frame protection on EVERY response, not just `location /`.
// nginx quirk: a location with ANY add_header of its own drops every add_header inherited from the
// server block, so the rule is checked on the EFFECTIVE set of each location, not on the text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');

function block(start) {   // body of the `{…}` opened at conf[start-1]
  let depth = 1, i = start;
  while (depth && i < conf.length) { const c = conf[i++]; if (c === '{') depth++; else if (c === '}') depth--; }
  return conf.slice(start, i - 1);
}
const flatten = body => { let flat = '', depth = 0; for (const c of body) { if (c === '{') depth++; else if (c === '}') depth--; else if (!depth) flat += c; } return flat; };
const ADD = /^\s*add_header\s+(\S+)\s+("(?:[^"\\]|\\.)*"|\S+?)(\s+always)?\s*;/gm;   // a `;` inside the quoted value is not the end
const headersOf = body => [...flatten(body).matchAll(ADD)].map(m => [m[1].toLowerCase(), m[2].replace(/^"|"$/g, ''), !!m[3]]);
const srv = (() => { const i = conf.indexOf('  server {'); return { start: i + '  server {'.length }; })();
const serverBody = block(srv.start);
const serverHeaders = headersOf(serverBody);
const locations = [];
{
  // a quoted regex head (`~ "…{0,47}…"`) holds `{` of its own: match the quotes first
  const re = /^\s*location\s+((?:~\*?\s+)?"[^"]*"\s*|[^{]+)\s*\{/gm; let m;
  while ((m = re.exec(serverBody))) {
    let depth = 1, i = re.lastIndex;
    while (depth && i < serverBody.length) { const c = serverBody[i++]; if (c === '{') depth++; else if (c === '}') depth--; }
    locations.push({ head: m[1].trim(), body: serverBody.slice(re.lastIndex, i - 1) });
  }
}
const effective = l => { const own = headersOf(l.body); return own.length ? own : serverHeaders; };
const get = (hs, n) => hs.filter(([k]) => k === n).map(([, v]) => v);

test('the server block sets the four baseline headers, always', () => {
  for (const n of ['x-content-type-options', 'referrer-policy', 'x-frame-options', 'permissions-policy']) assert.equal(get(serverHeaders, n).length, 1, n);
  assert.ok(locations.length >= 15, 'the location parser found ' + locations.length);
});

test('every location answers with nosniff, no-referrer and a frame rule', () => {
  for (const l of locations) {
    if (/^\s*internal;/m.test(l.body)) continue;   // never reachable from a browser
    const h = effective(l);
    assert.deepEqual(get(h, 'x-content-type-options'), ['nosniff'], l.head);
    assert.deepEqual(get(h, 'referrer-policy'), ['no-referrer'], l.head);
    const xfo = get(h, 'x-frame-options');
    assert.equal(xfo.length, 1, l.head);
    assert.ok(['DENY', 'SAMEORIGIN'].includes(xfo[0]), l.head);
  }
});

test('every add_header carries `always` (error answers too)', () => {
  const where = [{ head: 'server', body: serverBody.split(/^\s*location\s/m)[0] }, ...locations];
  let seen = 0;
  for (const l of where) for (const [k, v, always] of headersOf(l.body)) { seen++; assert.ok(always, `${l.head}: ${k} ${v.slice(0, 30)}`); }
  assert.ok(seen > 30, 'parsed ' + seen);
});

test('/assist/ keeps the upstream CSP/PP (no second policy from nginx) and SAMEORIGIN framing', () => {
  const a = locations.find(l => /^~ "\^\/assist\//.test(l.head));
  assert.ok(a, 'assist location');
  const h = headersOf(a.body);
  assert.deepEqual(get(h, 'x-frame-options'), ['SAMEORIGIN']);
  assert.deepEqual(get(h, 'content-security-policy'), []);
  assert.deepEqual(get(h, 'permissions-policy'), []);
  for (const n of ['X-Content-Type-Options', 'Referrer-Policy', 'X-Frame-Options']) assert.match(a.body, new RegExp(`proxy_hide_header\\s+${n};`), n);
});

test('proxied API locations hide the upstream copies so each header appears once', () => {
  for (const l of locations.filter(x => /proxy_pass/.test(x.body) && !/^\s*internal;/m.test(x.body)))
    for (const n of ['X-Content-Type-Options', 'Referrer-Policy', 'X-Frame-Options']) assert.match(l.body, new RegExp(`proxy_hide_header\\s+${n};`), `${l.head} ${n}`);
});

test('microphone stays allowed for the dashboard documents (voice chat, dictation); camera/geolocation never', () => {
  const root = locations.find(l => l.head === '/');
  const pp = get(headersOf(root.body), 'permissions-policy')[0];
  assert.match(pp, /microphone=\(self\)/);
  for (const f of ['camera', 'geolocation', 'payment', 'usb']) assert.match(pp, new RegExp(`${f}=\\(\\)`), f);
  assert.match(get(serverHeaders, 'permissions-policy')[0], /microphone=\(self\)/);
});

test('location / keeps its CSP: frame-ancestors none, and blob: frames only where a viewer needs them', () => {
  const root = locations.find(l => l.head === '/');
  const csp = get(headersOf(root.body), 'content-security-policy')[0];
  assert.match(csp, /frame-ancestors 'none'/);
  assert.match(csp, /object-src 'none'/);
  assert.match(csp, /script-src 'self'(;|$)/);
});

test('static JSON locations (sessions/graphs) and config.js carry a locked-down CSP', () => {
  for (const h of ['/sessions/', '/graphs/', '/graphs-global/', '= /config.js']) {
    const l = locations.find(x => x.head === h); assert.ok(l, h);
    assert.match(get(headersOf(l.body), 'content-security-policy')[0] || '', /default-src 'none'; frame-ancestors 'none'/, h);
  }
});

test('push-sw.js has no CSP header (a worker answers by the policy of its own script) and no mic', () => {
  const l = locations.find(x => x.head === '= /push-sw.js');
  assert.deepEqual(get(headersOf(l.body), 'content-security-policy'), []);
  assert.match(get(headersOf(l.body), 'permissions-policy')[0], /microphone=\(\)/);
});

test('nginx limits: no config line near 4096 bytes (a parameter over 4096 is «too long parameter»)', () => {
  const longest = Math.max(...conf.split('\n').map(x => Buffer.byteLength(x)));
  assert.ok(longest < 4000, 'longest line ' + longest);
  // every quoted parameter too, after envsubst-style growth of ~100 bytes
  for (const m of conf.matchAll(/"((?:[^"\\\n]|\\.)*)"/g)) assert.ok(Buffer.byteLength(m[1]) < 4000, m[1].slice(0, 60));
});
