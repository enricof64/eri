// SPDX-License-Identifier: MPL-2.0
// Settings: how ERI notifies you (pure rules, server parity, nginx route, keys). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { CHANNELS, briefingTimePatch, categoryPatch, channelProblem, normalizePrefs } from '../js/settings/notify-prefs-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const view = { categories: { briefing: 'push', alert: 'both', job: 'whatsapp' }, defaults: { briefing: 'push', alert: 'both', job: 'push' },
  category_names: ['briefing', 'alert', 'job'], available: { push: true, whatsapp: false }, push_devices: 2, webpush_devices: 1, apns_devices: 0,
  push_stale_devices: 1, briefing_enabled: null, briefing_time: '07:30' };

test('normalizePrefs: categories, devices, whatsapp, briefing', () => {
  const p = normalizePrefs(view);
  assert.deepEqual(p.categories.map(c => [c.id, c.channel, c.isDefault]), [['briefing', 'push', true], ['alert', 'both', true], ['job', 'whatsapp', false]]);
  assert.deepEqual(p.devices, { phones: 2, browsers: 1, iphones: 0, stale: 1 });
  assert.equal(p.whatsapp, false); assert.equal(p.push, true);
  assert.equal(p.briefingEnabled, null); assert.equal(p.briefingTime, '07:30');
  assert.equal(normalizePrefs({ ...view, briefing_time: '7h' }).briefingTime, '');
  assert.deepEqual(normalizePrefs(null).categories, []);
  // a channel from a newer server falls back to the default, a new category is kept under its id
  const n = normalizePrefs({ ...view, categories: { alert: 'telepathy' }, category_names: ['alert', 'digest'] });
  assert.deepEqual(n.categories.map(c => [c.id, c.channel]), [['alert', 'both'], ['digest', 'push']]);
});

test('patches: only known categories and channels, only HH:MM', () => {
  assert.deepEqual(categoryPatch('alert', 'both', ['alert']), { categories: { alert: 'both' } });
  assert.equal(categoryPatch('alert', 'sms', ['alert']), null);
  assert.equal(categoryPatch('other', 'push', ['alert']), null);
  assert.equal(categoryPatch('alert', 'push', null), null);
  assert.deepEqual(briefingTimePatch(' 06:05 '), { briefing_time: '06:05' });
  for (const bad of ['', '24:00', '6:05', '06:5', 'ab']) assert.equal(briefingTimePatch(bad), null, bad);
});

test('channelProblem warns, never forbids', () => {
  const p = normalizePrefs(view);
  assert.equal(channelProblem('whatsapp', p), 'whatsapp');
  assert.equal(channelProblem('push', p), '');
  assert.equal(channelProblem('push', { push: false, whatsapp: true }), 'push');
  assert.equal(channelProblem('both', { push: false, whatsapp: false }), 'push');
});

test('parity with notify.py, the nginx location and the keys', () => {
  const py = read('../../brain-assist/assist/notify.py');
  const ch = /CHANNELS = \(([^)]*)\)/.exec(py)[1].match(/"(\w+)"/g).map(s => s.slice(1, -1));
  assert.deepEqual(ch, CHANNELS);
  const cats = /CATEGORIES = \(([^)]*)\)/.exec(py)[1].match(/"(\w+)"/g).map(s => s.slice(1, -1));
  assert.match(py, /router = APIRouter\(prefix="\/v1\/app\/notify"\)/);
  const conf = read('../nginx.conf');
  const m = /location ~ "(\^\/assist\/v1\/\(app\/notify\/prefs[^"]*)" \{/.exec(conf);
  assert.ok(m); const re = new RegExp(m[1]);
  assert.ok(re.test('/assist/v1/app/notify/prefs') && !re.test('/assist/v1/app/notify/send') && !re.test('/assist/v1/app/notify/prefs/x'));
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(read(`../../i18n/src/${lang}/web.json`));
    for (const c of cats) for (const k of ['cat', 'cat_hint']) assert.ok(`tab.sistema.notify.${k}.${c}` in web, `${lang} ${k} ${c}`);
    for (const c of CHANNELS) assert.ok(`tab.sistema.notify.channel.${c}` in web, `${lang} ${c}`);
    const used = new Set([...read('../js/settings/notify-prefs.js').matchAll(/tab\.sistema\.notify\.[a-z_]+(?![.\w])/g)].map(x => x[0]));
    for (const k of used) assert.ok(k in web || k.endsWith('.cat') || k.endsWith('.channel') || k.endsWith('.cat_hint') || k.endsWith('_'), `${lang}: ${k}`);
    for (const k of ['problem_push', 'problem_whatsapp']) assert.ok(`tab.sistema.notify.${k}` in web);
  }
});
