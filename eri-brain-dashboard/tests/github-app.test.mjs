// SPDX-License-Identifier: MPL-2.0
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { appState, pendingPermissions, returnParams, cleanUrl, redirectUrl }
  from '../js/tabs/github-app-model.js';
import { forgeTargets } from '../js/chat/code.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('appState: not created, created, installed on N or on all', () => {
  assert.equal(appState(null).step, 'none');
  assert.equal(appState({ configured: false }).key, 'tab.sistema.ghapp.state_none');
  assert.equal(appState({ configured: true, installations: [] }).key, 'tab.sistema.ghapp.state_created');
  assert.equal(appState({ configured: true, installations: [], error: 'github_app.upstream' }).key,
    'tab.sistema.ghapp.state_unknown');
  assert.deepEqual(appState({ configured: true, installations: [
    { repository_selection: 'selected', repos: 2 }, { repository_selection: 'selected', repos: 3 },
    { repository_selection: 'selected', repos: null }] }),
  { step: 'installed', key: 'tab.sistema.ghapp.state_installed', params: { n: 5 } });
  assert.equal(appState({ configured: true, installations: [{ repository_selection: 'all' }] }).key,
    'tab.sistema.ghapp.state_all');
});

test('pendingPermissions: the App and each installation', () => {
  assert.deepEqual(pendingPermissions({ configured: false }), { app: false, installs: [] });
  const p = pendingPermissions({ configured: true, permissions_ok: false,
    installations: [{ id: 1, permissions_ok: true }, { id: 2, permissions_ok: false }] });
  assert.equal(p.app, true);
  assert.deepEqual(p.installs.map(i => i.id), [2]);
  assert.equal(pendingPermissions({ configured: true, permissions_ok: null, installations: [] }).app, false);
});

test('returnParams only for the setup this browser started; cleanUrl drops the code', () => {
  assert.deepEqual(returnParams('?code=abc&state=s1', 's1'), { code: 'abc', state: 's1' });
  assert.equal(returnParams('?code=abc&state=s1', 's2'), null);
  assert.equal(returnParams('?code=abc&state=s1', ''), null);
  assert.equal(returnParams('?state=s1', 's1'), null);
  assert.equal(cleanUrl('https://brain.example.org/?code=abc&state=s1&x=1#t'), 'https://brain.example.org/?x=1#t');
  assert.equal(redirectUrl({ origin: 'https://brain.example.org', pathname: '/' }), 'https://brain.example.org/');
});

test('the App is a PR target, never a new-repository one', () => {
  const caps = { providers: { github: { usable: true, push: true, pr: true, create_repo: true,
    connections: [{ id: 'c1' }, { id: 'app' }] } } };
  assert.deepEqual(forgeTargets(caps, 'pr').map(x => x.id), ['c1', 'app']);
  assert.deepEqual(forgeTargets(caps, 'publish').map(x => x.id), ['c1']);
});

test('nginx: the card routes are proxied, the runner-only token route is not; forms go to GitHub and the optional editor origin only', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of ['/assist/v1/code/github-app', '/assist/v1/code/github-app/manifest',
    '/assist/v1/code/github-app/convert']) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/code/github-app/token', '/assist/v1/code/github-app/installations',
    '/assist/v1/code/github-app/x']) assert.ok(!re.test(no), no);
  assert.ok(conf.includes("form-action https://github.com ${OFFICE_EDITOR_ORIGIN};"), "GitHub plus the (empty by default) office editor origin");
  assert.ok(!conf.includes("form-action 'none'"));
});
