// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/settings/instance-fields-model.js';
import { collectChanges } from '../js/tabs/istanza-model.js';
import { installDomStub } from './_instance-dom.mjs';

const F = {
  assistant_name: { kind: 'str', value: 'ERI', stored: null, source: 'default' },
  stt_hints: { value: true, stored: null, source: 'default' },
  news_keep_days: { kind: 'int', value: 14, stored: null, source: 'default', lo: 1, hi: 3650, page: 'retention', group: 'windows' },
  trash_retention_days: { kind: 'int', value: 30, stored: 7, source: 'stored', lo: 1, hi: 3650, page: 'retention', group: 'windows', guard: 'shorten' },
  mail_autoreply_mode: { kind: 'choice', choices: ['off', 'dry_run', 'live'], value: 'dry_run', stored: null, source: 'default',
    page: 'automations', group: 'modes', guard: 'up', pinned_by: {}, locked: false },
  memory_end_mode: { kind: 'choice', choices: ['dry_run', 'live'], value: 'live', stored: null, source: 'default',
    page: 'automations', group: 'modes', guard: 'up', pinned_by: { 'brain-assist': { env_var: 'MEMORY_END_SESSION_MODE', value: 'live' } }, locked: true },
  mail_assistant_accounts: { kind: 'names', value: '', stored: null, source: 'default', page: 'mail', group: 'assistant', guard: 'any' },
  default_language: { kind: 'choice', choices: ['it', 'en', 'fr'], value: 'en', stored: null, source: 'default', page: 'istanza', group: 'language', apply: 'restart' },
  modules: { kind: 'toggles', value: { news: false }, stored: { news: false }, source: 'stored', page: 'modules', group: 'modules' },
};

test('placement: legacy fields stay on the Instance card in their old order, new ones follow by group', () => {
  const g = M.groupsFor(F, { page: 'istanza' });
  assert.deepEqual(g.map(x => x.id), ['identity', 'language', 'voice']);
  assert.deepEqual(g[0].keys, ['assistant_name']);
  assert.deepEqual(M.groupsFor(F, { page: 'automations' })[0].keys, ['mail_autoreply_mode', 'memory_end_mode']);
  assert.deepEqual(M.groupsFor(F, { page: 'retention', group: 'windows' })[0].keys, ['news_keep_days', 'trash_retention_days']);
  assert.deepEqual(M.groupsFor(F, { page: 'modules' }), []);          // the toggles map has its own card
});

test('locks: environment of this service, or a pin reported by another one', () => {
  assert.equal(M.isLocked(F.assistant_name), false);
  assert.deepEqual(M.lockInfo({ source: 'env', env_var: 'TTS_VOICE' }), { var: 'TTS_VOICE', service: '' });
  assert.deepEqual(M.lockInfo(F.memory_end_mode), { var: 'MEMORY_END_SESSION_MODE', service: 'brain-assist' });
});

test('a locked field is never collected, a choice compares with the effective value', () => {
  const out = collectChanges(F, [
    { key: 'memory_end_mode', value: 'dry_run' },
    { key: 'mail_autoreply_mode', value: 'dry_run' },
    { key: 'default_language', value: 'fr' },
  ]);
  assert.deepEqual(out, { default_language: 'fr' });
  assert.deepEqual(collectChanges(F, [{ key: 'mail_autoreply_mode', value: 'live' }]), { mail_autoreply_mode: 'live' });
});

test('validation mirrors the server metadata', () => {
  assert.equal(M.validate(F.news_keep_days, '20'), null);
  assert.equal(M.validate(F.news_keep_days, '0').key, 'range');
  assert.equal(M.validate(F.news_keep_days, 'x').key, 'int');
  assert.equal(M.validate(F.mail_autoreply_mode, 'maybe').key, 'choice');
  assert.equal(M.validate(F.mail_assistant_accounts, 'Box One').key, 'names');
  assert.equal(M.validate(F.mail_assistant_accounts, 'box-one, other-box'), null);
  assert.equal(M.validate(F.news_keep_days, ''), null);
});

test('names CSV helpers', () => {
  assert.equal(M.csvOf(['Other-Box', 'assistant-box', 'assistant-box']), 'assistant-box,other-box');
  assert.deepEqual(M.splitCsv(' A, b ,'), ['a', 'b']);
});

const guarded = (token, word = 'live', error = 'instance.confirm_required') => Object.assign(new Error('x'), {
  status: 409, body: { error, token, word, expires_in: 120, changes: [{ key: 'mail_autoreply_mode', from: 'dry_run', to: 'live', impact: 'tab.sistema.instance.guard.mail_autoreply_mode' }] },
});

test('guarded flow: 409 -> typed word -> same PATCH with token and text', async () => {
  const sent = [];
  const send = async body => { sent.push(body); if (!body.confirm_token) throw guarded('t1'); return { status: 'saved' }; };
  const r = await M.guardedPatch({ mail_autoreply_mode: 'live' }, { send, ask: async info => { assert.equal(info.word, 'live'); return 'live'; } });
  assert.equal(r.status, 'saved');
  assert.deepEqual(sent[1], { values: { mail_autoreply_mode: 'live' }, confirm_token: 't1', confirm_text: 'live' });
});

test('guarded flow: cancelling sends nothing more; an expired token restarts once with the new one', async () => {
  let n = 0;
  const cancelled = await M.guardedPatch({ a: 1 }, { send: async () => { n++; throw guarded('t1'); }, ask: async () => null });
  assert.equal(cancelled.status, 'cancelled'); assert.equal(n, 1);
  const bodies = [];
  const send = async b => {
    bodies.push(b);
    if (!b.confirm_token) throw guarded('t1');
    if (b.confirm_token === 't1') throw guarded('t2', 'live', 'instance.confirm_expired');
    return {};
  };
  const r = await M.guardedPatch({ a: 1 }, { send, ask: async () => 'live' });
  assert.equal(r.status, 'saved'); assert.equal(bodies.at(-1).confirm_token, 't2');
});

test('other errors propagate untouched; wordMatches is case-insensitive and never empty', async () => {
  const boom = Object.assign(new Error('nope'), { status: 422, body: { detail: 'x' } });
  await assert.rejects(M.guardedPatch({}, { send: async () => { throw boom; }, ask: async () => 'x' }), boom);
  assert.ok(M.wordMatches(' LIVE ', 'live')); assert.ok(!M.wordMatches('', '')); assert.ok(!M.wordMatches('lve', 'live'));
});

test('rendering: locked and pinned rows, restart badge, guard note, host mailboxes only', async () => {
  installDomStub();
  const { fieldsHtml } = await import('../js/settings/instance-fields.js');
  const data = { fields: F };
  const auto = fieldsHtml(data, { page: 'automations' });
  assert.match(auto, /data-locked/);
  assert.match(auto, /memory_end_mode[^>]*disabled|disabled[^>]*memory_end_mode|id="inst-memory_end_mode"[^>]*disabled/);
  assert.match(auto, /data-guarded/);
  assert.ok(!/id="inst-mail_autoreply_mode"[^>]*disabled/.test(auto));
  assert.match(fieldsHtml(data, { page: 'istanza' }), /data-restart/);
  const mail = fieldsHtml(data, { page: 'mail', hostAccounts: ['assistant-box', 'other-box'] });
  assert.match(mail, /data-inst-pick="mail_assistant_accounts" value="assistant-box"/);
  assert.ok(!/type="text"[^>]*mail_assistant_accounts/.test(mail));
  assert.match(fieldsHtml(data, { page: 'mail', hostAccounts: null }), /data-host-unavailable/);
});

test('mail read page size: shown on the Mail page, locked when an environment pins it', async () => {
  installDomStub();
  const { fieldsHtml } = await import('../js/settings/instance-fields.js');
  const f = { kind: 'int', value: 8000, stored: null, source: 'default', lo: 1000, hi: 30000, page: 'mail', group: 'reading', pinned_by: {}, locked: false };
  const free = fieldsHtml({ fields: { mail_read_page_chars: f } }, { page: 'mail' });
  assert.match(free, /id="inst-mail_read_page_chars"/);
  assert.ok(!/id="inst-mail_read_page_chars"[^>]*disabled/.test(free));
  const pinned = { ...f, value: 6000, source: 'env', env_var: 'MAIL_READ_PAGE_CHARS', locked: true };
  assert.deepEqual(M.lockInfo(pinned), { var: 'MAIL_READ_PAGE_CHARS', service: '' });
  const html = fieldsHtml({ fields: { mail_read_page_chars: pinned } }, { page: 'mail' });
  assert.match(html, /data-locked/);
  assert.match(html, /id="inst-mail_read_page_chars"[^>]*disabled/);
});
