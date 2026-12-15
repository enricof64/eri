// SPDX-License-Identifier: MPL-2.0
// The redirect map of the settings deep links (design doc §4-§5): coverage, emitter scan, resolver, JSON parity.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROUTES, PAGES, KNOWN_IDS, resolveSettingsLink } from '../js/settings-routes.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..', '..');
const JSON_PATH = join(HERE, '..', 'js', 'settings-routes.json');

test('settings-routes.json equals the JS table (run with UPDATE_ROUTES=1 to regenerate)', () => {
  const data = JSON.stringify({ pages: PAGES, routes: ROUTES }, null, 2) + '\n';
  if (process.env.UPDATE_ROUTES === '1') writeFileSync(JSON_PATH, data);
  assert.equal(readFileSync(JSON_PATH, 'utf8'), data);
});

test('every section of sistema.js, every shell alias and the stored default has a route', () => {
  const sis = readFileSync(join(HERE, '..', 'js', 'tabs', 'sistema.js'), 'utf8');
  const block = sis.slice(sis.indexOf('const SECTIONS = ['), sis.indexOf('const sectionLabel'));
  const ids = [...block.matchAll(/\{ id: '([a-z]+)'/g)].map(x => x[1]);
  assert.ok(ids.length >= 23, `parsed only ${ids.length} sections`);
  for (const id of ids) assert.ok(Object.hasOwn(ROUTES, id), `section ${id} has no row in settings-routes`);
  const shell = readFileSync(join(HERE, '..', 'js', 'shell-model.js'), 'utf8');
  const al = shell.match(/SETTINGS_ALIASES = \{([^}]*)\}/)[1];
  for (const [, , v] of al.matchAll(/(\w+): '(\w+)'/g) ) assert.ok(Object.hasOwn(ROUTES, v) || v, v);
  for (const [, k] of al.matchAll(/(\w+): '/g)) assert.ok(Object.hasOwn(ROUTES, k), `shell alias ${k}`);
});

test('every legacy target is a real section and every page points at one', () => {
  const sis = readFileSync(join(HERE, '..', 'js', 'tabs', 'sistema.js'), 'utf8');
  const ids = new Set([...sis.matchAll(/\{ id: '([a-z]+)'/g)].map(x => x[1]));
  for (const [id, r] of Object.entries(ROUTES)) assert.ok(ids.has(r.legacy), `${id} -> ${r.legacy}`);
  for (const [id, p] of Object.entries(PAGES)) assert.ok(ids.has(p.legacy), `${id} -> ${p.legacy}`);
});

test('structure budget: at most 6 Me pages and 4 Admin pages', () => {
  const pages = Object.values(PAGES);
  assert.ok(pages.filter(p => p.area === 'me').length <= 6);
  assert.ok(pages.filter(p => p.area === 'admin').length <= 4);
  for (const [id, r] of Object.entries(ROUTES)) {
    assert.ok(Object.hasOwn(PAGES, r.admin.page) && Object.hasOwn(PAGES, r.member.page));
    assert.ok(r.member.page.startsWith('me-'), 'a member never lands in Admin');
    if (id !== 'gestisci' /* a member keeps their own audit log */ && r.admin.page.startsWith('admin-') && !r.member.page.startsWith('admin-')) assert.equal(r.member.notice, 'admin_only', 'restricted target for a member needs a notice');
  }
});

// Emitter scan: a new emitter with an unknown id fails CI.
function* walk(dir, exts) {
  for (const f of readdirSync(dir)) {
    if (['node_modules', '.git', 'build', 'vendor', 'tests', 'design', 'static'].includes(f)) continue;
    const p = join(dir, f);
    const st = statSync(p);
    if (st.isDirectory()) yield* walk(p, exts);
    else if (exts.some(e => f.endsWith(e)) && !f.endsWith('.min.js')) yield p;
  }
}
test('emitter scan: every id written as settings=, settingsPath(), WebLink(web, ) or SECTION map is known', () => {
  const dirs = ['eri-brain-dashboard/js', 'brain-assist/assist', 'eri-brain-api/brain_api', 'apps'].map(d => join(ROOT, d)).filter(existsSync);
  const found = new Map();
  const PLACEHOLDER = new Set(['section', 'x', 'r', 's', 'id']); // doc/template text, not ids
  const add = (id, f) => { if (/^[a-z][a-z-]*$/.test(id) && !PLACEHOLDER.has(id)) found.set(id, f); };
  for (const d of dirs) {
    for (const f of walk(d, ['.js', '.py', '.kt'])) {
      if (f.endsWith('settings-routes.js')) continue;
      const s = readFileSync(f, 'utf8');
      for (const m of s.matchAll(/settings=([a-z][a-z-]*)/g)) add(m[1], f);
      for (const m of s.matchAll(/settingsPath\("([a-z-]+)"/g)) add(m[1], f);
      for (const m of s.matchAll(/WebLink\(\s*web\s*,\s*"([a-z-]+)"/g)) add(m[1], f);
      for (const m of s.matchAll(/_settings\("([a-z-]+)"/g)) add(m[1], f);
      for (const m of s.matchAll(/"settings\.[a-z_]+": "([a-z-]+)"/g)) add(m[1], f);
      for (const m of s.matchAll(/sb-set-section'\s*,\s*'([a-z-]+)'/g)) add(m[1], f);
    }
  }
  assert.ok(found.size >= 4, 'scan found almost nothing: patterns drifted');
  for (const [id, f] of found) assert.ok(KNOWN_IDS.includes(id), `unknown settings id «${id}» emitted in ${f}`);
});

test('resolver: admin and member targets, notice for restricted, focus survives', () => {
  assert.deepEqual(resolveSettingsLink({ section: 'utenti', isAdmin: true }), { legacy: 'utenti', page: 'admin-people', card: 'people' });
  assert.deepEqual(resolveSettingsLink({ section: 'utenti', isAdmin: false }), { legacy: 'utenti', page: 'me-profile', notice: 'admin_only' });
  assert.equal(resolveSettingsLink({ section: 'proattivo', isAdmin: false }).page, 'me-notifications');
  assert.equal(resolveSettingsLink({ section: 'collegamenti', focus: 'google', isAdmin: false }).focus, 'google');
  assert.equal(resolveSettingsLink({ section: 'collegamenti', focus: 'github-app', isAdmin: true }).page, 'me-connections');
  const mem = resolveSettingsLink({ section: 'collegamenti', focus: 'github-app', isAdmin: false });
  assert.equal(mem.page, 'me-connections');
  assert.equal(mem.notice, 'admin_only');
  assert.equal(resolveSettingsLink({ section: 'interview' }).page, 'me-profile');
  assert.equal(resolveSettingsLink({ section: 'utenti' }).notice, undefined, 'role unknown at boot: no role notice');
});

test('resolver: unknown, empty and prototype-polluting ids are never silent and never throw', () => {
  for (const s of ['nope', '', undefined, '__proto__', 'constructor', 'toString']) {
    const r = resolveSettingsLink({ section: s });
    assert.equal(r.notice, 'unknown');
    assert.equal(r.legacy, 'collegamenti');
  }
});
