// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §857: Settings → Sicurezza di ERI Code. The model (tolerant of an empty answer, hosts, toolchain patches), the route and the
// nginx entry, and the strings in both languages.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/safety-settings-model.js';
import { locate } from '../js/tabs/settings-pages-model.js';

test('normalize: an empty or odd answer gives the shipped defaults, junk is dropped', () => {
  const d = M.normalize({});
  assert.deepEqual(d.settings, { relaxed: true, known_hosts_extra: [], own_toolchain: M.TOOLCHAIN, default_autonomy: 'classic', human_gate_default: true });
  assert.equal(d.maxHosts, 20); assert.deepEqual(d.locked.hard, []); assert.deepEqual(d.audit, []);
  const v = M.normalize({ settings: { relaxed: false, own_toolchain: ['pytest', 'rm'], default_autonomy: 'yolo', known_hosts_extra: ['docs.example.org', 5] },
    audit: [{ at: 1, by: 'web', fields: ['relaxed'] }, null, { at: 2, by: 'robot', fields: 'x' }], locked: { hard_denies: ['secret_scan'] } });
  assert.equal(v.settings.relaxed, false); assert.deepEqual(v.settings.own_toolchain, ['pytest']); assert.equal(v.settings.default_autonomy, 'classic');
  assert.deepEqual(v.settings.known_hosts_extra, ['docs.example.org', '5']); assert.deepEqual(v.locked.hard, ['secret_scan']);
  assert.deepEqual(v.audit.map(a => [a.at, a.by]), [[2, 'app'], [1, 'web']]);       // newest first, an unknown client is «app»
});

test('parseHosts: the same rule as the server, before the request', () => {
  assert.deepEqual(M.parseHosts('Docs.Example.org\n docs.example.org, pypi.org;').hosts, ['docs.example.org', 'pypi.org']);
  for (const bad of ['localhost', '10.0.0.1', 'nas.local', 'a.example', 'x', 'exa mple.org', 'https://a.org']) {
    assert.deepEqual(M.parseHosts(bad).invalid, [bad], bad);
  }
  assert.ok(M.parseHosts(Array.from({ length: 21 }, (_, i) => `h${i}.example.org`).join('\n')).invalid.length > 0);
});

test('patches: whole catalogue entries, in the shipped order', () => {
  assert.deepEqual(M.toggled(['pytest', 'go'], 'cargo', true), ['pytest', 'go', 'cargo']);
  assert.deepEqual(M.toggled(['pytest', 'go'], 'pytest', false), ['go']);
  assert.deepEqual(M.patch('own_toolchain', ['go', 'pytest', 'rm']), { own_toolchain: ['pytest', 'go'] });
  assert.deepEqual(M.patch('relaxed', false), { relaxed: false });
  assert.equal(M.notAllowed({ code: 'safety.not_allowed', status: 403 }), true); assert.equal(M.notAllowed({ status: 500 }), false);
});

test('the section is reachable: the old and the new id, in Settings pages, the nginx location and both languages', () => {
  const r = locate('sicurezza', undefined, { isAdmin: false }, true);
  assert.equal(r.card, 'safety');
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const m = conf.match(/location ~ "\^\/assist\/v1\/\((crews\|[^"]*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + m[1] + ')$');
  assert.ok(re.test('/assist/v1/app/settings/safety')); assert.ok(!re.test('/assist/v1/app/settings/safety/x') && !re.test('/assist/v1/app/settings/safety2'));
  for (const lang of ['en', 'it']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    const s = j.tab.sistema;
    assert.ok(s.section.sicurezza && j.settings2.card.safety.title && j.settings2.card.safety.sub, lang);
    for (const id of M.TOOLCHAIN) assert.ok(s.safety.tool[id], `${lang} tool ${id}`);
    for (const id of M.AUTONOMY) assert.ok(s.safety.level[id], `${lang} level ${id}`);
    for (const k of ['armed', 'not_armed', 'hard']) assert.ok(Object.keys(s.safety[k]).length >= 3, `${lang} ${k}`);
  }
});
