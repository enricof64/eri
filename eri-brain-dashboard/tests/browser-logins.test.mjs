// SPDX-License-Identifier: MPL-2.0
// Settings: saved logins of ERI's browser (pure rules, server parity, nginx route, keys). Fictional sites only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { isSite, normalizeLogins } from '../js/settings/browser-logins-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('isSite: plain host names only, nothing that could change a path', () => {
  for (const ok of ['example.org', 'shop.example.org', 'a-b.example.org', 'localhost']) assert.equal(isSite(ok), true, ok);
  for (const bad of ['', '..', '../x', 'a/b', 'a%2eb', 'Example.org', '-a.org', 'a..org', 'a b', 'x'.repeat(254), null, 4]) assert.equal(isSite(bad), false, String(bad));
});

test('normalizeLogins: valid sites, newest first, dates in ms, no cookies ever', () => {
  const v = normalizeLogins({ enabled: true, results: [
    { site: 'old.example.org', saved_at: 100 }, { site: 'new.example.org', saved_at: 900, cookies: [{ name: 'sid', value: 'x' }] },
    { site: '../bad' }, { site: 'nodate.example.org' }, null ] });
  assert.deepEqual(v.rows.map(r => r.site), ['new.example.org', 'old.example.org', 'nodate.example.org']);
  assert.equal(v.rows[0].savedAt, 900000); assert.equal(v.rows[2].savedAt, null);
  assert.ok(!JSON.stringify(v).includes('cookies'));
  assert.deepEqual(normalizeLogins({ enabled: false, results: [] }), { enabled: false, rows: [] });
  assert.deepEqual(normalizeLogins(null), { enabled: true, rows: [] });
});

test('parity with the server: same host rule, the routes, the nginx location and the keys', () => {
  const st = read('../../brain-assist/assist/browser/state.py');
  const rx = /SITE_RX = re\.compile\(r"([^"]+)"\)/.exec(st)[1];
  assert.equal(new RegExp(rx).source, new RegExp(read('../js/settings/browser-logins-model.js').match(/const SITE = (\/.*\/);/)[1].slice(1, -1)).source);
  const rt = read('../../brain-assist/assist/browser/routes.py');
  assert.match(rt, /@router\.get\("\/logins"\)/); assert.match(rt, /@router\.delete\("\/logins\/\{site\}"\)/);
  const conf = read('../nginx.conf');
  const m = /location ~ "(\^\/assist\/v1\/\(browser\/logins[^"]*)" \{/.exec(conf);
  assert.ok(m); const re = new RegExp(m[1]);
  for (const ok of ['/assist/v1/browser/logins', '/assist/v1/browser/logins/shop.example.org']) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/browser/logins/', '/assist/v1/browser/logins/../x', '/assist/v1/browser/logins/a/b', '/assist/v1/browser/logins/A.org', '/assist/v1/browser/logins/%2e%2e']) assert.ok(!re.test(no), no);
  const used = new Set([...read('../js/settings/browser-logins.js').matchAll(/tab\.sistema\.logins\.[a-z_]+(?![\w.])/g)].map(x => x[0]));
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(read(`../../i18n/src/${lang}/web.json`));
    for (const k of used) assert.ok(k in web, `${lang}: ${k}`);
  }
});
