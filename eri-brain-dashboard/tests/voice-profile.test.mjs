// SPDX-License-Identifier: MPL-2.0
// Settings: voice and wake word (pure rules, server parity, nginx route and method guard, keys). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { normalizeWake, wakeStateKey, wasDeleted } from '../js/settings/voice-profile-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('normalizeWake: enrolled, custom, default, garbage; no keyword lines kept', () => {
  const w = normalizeWake({ name: 'Nova', enrolled: true, source: 'custom', label: 'Hey Nova', lines: ['x'], keywords: 'k' });
  assert.deepEqual(w, { name: 'Nova', enrolled: true, custom: true, label: 'Hey Nova' });
  assert.equal(wakeStateKey(w), 'tab.sistema.voiceprof.state_enrolled');
  assert.equal(wakeStateKey(normalizeWake({ name: 'Nova', source: 'custom' })), 'tab.sistema.voiceprof.state_custom');
  assert.equal(wakeStateKey(normalizeWake({ name: 'ERI', source: 'default' })), 'tab.sistema.voiceprof.state_default');
  assert.deepEqual(normalizeWake(null), { name: '', enrolled: false, custom: false, label: '' });
});

test('wasDeleted', () => {
  assert.equal(wasDeleted({ deleted: true, version: 3 }), true);
  assert.equal(wasDeleted({ deleted: false }), false);
  assert.equal(wasDeleted(null), false);
});

test('parity with the server and the nginx guard: wake-word read, voice-profile erase, nothing else', () => {
  const py = read('../../brain-assist/assist/voice/wake_profile.py');
  assert.match(py, /router = APIRouter\(prefix="\/v1\/me"\)/);
  assert.match(py, /@router\.get\("\/wake-word"\)/);
  assert.match(py, /@router\.delete\("\/voice-profile"\)/);
  assert.match(py, /def delete_voice_profile\(p: Principal = Depends\(require_principal\)\)[^\n]*\n    uid = _owner\(p\)/);   // the erase works from a web login
  assert.match(py, /uid = sp\.device_owner\(p\)\s+# the document carries the voiceprint/);                 // the read of the profile stays device-only
  const conf = read('../nginx.conf');
  const at = conf.indexOf('location ~ "^/assist/v1/(me/wake-word|me/voice-profile)$" {');
  assert.ok(at > 0);
  const block = conf.slice(at, conf.indexOf('\n    }\n', at));
  assert.match(block, /if \(\$assist_cross_origin\) \{ return 403; \}/);
  assert.match(block, /if \(\$imp_active\) \{ return 403; \}/);
  const guard = /\$voice_method !~ "(\^[^"]+\$)"/.exec(block);
  assert.ok(guard, 'method guard');
  const ok = new RegExp(guard[1]);
  for (const y of ['GET:/assist/v1/me/wake-word', 'DELETE:/assist/v1/me/voice-profile']) assert.ok(ok.test(y), y);
  for (const n of ['GET:/assist/v1/me/voice-profile', 'PUT:/assist/v1/me/voice-profile', 'DELETE:/assist/v1/me/wake-word', 'PUT:/assist/v1/me/wake-word', 'POST:/assist/v1/me/wake-word']) assert.ok(!ok.test(n), n);
  const used = new Set([...read('../js/settings/voice-profile.js').matchAll(/tab\.sistema\.voiceprof\.[a-z_]+(?![\w.])/g)].map(x => x[0]));
  for (const k of ['enrolled', 'custom', 'default']) used.add(`tab.sistema.voiceprof.state_${k}`);
  used.delete('tab.sistema.voiceprof.state_');
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(read(`../../i18n/src/${lang}/web.json`));
    for (const k of used) assert.ok(k in web, `${lang}: ${k}`);
  }
});
