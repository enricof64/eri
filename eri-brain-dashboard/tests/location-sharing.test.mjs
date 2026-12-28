// SPDX-License-Identifier: MPL-2.0
// Settings: my location (pure rules, server parity, nginx route, keys). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { FAMILY, normalizeSharing, outcomeKind, sharingPatch } from '../js/settings/location-sharing-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('normalizeSharing: history needs sharing, defaults, log rows without places', () => {
  const v = normalizeSharing({ share_with: ['family'], share_history: true, notify_on_lookup: false, dawarich_connected: true,
    recent_lookups: [{ ts: 1000, requester: 'luna', requester_name: 'Luna', outcome: 'shown', lat: 1, lon: 2 }, { ts: 'x', requester: 'nova', outcome: 'error:boom' }] });
  assert.deepEqual([v.share, v.history, v.notify, v.dawarich], [true, true, false, true]);
  assert.deepEqual(v.lookups[0], { when: 1000000, who: 'Luna', outcome: 'shown' });
  assert.deepEqual(v.lookups[1], { when: null, who: 'nova', outcome: 'error' });
  assert.ok(!('lat' in v.lookups[0]));
  assert.equal(normalizeSharing({ share_with: [], share_history: true }).history, false);     // never history without the audience
  assert.deepEqual(normalizeSharing(null), { share: false, history: false, notify: true, dawarich: null, lookups: [] });
  assert.equal(normalizeSharing({ share_with: ['everyone'] }).share, false);
});

test('sharingPatch: three switches, off cascades to history, never user_id', () => {
  assert.deepEqual(sharingPatch('share', true), { share_with: [FAMILY] });
  assert.deepEqual(sharingPatch('share', false), { share_with: [], share_history: false });
  assert.deepEqual(sharingPatch('history', true), { share_history: true });
  assert.deepEqual(sharingPatch('notify', false), { notify_on_lookup: false });
  assert.equal(sharingPatch('user_id', true), null);
  for (const f of ['share', 'history', 'notify']) assert.ok(!('user_id' in sharingPatch(f, true)));
  assert.equal(outcomeKind('shown'), 'shown'); assert.equal(outcomeKind('denied_consent'), 'denied'); assert.equal(outcomeKind('no_connector'), 'gap');
});

test('parity with location.py, the nginx route and the keys', () => {
  const py = read('../../brain-assist/assist/location.py');
  assert.match(py, /SHARE_TARGETS = \("family",\)/);
  assert.match(py, /router = APIRouter\(prefix="\/v1\/app\/location"\)/);
  assert.match(py, /@router\.get\("\/sharing"\)/); assert.match(py, /@router\.put\("\/sharing"\)/);
  const conf = read('../nginx.conf');
  const m = /location ~ "(\^\/assist\/v1\/\(app\/location\/sharing[^"]*)" \{/.exec(conf);
  assert.ok(m); const re = new RegExp(m[1]);
  assert.ok(re.test('/assist/v1/app/location/sharing'));
  for (const no of ['/assist/v1/app/location/points', '/assist/v1/app/location/current', '/assist/v1/app/location/sharing/x']) assert.ok(!re.test(no), no);
  const used = new Set([...read('../js/settings/location-sharing.js').matchAll(/tab\.sistema\.locshare\.[a-z_]+(?![\w.])/g)].map(x => x[0]));
  for (const k of ['shown', 'denied', 'gap']) used.add(`tab.sistema.locshare.result_${k}`);
  used.delete('tab.sistema.locshare.result_');
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(read(`../../i18n/src/${lang}/web.json`));
    for (const k of used) assert.ok(k in web, `${lang}: ${k}`);
  }
});
