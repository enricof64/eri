// SPDX-License-Identifier: MPL-2.0
// Connections page: status, identity line, grouping, search and the logo registry.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { statusOf, STATUS, identityOf, hostOf, matches, groupByCategory, CATEGORY_ORDER } from '../js/settings/conn-model.js';
import { CONN_ICONS, iconFor, iconSvg, monogram } from '../js/settings/conn-icons.js';
import { ICON_PATHS } from '../js/settings/conn-icon-paths.js';

const here = dirname(fileURLToPath(import.meta.url));

test('status: the integration item wins, else the catalog status', () => {
  assert.equal(statusOf({ it: { state: 'connected' } }), STATUS.CONNECTED);
  assert.equal(statusOf({ it: { state: 'provided_by_server' } }), STATUS.CONNECTED);
  assert.equal(statusOf({ it: { state: 'needs_action' }, configured: true }), STATUS.ATTENTION);
  assert.equal(statusOf({ it: { state: 'off' }, configured: true }), STATUS.OFF);
  assert.equal(statusOf({ configured: true, missing: [] }), STATUS.CONNECTED);
  assert.equal(statusOf({ configured: true, missing: ['url'] }), STATUS.ATTENTION);
  assert.equal(statusOf({ configured: false }), STATUS.OFF);
  assert.equal(statusOf({ instances: 0 }), STATUS.OFF);
  assert.equal(statusOf({ instances: 2, missing: [] }), STATUS.CONNECTED);
  assert.equal(statusOf({ instances: 2, missing: ['x'] }), STATUS.ATTENTION);
});

test('identity: first non-secret field, host for URLs, never a secret', () => {
  const c = { fields: [{ key: 'url' }, { key: 'token', secret: true }, { key: 'user' }] };
  assert.equal(identityOf(c, { url: 'https://cloud.example.org/x', user: 'anna' }), 'anna');
  assert.equal(identityOf(c, { url: 'https://cloud.example.org/x' }), 'cloud.example.org');
  assert.equal(identityOf({ fields: [{ key: 'user', secret: true }] }, { user: 'hidden' }), '');
  assert.equal(identityOf(c, {}), '');
  assert.equal(hostOf('plain text'), 'plain text');
});

test('search: every word, accent- and case-insensitive', () => {
  assert.ok(matches('', 'anything'));
  assert.ok(matches('calend caldav', 'Calendario (CalDAV) eventi'));
  assert.ok(matches('attivita', 'Attività'));
  assert.ok(!matches('foto rubrica', 'Immich foto'));
});

test('grouping follows the category order, unknown last', () => {
  const g = groupByCategory([['a', { category: 'ai' }], ['b', { category: 'zzz' }], ['c', { category: 'posta' }], ['d', {}]], CATEGORY_ORDER);
  assert.deepEqual(g.map(x => x.category), ['posta', 'ai', 'zzz', 'other']);
});

test('every registered logo exists as a vendored file, and the notice lists the licence', () => {
  const dir = join(here, '..', 'vendor', 'brand-icons');
  assert.ok(existsSync(join(dir, 'LICENSE.md')) && existsSync(join(dir, 'README.md')));
  for (const [kind, { mark, color }] of Object.entries(CONN_ICONS)) {
    assert.ok(existsSync(join(dir, `${mark}.svg`)), `${kind}: missing ${mark}.svg`);
    assert.match(color, /^#[0-9A-Fa-f]{6}$/, kind);
  }
  const svg = readFileSync(join(dir, 'github.svg'), 'utf8');
  assert.match(svg, /<path d="/);
  assert.doesNotMatch(svg, /<script|href=/i);
});

test('the inlined paths equal the vendored files, one per file, and render as a decorative currentColor svg', () => {
  const dir = join(here, '..', 'vendor', 'brand-icons');
  const files = readdirSync(dir).filter(f => f.endsWith('.svg')).map(f => f.slice(0, -4)).sort();
  assert.deepEqual(Object.keys(ICON_PATHS).sort(), files);
  for (const f of files) assert.equal(ICON_PATHS[f], readFileSync(join(dir, `${f}.svg`), 'utf8').match(/<path d="([^"]+)"/)[1], f);
  for (const { mark } of Object.values(CONN_ICONS)) {
    const out = iconSvg(mark);
    assert.match(out, /^<svg [^>]*fill="currentColor"[^>]*aria-hidden="true"/);
    assert.match(out, /<path d="[^"]{20,}"\/>/, mark);
    assert.doesNotMatch(out, /href|<script|<image|url\(/i);
  }
});

test('no logo without a CC0 licence is vendored (those services get a monogram)', () => {
  for (const kind of ['forgejo', 'deluge', 'kiwix']) assert.equal(iconFor(kind), null);
});

test('monogram: a clean fallback, never a fake logo', () => {
  assert.equal(monogram('Radarr'), 'Ra');
  assert.equal(monogram('Home Assistant'), 'HA');
  assert.equal(monogram(''), '?');
  assert.equal(iconFor('prowlarr'), null);
  assert.equal(iconFor('forge:github').mark, 'github');
});

test('conn-ui.js evaluates without a temporal-dead-zone error (its module-level wiring runs after its declarations)', async () => {
  globalThis.document ??= { documentElement: {}, addEventListener() {}, querySelector: () => null, querySelectorAll: () => [] };
  const m = await import('../js/settings/conn-ui.js');
  assert.equal(typeof m.wireDialogs, 'function');
  assert.match(m.tileHtml('github', 'GitHub'), /<svg [^>]*aria-hidden="true"/);
  assert.match(m.tileHtml('prowlarr', 'Prowlarr'), /conn-tile--mono/);
});
