// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §825: the Map tab's basemap model (pure), the nginx location that carries it, the vendored libraries.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import {
  planBasemap, templateProblem, providerBody, attributionParts, basemapDown, privacyKey, modeLabelKey, clampZoom,
  SELF_TILES, PROVIDER_TILES, PROVIDER_STYLE, FAILURE_LIMIT,
} from '../js/tabs/map-basemap-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const KEY = 'FAKEKEY0123456789abcdef';
const RASTER = 'https://{s}.tiles.example.net/styles/basic/{z}/{x}/{y}.png?key={key}';

test('plan: self-hosted vector basemap by default, themed and in the UI language', () => {
  const p = planBasemap({ mode: 'self', fallback: null }, { lang: 'it', dark: true });
  assert.equal(p.engine, 'vector');
  assert.equal(p.url, SELF_TILES);
  assert.equal(p.flavor, 'dark');
  assert.equal(p.lang, 'it');
  assert.equal(p.maxNativeZoom, 15);
  assert.deepEqual(p.attribution, { kind: 'self' });
  assert.equal(planBasemap({ mode: 'self' }, { dark: false }).flavor, 'light');
});

test('plan: the URLs are always paths on this origin, never a third party', () => {
  for (const cfg of [{ mode: 'self' },
    { mode: 'provider', provider: { kind: 'raster_url', attribution: 'x', max_zoom: 18 } },
    { mode: 'provider', provider: { kind: 'style_url', attribution: 'x', max_zoom: 18 } }]) {
    const p = planBasemap(cfg);
    assert.match(p.url, /^\/assist\/v1\/map\//);
    assert.ok(!/https?:/.test(p.url));
  }
  assert.equal(PROVIDER_TILES, '/assist/v1/map/basemap/tile/{z}/{x}/{y}');
  assert.equal(PROVIDER_STYLE, '/assist/v1/map/basemap/style');
});

test('plan: external raster and style providers keep their zoom and required attribution', () => {
  const r = planBasemap({ mode: 'provider', provider: { kind: 'raster_url', attribution: '(c) Example Maps', max_zoom: 17, label: 'Example' } });
  assert.deepEqual([r.engine, r.maxZoom, r.maxNativeZoom, r.url], ['raster', 17, 17, PROVIDER_TILES]);
  assert.deepEqual(r.attribution, { kind: 'text', text: '(c) Example Maps' });
  const s = planBasemap({ mode: 'provider', provider: { kind: 'style_url', attribution: 'a', max_zoom: 99 } });
  assert.equal(s.engine, 'style');
  assert.equal(s.maxZoom, 22);
});

test('plan: none, an unservable choice and an older server (legacy raster override kept)', () => {
  assert.equal(planBasemap({ mode: 'none' }).engine, 'none');
  assert.equal(planBasemap({ mode: 'none' }).notice, 'off');
  const f = planBasemap({ mode: 'none', fallback: 'self_unavailable' });
  assert.deepEqual([f.engine, f.notice], ['none', 'fallback_self_unavailable']);
  assert.equal(planBasemap({ mode: 'provider', provider: { kind: 'evil' } }).engine, 'none');
  assert.equal(planBasemap(null).engine, 'none');
  const legacy = planBasemap(null, { legacyUrl: 'https://tiles.example.net/{z}/{x}/{y}.png', legacyAttribution: 'legacy' });
  assert.deepEqual([legacy.engine, legacy.mode], ['raster', 'legacy']);
});

test('template problems mirror the server rules', () => {
  assert.equal(templateProblem(RASTER, 'raster_url'), null);
  assert.equal(templateProblem('https://tiles.example.net/{z}/{x}/{y}{r}.png', 'raster_url'), null);
  assert.equal(templateProblem('https://tiles.example.net/styles/basic/style.json?key={key}', 'style_url'), null);
  const bad = {
    'http://tiles.example.net/{z}/{x}/{y}.png': 'err_https',
    'https://tiles.example.net/{z}/{x}.png': 'err_zxy',
    'https://tiles.example.net/{z}/{x}/{x}/{y}.png': 'err_zxy',
    'https://tiles.example.net/{z}/{x}/{y}/{evil}.png': 'err_placeholders',
    'https://tiles.example.net/{z}/{x}/{y.png': 'err_placeholders',
    'https://user:pw@tiles.example.net/{z}/{x}/{y}.png': 'err_credentials',
    'https://tiles.{s}.example.net/{z}/{x}/{y}.png': 'err_host_placeholder',
    'https://{key}.example.net/{z}/{x}/{y}.png': 'err_host_placeholder',
    'https://tiles.example.net/{z}/{x}/{y}.png#f': 'err_url_chars',
    'https://tiles.example.net/ a/{z}/{x}/{y}.png': 'err_url_chars',
    '': 'err_url_empty',
    'javascript:alert(1)': 'err_https',
  };
  for (const [url, code] of Object.entries(bad)) assert.equal(templateProblem(url, 'raster_url'), `tab.mappa.basemap.${code}`, url);
  assert.equal(templateProblem('https://tiles.example.net/{z}/style.json', 'style_url'), 'tab.mappa.basemap.err_style_placeholders');
});

test('provider body: key only in the body, kept when omitted, removed on request, attribution required', () => {
  const form = { kind: 'raster_url', url: RASTER, key: KEY, attribution: ' (c)  Example Maps ', label: 'Ex', max_zoom: '18', key_param: 'key' };
  const r = providerBody(form);
  assert.equal(r.body.key, KEY);
  assert.equal(r.body.attribution, '(c) Example Maps');
  assert.equal(r.body.max_zoom, 18);
  const keep = providerBody({ ...form, key: '' }, { hasKey: true });
  assert.ok(!('key' in keep.body), 'omitted = keep the stored key');
  assert.equal(providerBody({ ...form, key: '', clearKey: true }, { hasKey: true }).error, 'tab.mappa.basemap.err_key_needed');
  assert.equal(providerBody({ ...form, url: 'https://tiles.example.net/{z}/{x}/{y}.png', key: '', clearKey: true }, { hasKey: true }).body.key, '');
  assert.equal(providerBody({ ...form, key: '' }).error, 'tab.mappa.basemap.err_key_needed');
  assert.equal(providerBody({ ...form, attribution: '  ' }).error, 'tab.mappa.basemap.err_attribution');
  assert.equal(providerBody({ ...form, attribution: '<a href=x>x</a>' }).error, 'tab.mappa.basemap.err_attribution');
  assert.equal(providerBody({ ...form, key: 'a b' }).error, 'tab.mappa.basemap.err_key_chars');
  assert.equal(providerBody({ ...form, url: 'http://x/{z}/{x}/{y}' }).error, 'tab.mappa.basemap.err_https');
  assert.ok(!JSON.stringify(providerBody({ ...form, url: 'nope' })).includes(KEY), 'an error never echoes the key');
});

test('attribution: the own-server links come from the locale and name OpenStreetMap and Protomaps', () => {
  const t = k => ({ 'tab.mappa.basemap.attr_osm': '© OpenStreetMap contributors', 'tab.mappa.basemap.osm_copyright_url': 'https://www.openstreetmap.org/copyright',
    'tab.mappa.basemap.attr_protomaps': 'Protomaps', 'tab.mappa.basemap.protomaps_url': 'https://protomaps.com' })[k];
  const parts = attributionParts({ kind: 'self' }, t);
  assert.deepEqual(parts.map(p => p.text), ['© OpenStreetMap contributors', 'Protomaps']);
  assert.ok(parts.every(p => p.href.startsWith('https://')));
  assert.deepEqual(attributionParts({ kind: 'text', text: 'Provider © 2026' }, t), [{ text: 'Provider © 2026' }]);
  assert.deepEqual(attributionParts(null, t), []);
});

test('failure detection: only when no tile ever loaded', () => {
  assert.equal(basemapDown({ ok: 0, err: FAILURE_LIMIT }), true);
  assert.equal(basemapDown({ ok: 0, err: FAILURE_LIMIT - 1 }), false);
  assert.equal(basemapDown({ ok: 1, err: 99 }), false);
});

test('small helpers', () => {
  assert.equal(clampZoom(40), 22);
  assert.equal(clampZoom(0), 1);
  assert.equal(clampZoom('x'), 19);
  assert.equal(modeLabelKey('nope'), 'tab.mappa.basemap.mode_none');
  assert.equal(privacyKey('provider', { label: 'Ex' }).params.label, 'Ex');
  assert.equal(privacyKey('self').key, 'tab.mappa.basemap.privacy_self');
});

// ── nginx ───────────────────────────────────────────────────────────────────

const conf = read('../nginx.conf');
const m = conf.match(/location ~ "(\^\/assist\/v1\/map\/basemap[^"]*)" \{/);
const body = m && conf.slice(m.index + m[0].length, conf.indexOf('\n    }\n', m.index));

test('nginx: a location of its own for the basemap routes, identity forwarded like the other /assist routes', () => {
  assert.ok(m, 'basemap location');
  const rx = new RegExp(m[1]);
  for (const ok of ['/assist/v1/map/basemap', '/assist/v1/map/basemap/me', '/assist/v1/map/basemap/prefs', '/assist/v1/map/basemap/provider',
    '/assist/v1/map/basemap/test', '/assist/v1/map/basemap/style', '/assist/v1/map/basemap/tile/3/4/5', '/assist/v1/map/basemap/p/fonts/Noto%20Sans/0-255.pbf'])
    assert.match(ok, rx, ok);
  for (const no of ['/assist/v1/map/basemap/', '/assist/v1/map/basemap/other', '/assist/v1/map/basemap/tile/3/4', '/assist/v1/map/basemap/tile/3/4/5/6',
    '/assist/v1/map/basemaps', '/assist/v1/map/tiles/3/4/5.mvt'])
    assert.doesNotMatch(no, rx, no);
  assert.match(body, /if \(\$assist_cross_origin\) \{ return 403; \}/);
  assert.match(body, /if \(\$imp_active\) \{ return 403; \}/);
  assert.match(body, /proxy_set_header X-Brain-Proxy-Secret "\$\{ASSIST_PROXY_SECRET\}";/);
  assert.match(body, /proxy_set_header X-Forwarded-Email \$brain_assist_email;/);
  assert.match(body, /proxy_set_header Authorization "";/);
});

test('nginx: that location sets no add_header (the server-level security headers apply) and hides the upstream copies', () => {
  assert.doesNotMatch(body, /add_header/);
  for (const h of ['X-Content-Type-Options', 'Referrer-Policy', 'X-Frame-Options']) assert.match(body, new RegExp(`proxy_hide_header\\s+${h};`), h);
  assert.match(body, /client_max_body_size 64k;/);
});

test('nginx: the identity-free tile location (self-hosted tiles) forwards no cookie nor identity', () => {
  const t = conf.match(/location ~ "\^\/assist\/v1\/map\/tiles\/[^"]*" \{/);
  assert.ok(t);
  const b = conf.slice(t.index, conf.indexOf('\n    }\n', t.index));
  for (const h of ['Cookie', 'Authorization', 'X-Forwarded-Email', 'X-Auth-Request-Email']) assert.match(b, new RegExp(`proxy_set_header ${h} "";`), h);
  assert.doesNotMatch(b, /X-Brain-Proxy-Secret/);
  assert.match(b, /proxy_hide_header X-Content-Type-Options;/);
});

test('nginx: no line near the 4096-byte limit; the CSP is not widened for the map', () => {
  assert.ok(Math.max(...conf.split('\n').map(x => Buffer.byteLength(x))) < 4000);
  const csp = conf.match(/add_header Content-Security-Policy "default-src 'self'; script-src 'self'[^"]*"/)[0];
  assert.match(csp, /connect-src 'self'( \$\{MATRIX_HOMESERVER_ORIGIN\})?;/);   // the Messages tab adds the homeserver origin (SPEC 833)
  assert.match(csp, /worker-src 'self';/);
  assert.doesNotMatch(csp, /worker-src[^;]*blob/);
});

// ── vendored libraries ──────────────────────────────────────────────────────

test('vendored basemap libraries: files and licences present, no CDN, no eval, no blob worker needed', () => {
  for (const f of ['vendor/protomaps-leaflet/protomaps-leaflet.js', 'vendor/protomaps-leaflet/LICENSE', 'vendor/maplibre-gl/maplibre-gl-csp.js',
    'vendor/maplibre-gl/maplibre-gl-csp-worker.js', 'vendor/maplibre-gl/maplibre-gl.css', 'vendor/maplibre-gl/LICENSE',
    'vendor/maplibre-gl-leaflet/leaflet-maplibre-gl.js', 'vendor/maplibre-gl-leaflet/LICENSE'])
    assert.ok(existsSync(new URL(`../${f}`, import.meta.url)), f);
  const pl = read('../vendor/protomaps-leaflet/protomaps-leaflet.js');
  assert.ok(!/new Function|eval\(|createObjectURL|new Worker/.test(pl));
  assert.ok(!/unpkg|jsdelivr|cdnjs/.test(pl));
  assert.match(read('../vendor/protomaps-leaflet/LICENSE'), /BSD|Redistribution/);
  assert.match(read('../vendor/README.md'), /protomaps-leaflet[\s\S]*5\.1\.0/);
  assert.match(read('../vendor/README.md'), /maplibre-gl[\s\S]*5\.24\.0/);
});

test('the Map tab loads the libraries from vendor/ and the page code names no tile host', () => {
  const src = read('../js/tabs/mappa.js') + read('../js/tabs/map-basemap.js') + read('../js/tabs/map-basemap-model.js');
  assert.match(src, /vendor\/protomaps-leaflet\/protomaps-leaflet\.js/);
  assert.match(src, /setWorkerUrl\(new URL\('vendor\/maplibre-gl\/maplibre-gl-csp-worker\.js'/);
  assert.ok(!/https?:\/\/[a-z]/i.test(src.replace(/\/\/ .*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '')), 'no external URL in the code');
});
