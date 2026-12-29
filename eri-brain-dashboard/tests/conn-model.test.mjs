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

// ── card lines (updated when, plain error, actions) ─────────────────────────
import { cardLines } from '../js/settings/conn-model.js';
const T = (key, vars, fb) => ({ 'tab.sistema.int.updated': 'Updated {when}', 'tab.sistema.int.last_worked': 'Last worked {when}',
  'tab.sistema.int.reason.consent_expiring': 'Ends soon ({days})', 'tab.sistema.int.reason.needs_reauth': 'Link again',
  'tab.sistema.int.action.reconnect': 'Reconnect', 'tab.sistema.int.action.retry': 'Try again', 'tab.sistema.int.action.configure': 'Configure' }[key] ?? fb ?? key)
  .replace(/\{(\w+)\}/g, (_, k) => (vars || {})[k]);
const ago = v => `ago(${v})`;

test('card lines: a working card says when it was updated and offers only Configure', () => {
  const l = cardLines({ state: 'connected', last_ok_at: 'A', actions: [{ id: 'configure', web: '/?settings=x' }] }, { t: T, ago });
  assert.deepEqual(l, { updated: 'Updated ago(A)', error: '', actions: [{ id: 'configure', label: 'Configure', web: '/?settings=x' }] });
  assert.deepEqual(cardLines({ state: 'connected', checked_at: 'B', actions: [] }, { t: T, ago }).updated, 'Updated ago(B)');
});

test('card lines: a card that needs action shows the translated reason, the last good time and Reconnect', () => {
  const it = { state: 'needs_action', reason: 'consent_expiring', reason_code: 'consent_expiring', reason_args: { days: 5 }, message: 'it text',
    last_ok_at: 'C', actions: [{ id: 'reconnect', web: '/?tab=finanza' }, { id: 'configure', web: '/?tab=finanza' }] };
  const l = cardLines(it, { t: T, ago, configure: false });
  assert.equal(l.error, 'Ends soon (5)');
  assert.equal(l.updated, 'Last worked ago(C)');
  assert.deepEqual(l.actions.map(a => a.id), ['reconnect']);                 // «Configure» dropped where the card has «Manage»
});

test('card lines: an unknown reason falls back to the server message; an old server (no new fields) breaks nothing', () => {
  assert.equal(cardLines({ state: 'needs_action', reason: 'brand_new', message: 'Fallback' }, { t: T, ago }).error, 'Fallback');
  assert.deepEqual(cardLines({ state: 'off', reason: 'not_set' }, { t: T, ago }), { updated: '', error: '', actions: [] });
  assert.deepEqual(cardLines(null, { t: T, ago }), { updated: '', error: '', actions: [] });
});

test('card lines: unknown or malformed actions are dropped', () => {
  const l = cardLines({ state: 'off', actions: [{ id: 'delete' }, null, { id: 'retry' }] }, { t: T, ago });
  assert.deepEqual(l.actions.map(a => a.id), ['retry']);
});
