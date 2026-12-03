// SPDX-License-Identifier: AGPL-3.0-only
// V2-M3: the tiles of a map artifact reach the sandboxed frame through the parent, validated. `node --test`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { parseTileRequest, tileFetcher, listenMapTiles, MAP_PROTOCOL, MAX_INFLIGHT } from '../js/chat/map-tiles-channel.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const ok = { eri: MAP_PROTOCOL, type: 'tile', id: 1, z: 3, x: 2, y: 5 };

test('only a well-formed integer tile request passes', () => {
  assert.deepEqual(parseTileRequest(ok), { id: 1, z: 3, x: 2, y: 5 });
  for (const bad of [null, [], 'x', { ...ok, eri: 'card/1' }, { ...ok, type: 'url' }, { ...ok, z: 16 }, { ...ok, z: -1 },
    { ...ok, x: 8 }, { ...ok, y: -1 }, { ...ok, z: 1.5 }, { ...ok, x: '2' }, { ...ok, id: 0 },
    { ...ok, url: 'http://evil.example/' }, { eri: MAP_PROTOCOL, type: 'tile', id: 1, z: 3, x: 2 }]) {
    assert.equal(parseTileRequest(bad), null, JSON.stringify(bad));
  }
});

test('the fetcher asks the chat proxy path only, with the session cookie, and never throws', async () => {
  const seen = [];
  const f = tileFetcher('/assist', async (url, init) => {
    seen.push([url, init.credentials]);
    return { status: 200, ok: true, arrayBuffer: async () => new ArrayBuffer(4) };
  });
  assert.equal((await f(3, 2, 5)).status, 200);
  assert.deepEqual(seen, [['/assist/v1/map/tiles/3/2/5.mvt', 'same-origin']]);
  assert.equal((await tileFetcher('/a', async () => ({ status: 204, ok: true }))(0, 0, 0)).status, 204);
  assert.equal((await tileFetcher('/a', async () => ({ status: 404, ok: false }))(0, 0, 0)).status, 404);
  assert.equal((await tileFetcher('/a', async () => { throw new Error('down'); })(0, 0, 0)).status, 502);
  const big = tileFetcher('/a', async () => ({ status: 200, ok: true, arrayBuffer: async () => new ArrayBuffer(3 * 1024 * 1024) }));
  assert.equal((await big(0, 0, 0)).status, 413);
});

function harness(type = 'map') {
  const posted = [];
  const win = { handler: null, addEventListener(_, h) { this.handler = h; }, removeEventListener() {} };
  const source = { postMessage: (m, to, tr) => posted.push({ m, to, tr }) };
  const frame = { contentWindow: source, isConnected: true };
  let shown = { frame, type };
  const waiting = [];
  const gate = { release: () => waiting.splice(0).forEach(f => f()), count: () => waiting.length };
  const fetchTile = () => new Promise(r => { waiting.push(() => r({ status: 200, data: new ArrayBuffer(2) })); });
  listenMapTiles({ win, current: s => (s === source ? shown : null), fetchTile });
  return { win, source, posted, gate, setShown: v => { shown = v; }, frame };
}

test('answers only the shown map frame, with its opaque origin', async () => {
  const h = harness();
  await h.win.handler({ source: {}, origin: 'null', data: ok });                 // some other window
  await h.win.handler({ source: h.source, origin: 'https://evil.example', data: ok });
  await h.win.handler({ source: h.source, origin: 'null', data: { ...ok, z: 99 } });
  assert.equal(h.posted.length, 0);
  const p = h.win.handler({ source: h.source, origin: 'null', data: ok });
  h.gate.release();
  await p;
  assert.equal(h.posted.length, 1);
  assert.deepEqual({ ...h.posted[0].m, data: undefined }, { eri: MAP_PROTOCOL, type: 'tile', id: 1, status: 200, data: undefined });
  assert.equal(h.posted[0].to, '*');
});

test('never serves an html artifact frame, nor a frame that is no longer shown', async () => {
  const h = harness('html');
  await h.win.handler({ source: h.source, origin: 'null', data: ok });
  assert.equal(h.posted.length, 0);
  const g = harness('map');
  const p = g.win.handler({ source: g.source, origin: 'null', data: ok });
  g.setShown(null);                                                              // the panel moved on
  g.gate.release();
  await p;
  assert.equal(g.posted.length, 0);
});

test('at most MAX_INFLIGHT requests are open per frame', async () => {
  const h = harness();
  const ps = [];
  for (let i = 1; i <= MAX_INFLIGHT + 4; i++) ps.push(h.win.handler({ source: h.source, origin: 'null', data: { ...ok, id: i } }));
  await Promise.resolve();
  assert.equal(h.gate.count(), MAX_INFLIGHT);       // the extra 4 were dropped, not queued
  h.gate.release();
  await Promise.all(ps);
  assert.equal(h.posted.length, MAX_INFLIGHT);
});

test('the panel wires it, the proxy lets exactly the tile path through, and the frame stays script-only', () => {
  const panel = read('../js/chat/artifacts-panel.js');
  assert.match(panel, /listenMapTiles\(/);
  assert.ok(!panel.includes('postMessage') && !panel.includes('contentWindow'));   // the contract of artifacts.test.mjs
  const conf = read('../nginx.conf');
  // a block of its own (not the big allowlist): no identity, no cookie, no credential goes through it
  const m = conf.match(/location ~ "(\^\/assist\/v1\/map\/tiles[^"]*)" \{([^}]*(?:\{[^}]*\}[^}]*)*)\n    \}/);
  assert.ok(m, 'tile location');
  const re = new RegExp(m[1]);
  assert.ok(re.test('/assist/v1/map/tiles/3/2/5.mvt'));
  for (const no of ['/assist/v1/map/tiles/3/2/5', '/assist/v1/map/tiles/../x/1/1.mvt', '/assist/v1/map/tiles/123/1/1.mvt', '/assist/v1/map/other'])
    assert.ok(!re.test(no), no);
  for (const h of ['Cookie', 'Authorization', 'X-Forwarded-Email']) assert.match(m[2], new RegExp(`proxy_set_header ${h} ""`));
  assert.ok(!m[2].includes('ASSIST_PROXY_SECRET'));
  // and the big allowlist did not grow
  const big = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  assert.ok(!big[1].includes('map/tiles'));
});
