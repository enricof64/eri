// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { returnFrom, cleanReturn, cardState, installLabel, spaceRows, isApp, STATE_PREFIX }
  from '../js/tabs/github-connect-model.js';
import { forgeTargets } from '../js/chat/code.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('returnFrom: the sign-in (our gh1. state) or the setup redirect; never the admin manifest return', () => {
  assert.equal(STATE_PREFIX, 'gh1.');
  assert.deepEqual(returnFrom('?code=abc&state=gh1.xyz'), { kind: 'callback', code: 'abc', state: 'gh1.xyz' });
  assert.deepEqual(returnFrom('?installation_id=77&setup_action=install'), { kind: 'sync' });
  assert.deepEqual(returnFrom('?installation_id=77&setup_action=update&state=gh1.x'), { kind: 'sync' });
  assert.equal(returnFrom('?code=abc&state=manifest-state'), null);       // the admin card's own
  assert.equal(returnFrom('?code=abc'), null);
  assert.equal(returnFrom('?installation_id=77'), null);
  assert.equal(returnFrom(''), null);
});

test('cleanReturn drops the one-time code and the ids, keeps the rest', () => {
  assert.equal(cleanReturn('https://brain.example.org/?code=abc&state=gh1.x&x=1#t'), 'https://brain.example.org/?x=1#t');
  assert.equal(cleanReturn('https://brain.example.org/?installation_id=7&setup_action=install'),
    'https://brain.example.org/');
});

test('cardState: off, not connected, broken, no repos, connected', () => {
  assert.equal(cardState(null).step, 'off');
  assert.equal(cardState({ available: false }).step, 'off');
  assert.equal(cardState({ available: true, connected: false }).key, 'tab.sistema.github.state_none');
  assert.deepEqual(cardState({ available: true, connected: false, broken: 'refresh_refused', login: 'alice-gh' }),
    { step: 'broken', key: 'tab.sistema.github.state_broken', params: { login: 'alice-gh' } });
  assert.equal(cardState({ available: true, connected: true, login: 'a', installations: [] }).step, 'no_repos');
  assert.deepEqual(cardState({ available: true, connected: true, login: 'a', installations: [{ id: 1 }] }),
    { step: 'connected', key: 'tab.sistema.github.state_connected', params: { login: 'a' } });
});

test('installLabel and spaceRows', () => {
  assert.deepEqual(installLabel({ account: 'acme-care', repository_selection: 'all' }),
    { account: 'acme-care', key: 'tab.sistema.github.repos_all' });
  assert.equal(installLabel({ account: 'acme-care', repository_selection: 'selected' }).key,
    'tab.sistema.github.repos_some');
  assert.deepEqual(spaceRows(null), { linked: [], available: [], manage: false });
  const r = spaceRows({ installations: [{ installation_id: 77 }, {}], available: [{ id: 78 }, {}], can_manage: true });
  assert.deepEqual(r, { linked: [{ installation_id: 77 }], available: [{ id: 78 }], manage: true });
});

test('«Connetti GitHub» pushes and opens PRs, never creates repositories', () => {
  assert.equal(isApp({ app: true }), true);
  assert.equal(isApp({ id: 'c1' }), false);
  const caps = { providers: { github: { usable: true, push: true, pr: true, create_repo: true,
    connections: [{ id: 'c1' }, { id: 'c2', app: true }] } } };
  assert.deepEqual(forgeTargets(caps, 'pr').map(x => x.id), ['c1', 'c2']);
  assert.deepEqual(forgeTargets(caps, 'publish').map(x => x.id), ['c1']);
});

test('nginx: the person and space GitHub routes are proxied, nothing else under /v1/github', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  const ws = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0';
  for (const ok of ['/assist/v1/github', '/assist/v1/github/connect', '/assist/v1/github/callback',
    '/assist/v1/github/sync', `/assist/v1/github/spaces/${ws}`, `/assist/v1/github/spaces/${ws}/installations`,
    `/assist/v1/github/spaces/${ws}/installations/77`]) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/github/x', '/assist/v1/github/spaces/personal:alice',
    `/assist/v1/github/spaces/${ws}/installations/x`]) assert.ok(!re.test(no), no);
});

test('the boot hands GitHub\'s return to the card before any section loads', () => {
  const app = read('../js/app.js');
  assert.ok(app.includes("import { takeGithubReturn } from './github-return.js';"));
  assert.ok(app.indexOf('takeGithubReturn()') < app.indexOf('loadUsers()\n'));
  const ret = read('../js/github-return.js');
  assert.ok(ret.includes('history.replaceState') && !ret.includes('fetch(') && !ret.includes('assist('));
});
