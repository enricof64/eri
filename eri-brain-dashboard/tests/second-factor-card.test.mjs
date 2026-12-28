// SPDX-License-Identifier: MPL-2.0
// Settings: the second-factor status line and the administrator's policy form (pure rules, server parity, keys).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { actionKey, describeStatus, needsVerify, normalizePolicy, policyBody, policyErrorKey, POLICY_ERRORS, MODES } from '../js/settings/second-factor-model.js';

test('describeStatus: enrolled, pending, provider strong, required (grace or not), off', () => {
  assert.deepEqual(describeStatus({ enrolled: true, recovery_left: 7 }), { key: 'tab.sistema.twofa.on', params: { left: 7 }, tone: 'ok' });
  assert.equal(describeStatus({ pending: true }).key, 'tab.sistema.twofa.pending');
  assert.equal(describeStatus({ idp_strong: true, required: true }).key, 'tab.sistema.twofa.idp');
  assert.equal(describeStatus({ required: true, in_grace: true }).key, 'tab.sistema.twofa.required_grace');
  assert.equal(describeStatus({ required: true }).key, 'tab.sistema.twofa.required');
  assert.equal(describeStatus({}).key, 'tab.sistema.twofa.off');
  assert.equal(describeStatus(null).key, 'tab.sistema.twofa.off');
});

test('actionKey follows the state', () => {
  assert.equal(actionKey({ enrolled: true }), 'tab.sistema.twofa.manage');
  assert.equal(actionKey({ pending: true }), 'tab.sistema.twofa.finish');
  assert.equal(actionKey({}), 'tab.sistema.twofa.setup');
});

test('policy: normalize, body, errors', () => {
  assert.deepEqual(normalizePolicy({ mode: 'all', grace_days: 3, pinned_by_env: true }), { mode: 'all', grace: 3, pinned: true });
  assert.deepEqual(normalizePolicy({ mode: 'weird', grace_days: -1 }), { mode: 'off', grace: 7, pinned: false });
  assert.deepEqual(policyBody('admins', '14'), { mode: 'admins', grace_days: 14 });
  assert.deepEqual(policyBody('off', ' 0 '), { mode: 'off', grace_days: 0 });
  for (const [m, g] of [['nobody', '7'], ['all', ''], ['all', '91'], ['all', '-1'], ['all', '1.5'], ['all', 'x']]) assert.equal(policyBody(m, g), null, `${m}/${g}`);
  assert.ok(!('trusted_amr' in policyBody('all', '7')));      // the server keeps its own list
  assert.equal(policyErrorKey('2fa.admin_must_satisfy'), 'tab.sistema.twofa.err_must_satisfy');
  assert.equal(policyErrorKey('toString'), '');
  assert.ok(needsVerify('2fa.code_required') && needsVerify('2fa.admin_must_satisfy') && !needsVerify('2fa.no_key'));
});

test('parity with the server and every key exists in en and it', () => {
  const srv = readFileSync(new URL('../../eri-brain-api/brain_api/second_factor.py', import.meta.url), 'utf8');
  for (const c of Object.keys(POLICY_ERRORS)) assert.ok(srv.includes(`"${c}"`), c);
  assert.match(srv, /pattern="\^\(off\|admins\|all\)\$"/);
  assert.match(srv, /grace_days: int = Field\(default=7, ge=0, le=90\)/);
  assert.match(srv, /@router\.put\("\/v1\/admin\/auth\/2fa-policy"\)/);
  const keys = new Set();
  for (const f of ['second-factor-card.js', 'second-factor-model.js'])
    for (const m of readFileSync(new URL(`../js/settings/${f}`, import.meta.url), 'utf8').matchAll(/(?:tab\.sistema\.twofa|secondfactor)\.[a-z_]+/g)) keys.add(m[0]);
  for (const m of MODES) keys.add(`tab.sistema.twofa.mode_${m}`);
  keys.delete('tab.sistema.twofa.mode_');
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(readFileSync(new URL(`../../i18n/src/${lang}/web.json`, import.meta.url), 'utf8'));
    for (const k of keys) assert.ok(k in web, `${lang}: ${k}`);
  }
});
