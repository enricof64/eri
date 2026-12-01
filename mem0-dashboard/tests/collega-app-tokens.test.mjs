// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { appTokens, withRoles, defaultApprove, copyText } from '../js/tabs/collega-app-tokens.js';

test("appTokens keeps only this user's phone tokens", () => {
  const rows = [
    { id: 1, name: 'app-alice-pixel' }, { id: 2, name: 'app-bob-phone' },
    { id: 3, name: 'claude-test' }, { id: 4, name: 'app-alice-tablet' }, null, { id: 5 },
  ];
  assert.deepEqual(appTokens(rows, 'alice').map(x => x.id), [1, 4]);
  assert.deepEqual(appTokens(undefined, 'alice'), []);
});

test('withRoles merges the server roles and locks the configured ones', () => {
  const rows = [{ id: 1, name: 'app-alice-pixel' }, { id: 2, name: 'app-alice-tablet' }];
  const roles = { devices: [
    { name: 'app-alice-pixel', request: true, request_source: 'ui', approve: true, approve_source: 'env' },
  ] };
  const [a, b] = withRoles(rows, roles);
  assert.deepEqual(a.roles, { request: true, approve: true, requestLocked: false, approveLocked: true });
  assert.deepEqual(b.roles, { request: false, approve: false, requestLocked: false, approveLocked: false });
  // roles unavailable (no identity on this port): no toggles at all
  assert.equal(withRoles(rows, null)[0].roles, null);
});

test('defaultApprove: on only for the first phone', () => {
  assert.equal(defaultApprove([]), true);
  assert.equal(defaultApprove(undefined), true);
  assert.equal(defaultApprove([{ name: 'app-alice-pixel' }]), false);
});

test('copyText: clipboard on HTTPS, legacy copy on HTTP, honest failure', async () => {
  const got = [];
  const clipboard = { writeText: async s => { got.push(s); } };
  assert.equal(await copyText('sbmcp_x', { clipboard, isSecureContext: true }), 'ok');
  assert.deepEqual(got, ['sbmcp_x']);
  // plain HTTP: navigator.clipboard is not usable, the fallback is
  assert.equal(await copyText('sbmcp_y', { clipboard, isSecureContext: false, fallback: () => true }), 'ok');
  assert.deepEqual(got, ['sbmcp_x']);
  const denied = { writeText: async () => { throw new Error('denied'); } };
  assert.equal(await copyText('sbmcp_z', { clipboard: denied, isSecureContext: true, fallback: () => false }),
    'unavailable');
  assert.equal(await copyText('sbmcp_z', {}), 'unavailable');
});

test('pairingPayload: one-time code, never a token, ASCII only', async () => {
  const { pairingPayload } = await import('../js/tabs/collega-app-tokens.js');
  const p = pairingPayload('https://assist.example', 'sbpair_abc', 'Bob · Pixel');
  assert.ok(/^[\x00-\x7e]*$/.test(p));
  assert.deepEqual(JSON.parse(p), { v: 2, server: 'https://assist.example', pair: 'sbpair_abc', name: 'Bob · Pixel' });
  assert.ok(!p.includes('token'));
});

test('serverProblem: http:// only on LAN / Tailscale', async () => {
  const { serverProblem } = await import('../js/tabs/collega-app-tokens.js');
  for (const ok of ['https://assist.example', 'http://192.168.0.10:8790', 'http://10.0.0.2', 'http://100.64.1.2',
    'http://eri:8790', 'http://nas.local', 'http://[fd7a::1]:8790', 'http://localhost:8000']) {
    assert.equal(serverProblem(ok), '', ok);
  }
  for (const bad of ['http://assist.example', 'http://8.8.8.8', 'http://172.32.0.1', 'http://user@evil.example', 'ftp://x', '']) {
    assert.notEqual(serverProblem(bad), '', bad);
  }
});

test('tokenKind + deviceLabel: App vs ERI CLI rows are told apart', async () => {
  const { tokenKind, deviceLabel } = await import('../js/tabs/collega-app-tokens.js');
  assert.equal(tokenKind('app-alice-pixel9'), 'app');
  assert.equal(tokenKind('app-alice-eri-cli-alice-pixel9'), 'cli');
  assert.equal(tokenKind('app-alice-eri-clinic'), 'app');
  assert.equal(deviceLabel('app-alice-pixel9', 'alice'), 'pixel9');
  assert.equal(deviceLabel('app-alice-eri-cli-alice-pixel9', 'alice'), 'alice-pixel9');
  assert.equal(deviceLabel('app-alice-eri-cli', 'alice'), 'app-alice-eri-cli');
  assert.equal(deviceLabel('app-bob-pixel', 'alice'), 'app-bob-pixel');
});

test('lastUse: today, yesterday, days, months, never (calendar days)', async () => {
  const { lastUse } = await import('../js/tabs/collega-app-tokens.js');
  const now = new Date(2026, 9, 20, 9, 0);
  assert.deepEqual(lastUse(null, now), { key: 'never' });
  assert.deepEqual(lastUse('garbage', now), { key: 'never' });
  assert.deepEqual(lastUse(new Date(2026, 9, 20, 0, 5).toISOString(), now), { key: 'today' });
  assert.deepEqual(lastUse(new Date(2026, 9, 19, 23, 50).toISOString(), now), { key: 'yesterday' });
  assert.deepEqual(lastUse(new Date(2026, 9, 17, 12).toISOString(), now), { key: 'days', vars: { count: 3 } });
  assert.deepEqual(lastUse(new Date(2026, 4, 1).toISOString(), now), { key: 'months', vars: { count: 5 } });
});

test('sortByLastUse: most recent first, never used last (newest created first)', async () => {
  const { sortByLastUse } = await import('../js/tabs/collega-app-tokens.js');
  const rows = [
    { id: 1, last_used_at: null, created_at: '2026-01-01T00:00:00Z' },
    { id: 2, last_used_at: '2026-10-01T00:00:00Z', created_at: '2026-01-01T00:00:00Z' },
    { id: 3, last_used_at: '2026-10-19T00:00:00Z', created_at: '2026-01-01T00:00:00Z' },
    { id: 4, last_used_at: null, created_at: '2026-09-01T00:00:00Z' },
  ];
  assert.deepEqual(sortByLastUse(rows).map(x => x.id), [3, 2, 4, 1]);
  assert.deepEqual(rows.map(x => x.id), [1, 2, 3, 4]);   // not in place
  assert.deepEqual(sortByLastUse(undefined), []);
});

test('redeemPairing: the app\'s own call, same origin, token only', async () => {
  const { redeemPairing } = await import('../js/tabs/collega-app-tokens.js');
  const calls = [];
  const post = async (path, opts) => { calls.push([path, opts]); return { token: 'sbmcp_fake', name: 'app-a-x' }; };
  assert.equal(await redeemPairing('sbpair_abc', post), 'sbmcp_fake');
  assert.deepEqual(calls, [['/v1/app/pair', { method: 'POST', body: { code: 'sbpair_abc' }, space: false }]]);
  await assert.rejects(redeemPairing('sbpair_abc', async () => ({})));
  await assert.rejects(redeemPairing('sbpair_abc', async () => { throw new Error('pairing.invalid'); }), /pairing\.invalid/);
});

test('nginx lets only /v1/app/pair of brain-assist /v1/app/* through /assist/', async () => {
  const { readFileSync } = await import('node:fs');
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  assert.ok(re.test('/assist/v1/app/pair'));
  for (const no of ['/assist/v1/app/pair/x', '/assist/v1/app/token', '/assist/v1/app/me']) assert.ok(!re.test(no), no);
});
