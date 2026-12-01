// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  STATE_PREFIX, returnFrom, cleanReturn, callbackBody, authState, oauthActions, expiresAt, errorKey, oauthBody, oauthPatch,
} from '../js/chat/mcp-oauth-model.js';
import { serverBody } from '../js/chat/automation.js';
import { sourceState } from '../js/chat/studio.js';

test('returnFrom takes only our own state, with a code or an error', () => {
  assert.deepEqual(returnFrom('?code=abc&state=mo1.xyz&iss=https%3A%2F%2Fauth.example.test'),
    { state: 'mo1.xyz', code: 'abc', iss: 'https://auth.example.test' });
  assert.deepEqual(returnFrom('?error=access_denied&state=mo1.xyz&error_description=%3Cb%3Ehi'),
    { state: 'mo1.xyz', error: 'access_denied' });          // the provider's text is dropped
  assert.equal(returnFrom('?code=abc&state=gh1.xyz'), null); // GitHub's flow is not ours
  assert.equal(returnFrom('?code=abc'), null);
  assert.equal(returnFrom('?state=mo1.xyz'), null);
  assert.equal(returnFrom('?code=abc&state=' + STATE_PREFIX + 'x'.repeat(300)), null);
  assert.equal(returnFrom(''), null);
});

test('cleanReturn removes the one-time parameters and keeps the rest', () => {
  assert.equal(cleanReturn('https://brain.example.org/?code=a&state=mo1.b&iss=c&error=d&x=1#h'),
    'https://brain.example.org/?x=1#h');
});

test('callbackBody sends only what the server reads', () => {
  assert.deepEqual(callbackBody({ state: 's', code: 'c', iss: 'i', extra: 'x', error_description: 'y' }),
    { state: 's', code: 'c', iss: 'i' });
  assert.deepEqual(callbackBody({ state: 's', error: 'access_denied' }), { state: 's', error: 'access_denied' });
});

test('authState: open, token, connected, pending, needs re-authorization', () => {
  assert.deepEqual(authState({ auth_type: 'none' }), { type: 'none', key: 'open', tone: 'idle' });
  assert.equal(authState({ auth: { configured: true } }).type, 'header');
  assert.equal(authState({ auth_type: 'oauth', oauth: { status: 'connected' } }).key, 'connected');
  assert.equal(authState({ auth_type: 'oauth', oauth: { status: 'needs_reauth' } }).tone, 'err');
  assert.equal(authState({ auth_type: 'oauth', oauth: { status: 'pending' } }).key, 'pending');
  assert.equal(authState({ auth_type: 'oauth' }).key, 'pending');
  assert.equal(authState(null).type, 'none');
});

test('oauthActions: buttons only for OAuth sources and managers', () => {
  const conn = { auth_type: 'oauth', oauth: { status: 'connected', connected: true, client_configured: true } };
  assert.deepEqual(oauthActions(conn, true), { connect: true, disconnect: true, connectKey: 'reconnect' });
  assert.equal(oauthActions(conn, false).connect, false);
  assert.equal(oauthActions({ auth_type: 'header' }, true).connect, false);
  const pend = { auth_type: 'oauth', oauth: { status: 'pending' } };
  assert.deepEqual(oauthActions(pend, true), { connect: true, disconnect: false, connectKey: 'connect' });
  assert.equal(oauthActions({ auth_type: 'oauth', oauth: { status: 'needs_reauth' } }, true).connectKey, 'reconnect');
});

test('expiresAt and errorKey', () => {
  assert.equal(expiresAt({ oauth: { expires_at: 1700000000 } }), 1700000000);
  assert.equal(expiresAt({ oauth: { expires_at: null } }), null);
  assert.equal(errorKey('mcp_oauth.client_required'), 'tab.chat.mcp.oauth.err.client_required');
  assert.equal(errorKey('mcp_oauth.something_new'), null);
  assert.equal(errorKey('mcp.forbidden'), null);
});

test('oauthBody and serverBody: OAuth sends no static header', () => {
  assert.deepEqual(oauthBody({ scopes: ' read, write  read ', client_id: ' id ', client_secret: 'sec' }),
    { scopes: ['read', 'write', 'read'], client_id: 'id', client_secret: 'sec' });
  assert.deepEqual(oauthBody({ scopes: '', client_id: '', client_secret: 'orphan' }), {});
  const b = serverBody({ type: 'mcp', name: 'V', url: 'https://mcp.example.test/mcp', auth_type: 'oauth',
    secret: 'leftover', header: 'X', scopes: 'read', client_id: '', offer_to_eri: false });
  assert.equal(b.auth_type, 'oauth');
  assert.equal(b.auth, undefined);
  assert.deepEqual(b.oauth, { scopes: ['read'] });
  // a static server is exactly what it was
  const h = serverBody({ type: 'mcp', name: 'S', url: 'https://mcp.example.test/mcp', secret: 'Bearer x', header: '' });
  assert.deepEqual(h.auth, { header: 'Authorization', value: 'Bearer x' });
  assert.equal(h.auth_type, undefined);
  assert.equal(serverBody({ type: 'mcp', url: 'https://x.example.test/mcp', auth_type: 'none', secret: 'x' }).auth, undefined);
  assert.equal(serverBody({ type: 'openapi', url: 'https://x.example.test', auth_type: 'oauth' }).auth_type, undefined);
});

test('sourceState: an OAuth source waits for the person, it is not a server error', () => {
  const base = { enabled: true, auth_type: 'oauth', last_error: 'mcp_oauth.not_connected' };
  assert.equal(sourceState({ ...base, oauth: { status: 'pending' } }).key, 'connect');
  assert.equal(sourceState({ ...base, oauth: { status: 'needs_reauth' } }).key, 'needs_reauth');
  assert.equal(sourceState({ ...base, oauth: { status: 'connected' }, tools_fetched_at: 1, tools_available: 2 }).key, 'error');
});

test('oauthPatch: scopes always, the client only when it changes, an emptied ID removes a manual one', () => {
  const manual = { oauth: { client_source: 'manual' } };
  assert.deepEqual(oauthPatch({ scopes: 'a b', client_id: '', client_secret: '' }, manual), { scopes: ['a', 'b'], client_id: '' });
  assert.deepEqual(oauthPatch({ scopes: '', client_id: '', client_secret: '' }, { oauth: { client_source: 'dcr' } }), { scopes: [] });
  assert.deepEqual(oauthPatch({ scopes: '', client_id: 'x', client_secret: 's' }, manual), { scopes: [], client_id: 'x', client_secret: 's' });
  assert.equal(errorKey('mcp_oauth.personal_only'), 'tab.chat.mcp.oauth.err.personal_only');
});
