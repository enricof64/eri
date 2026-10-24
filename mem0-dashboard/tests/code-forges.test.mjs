import { test } from 'node:test';
import assert from 'node:assert/strict';
import { byProvider, checkStatus, looksLikeUrl, forgejoTokenPage, connectionBody }
  from '../js/tabs/code-forges-model.js';

test('byProvider groups and ignores unknown providers', () => {
  const g = byProvider([{ provider: 'github', id: 'a' }, { provider: 'forgejo', id: 'b' },
    { provider: 'gitlab', id: 'c' }, null]);
  assert.deepEqual(g.github.map(x => x.id), ['a']);
  assert.deepEqual(g.forgejo.map(x => x.id), ['b']);
  assert.deepEqual(byProvider(undefined), { github: [], forgejo: [] });
});

test('checkStatus: ok, ok with expiry, failed', () => {
  assert.deepEqual(checkStatus({ login: 'alice', check: { ok: true, login: 'alice' } }),
    { key: 'tab.sistema.code.status_ok', params: { login: 'alice' }, ok: true });
  assert.equal(checkStatus({ check: { ok: true, login: 'a', expires: '2027-01-01 00:00:00 UTC' } }).params.date,
    '2027-01-01');
  const bad = checkStatus({ check: { ok: false, error: 'token rejected' } });
  assert.equal(bad.ok, false);
  assert.equal(bad.params.error, 'token rejected');
  assert.equal(checkStatus({}).ok, false);
});

test('looksLikeUrl and the Forgejo token page', () => {
  assert.ok(looksLikeUrl('http://forgejo:3000'));
  assert.ok(looksLikeUrl('https://git.example.org/sub'));
  assert.ok(!looksLikeUrl('https://user:pw@git.example.org'));
  assert.ok(!looksLikeUrl('ftp://x'));
  assert.ok(!looksLikeUrl(''));
  assert.ok(looksLikeUrl('', { optional: true }));
  assert.equal(forgejoTokenPage('https://git.example.org/', ''), 'https://git.example.org/user/settings/applications');
  assert.equal(forgejoTokenPage('', 'http://forgejo:3000'), 'http://forgejo:3000/user/settings/applications');
  assert.equal(forgejoTokenPage('', ''), '');
});

test('connectionBody trims and keeps URLs only for Forgejo', () => {
  assert.deepEqual(connectionBody('github', { token: ' tok ', label: '', base_url: 'http://x' }),
    { provider: 'github', token: 'tok', label: '' });
  assert.deepEqual(connectionBody('forgejo', { token: 'tok', label: 'home', base_url: 'http://forgejo:3000/',
    public_url: 'https://git.example.org' }),
  { provider: 'forgejo', token: 'tok', label: 'home', base_url: 'http://forgejo:3000',
    public_url: 'https://git.example.org' });
});
