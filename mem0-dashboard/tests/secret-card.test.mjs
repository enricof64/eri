// SPDX-License-Identifier: AGPL-3.0-only
// The secure setup card of the web chat (SPEC §838): the pure model, the nonce rules and what it may never do.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { cleanSecretCard, formState, missingField, outcomeKey, safeDocs, saveBody } from '../js/chat/secret-card.js';

const id = 'sc_' + '0123456789abcdef'.repeat(2);

test('only a well-formed id and nonce make a card', () => {
  assert.deepEqual(cleanSecretCard({ id, nonce: 'ab12cd34ab12cd34' }), { id, nonce: 'ab12cd34ab12cd34' });
  for (const bad of [null, {}, { id, nonce: '' }, { id: 'mc_' + '0'.repeat(32), nonce: 'ab12cd34' }, { id, nonce: 'ZZZZZZZZ' }, { id: id + 'x', nonce: 'ab12cd34' }]) {
    assert.equal(cleanSecretCard(bad), null);
  }
});

test('Save sends only filled fields, trimmed; blank means keep', () => {
  assert.deepEqual(saveBody('n1', { url: ' https://x.example ', token: '', other: '   ' }), { nonce: 'n1', values: { url: 'https://x.example' } });
});

test('a required secret already stored does not block Save, a missing one does', () => {
  const view = { fields: [{ key: 'url', required: true }, { key: 'token', required: true, secret: true, is_set: true }] };
  assert.equal(missingField(view, { url: 'https://x' }), '');
  assert.equal(missingField(view, {}), 'url');
  assert.equal(missingField({ fields: [{ key: 'token', required: true, secret: true }] }, { token: ' ' }), 'token');
});

test('states and outcomes', () => {
  assert.equal(formState({ state: 'open', tries: 1, max_tries: 3 }).triesLeft, 2);
  assert.equal(formState({ state: 'done' }).final, true);
  assert.equal(formState({ state: 'readonly' }).readonly, true);
  assert.equal(outcomeKey({ outcome: { status: 'connected' } }), 'connected');
  assert.equal(outcomeKey({ outcome: { status: '<script>' }, state: 'open' }), '');
  assert.equal(outcomeKey({ state: 'expired' }), 'expired');
});

test('the docs link is http(s) only', () => {
  assert.equal(safeDocs('https://docs.paperless-ngx.com/'), 'https://docs.paperless-ngx.com/');
  assert.equal(safeDocs('javascript:alert(1)'), '');
  assert.equal(safeDocs('data:text/html,x'), '');
  assert.equal(safeDocs(''), '');
});

test('static guard: the card code never stores, logs or sends a value anywhere but the save request', () => {
  const src = ['../js/chat/secret-card.js', '../js/chat/secret-card-ui.js']
    .map(f => readFileSync(new URL(f, import.meta.url), 'utf8')).join('\n');
  const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  for (const banned of [/localStorage/, /sessionStorage/, /indexedDB/, /console\./, /innerHTML/, /document\.cookie/, /navigator\.sendBeacon/, /BroadcastChannel/]) {
    assert.doesNotMatch(code, banned, String(banned));
  }
  assert.match(code, /autocomplete: secret \? 'new-password'/);
  assert.match(code, /type: secret \? 'password'/);
  assert.match(code, /this\.clearSecrets\(\);/);
});

test('both locales carry every key the card uses', () => {
  const used = ['title', 'private', 'where', 'save', 'cancel', 'keep', 'missing', 'error', 'unavailable', 'sent'];
  const outs = ['connected', 'auth_failed', 'unreachable', 'wrong_url', 'blocked', 'timeout', 'failed', 'saved_unverified', 'cancelled', 'expired', 'readonly'];
  for (const lang of ['en', 'it']) {
    const s = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')).tab.chat.secret;
    for (const k of used) assert.ok(s[k], `${lang}.${k}`);
    for (const k of outs) assert.ok(s.outcome[k], `${lang}.outcome.${k}`);
  }
});

// ── ERI Code: the project-secret card (design 2026-11-17 §13.2) ──────────────────────────────────────────────
import { reduce, newLive } from '../js/chat/code.js';

test('the Code reducer keeps a secret request as a name and a purpose, and drops it when resolved', () => {
  const rid = 'ab'.repeat(16);
  const s0 = newLive();
  const s1 = reduce(s0, { type: 'secret_pending', request_id: rid, name: 'STRIPE_API_KEY', purpose: 'charge test cards', project: 'shop' });
  assert.equal(s1.secrets.length, 1);
  assert.deepEqual(Object.keys(s1.secrets[0]).sort(), ['name', 'project', 'purpose', 'request_id']);
  assert.equal(reduce(s1, { type: 'secret_pending', request_id: 'zz', name: 'STRIPE_API_KEY' }).secrets.length, 1, 'a bad request id is ignored');
  assert.equal(reduce(s1, { type: 'secret_pending', request_id: rid, name: 'lower' }).secrets.length, 1, 'a bad name is ignored');
  assert.equal(reduce(s1, { type: 'secret_resolved', request_id: rid, saved: true }).secrets.length, 0);
});

test('static guard: the Code card never stores, logs or renders model text as markup', () => {
  const src = readFileSync(new URL('../js/chat/code-secret-ui.js', import.meta.url), 'utf8');
  const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  for (const banned of [/localStorage/, /sessionStorage/, /indexedDB/, /console\./, /innerHTML/, /sendBeacon/]) assert.doesNotMatch(code, banned, String(banned));
  assert.match(code, /type: 'password', autocomplete: 'new-password'/);
  assert.match(code, /this\.input\.value = '';/);
  assert.match(code, /\/secrets\//);
});
