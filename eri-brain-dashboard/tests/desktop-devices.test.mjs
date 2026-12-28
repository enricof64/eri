// SPDX-License-Identifier: MPL-2.0
// Settings: the list of computers signed in with ERI Desktop (pure rules, server parity, nginx route, keys).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DEVICE_ID, MAX_DEVICES, isDeviceId, normalizeDevices } from '../js/settings/desktop-devices-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('normalizeDevices: online first, then latest seen; bad rows and ids dropped; times in ms', () => {
  const v = normalizeDevices({ enabled_on_server: true, devices: [
    { id: 'dsk_aaaaaaaaaaaa', name: 'Old laptop', created: 100, last_seen: 200, online: false },
    { id: 'dsk_bbbbbbbbbbbb', name: 'Nova desk', created: 150, last_seen: null, online: true },
    { id: 'dsk_cccccccccccc', name: 'Luna mini', created: 300, last_seen: 900, online: false },
    { id: '../x', name: 'bad' }, { name: 'no id' }, null,
  ] });
  assert.equal(v.enabled, true);
  assert.deepEqual(v.devices.map(d => d.name), ['Nova desk', 'Luna mini', 'Old laptop']);
  assert.equal(v.devices[1].lastSeen, 900000);
  assert.equal(v.devices[0].lastSeen, null);
  assert.deepEqual(normalizeDevices(null), { enabled: false, devices: [] });
});

test('isDeviceId only for real ids (nothing else ever reaches a URL)', () => {
  assert.equal(isDeviceId('dsk_0123456789ab'), true);
  for (const bad of ['', 'dsk_', 'dsk_0123456789abc', '../../x', 'dsk_0123456789AB', 'abc/def', undefined]) assert.equal(isDeviceId(bad), false, String(bad));
});

test('parity: id shape and limit match desktops.py; the route is in its own nginx location with both methods and nothing wider', () => {
  const py = read('../../brain-assist/assist/desktops.py');
  assert.match(py, /"dsk_" \+ secrets\.token_hex\(6\)/);
  assert.match(py, new RegExp(`MAX_DEVICES_PER_USER = ${MAX_DEVICES}\\b`));
  assert.match(py, /@router\.get\("\/devices"\)/);
  assert.match(py, /@router\.delete\("\/devices\/\{dev_id\}"\)/);
  assert.ok(DEVICE_ID.test('dsk_' + 'ab01'.repeat(3)));
  const conf = read('../nginx.conf');
  const m = /location ~ "(\^\/assist\/v1\/\(desktop\/devices[^"]*)" \{/.exec(conf);
  assert.ok(m, 'desktop/devices location');
  const re = new RegExp(m[1]);
  assert.ok(re.test('/assist/v1/desktop/devices') && re.test('/assist/v1/desktop/devices/dsk_0123456789ab'));
  for (const no of ['/assist/v1/desktop/ws', '/assist/v1/desktop/devices/x', '/assist/v1/desktop/devices/dsk_0123456789ab/x', '/assist/v1/desktop/devices/']) assert.ok(!re.test(no), no);
  // the same guards as the other own-location blocks
  const block = conf.slice(conf.indexOf(m[0]), conf.indexOf('\n    }\n', conf.indexOf(m[0])));
  assert.match(block, /if \(\$assist_cross_origin\) \{ return 403; \}/);
  assert.match(block, /if \(\$imp_active\) \{ return 403; \}/);
  assert.match(block, /proxy_set_header Authorization "";/);
});

test('every key the screen uses exists in en and it (web and errors)', () => {
  const keys = new Set([...read('../js/settings/desktop-devices.js').matchAll(/tab\.sistema\.desktops\.[a-z_]+/g)].map(m => m[0]));
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(read(`../../i18n/src/${lang}/web.json`));
    const err = JSON.parse(read(`../../i18n/src/${lang}/errors.json`));
    for (const k of keys) assert.ok(k in web, `${lang}: ${k}`);
    for (const c of ['error.desktop.login_required', 'error.desktop.not_found']) assert.ok(c in err, `${lang}: ${c}`);
  }
});
