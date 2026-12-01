// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §428: the Studio «Triggers» panel model, the board entry flag, and the strings the panels use.
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/chat/studio-triggers-model.js';
import { boardOn, BOARD_TAB } from '../js/tabs/lavagna-agente-model.js';

const LIST = { mode: 'shadow', mail: true, counters: { bad_signature: 2, expired: 0, mail_loop: 1 },
  hooks: [
    { id: 'hk_1', agent_id: 'ag', kind: 'webhook', name: 'Deploys', enabled: false, rate_per_min: 6, allow: [], fields: ['title', 'url'],
      last_fired: 1763560000, created: 1, mode: 'shadow', url: '/v1/hooks/agent/hk_1', has_secret: true, rotating: true },
    { id: 'hk_2', kind: 'mail', enabled: true, rate_per_min: 3, allow: ['me'], fields: [], address: 'agent+weekly@example.org' },
    { id: '', kind: 'webhook' }, null] };

test('the flag is the catalogue: shadow and on show the panel, anything else hides it', () => {
  assert.equal(M.modeOf({ triggers: 'shadow' }), 'shadow');
  assert.equal(M.modeOf({ triggers: 'on' }), 'on');
  for (const c of [undefined, null, {}, { triggers: 'off' }, { triggers: true }, { triggers: 'ON' }]) assert.equal(M.modeOf(c), '');
  assert.equal(M.mailOf({ mail_trigger: true }), true);
  assert.equal(M.mailOf({}), false);
});

test('panel state: list, mode label, mail flag, counters without zeros, rows without an id dropped', () => {
  const s = M.panelState(LIST);
  assert.equal(s.available, true);
  assert.equal(s.mode, 'shadow');
  assert.equal(s.mail, true);
  assert.deepEqual(s.hooks.map(h => h.id), ['hk_1', 'hk_2']);
  assert.deepEqual(s.counters, [{ reason: 'bad_signature', n: 2 }, { reason: 'mail_loop', n: 1 }]);
  assert.equal(s.hooks[0].path, '/v1/hooks/agent/hk_1');
  assert.equal(s.hooks[0].rotating, true);
  assert.equal(s.hooks[0].lastFired, 1763560000);
  assert.equal(s.hooks[1].lastFired, 0);
  assert.equal(s.hooks[1].address, 'agent+weekly@example.org');
  assert.equal(M.panelState({ ...LIST, mode: 'weird' }).mode, 'shadow');     // an unknown mode is read as the safe one
  for (const bad of [null, undefined, 'x', {}, { hooks: 'no' }]) assert.equal(M.panelState(bad).available, false);
});

test('a hook never carries a secret into the model, and a foreign path is dropped', () => {
  const v = M.hookView({ id: 'hk_9', kind: 'webhook', secret: 'ahs_leak', secret_ref: 'x', url: 'https://evil.test/x' });
  assert.equal(JSON.stringify(v).includes('ahs_leak'), false);
  assert.equal(v.path, '');
  assert.equal(M.hookView({ id: 'a', kind: 'future' }).kind, 'webhook');
});

test('create body: kind, fields, allow, rate, with a precise field named on error', () => {
  assert.deepEqual(M.createBody({ kind: 'webhook', name: ' Deploys ', fields: 'title, url\ntitle', rate: '' }),
    { body: { kind: 'webhook', rate_per_min: 6, name: 'Deploys', fields: ['title', 'url'] } });
  assert.deepEqual(M.createBody({ kind: 'event', allow: 'infra,mail', rate: '10' }).body, { kind: 'event', rate_per_min: 10, allow: ['infra', 'mail'] });
  assert.deepEqual(M.createBody({ kind: 'mail', allow: 'me', rate: '2' }, { mail: true }).body, { kind: 'mail', rate_per_min: 2, allow: ['me'] });
  assert.equal(M.createBody({ kind: 'mail', allow: 'me' }, { mail: false }).error, 'kind');   // the server has the mail trigger off
  assert.equal(M.createBody({ kind: 'mail', allow: '' }, { mail: true }).error, 'allow');       // empty = accepts nobody
  assert.equal(M.createBody({ kind: 'carrier-pigeon' }).error, 'kind');
  for (const r of ['0', '61', '1.5', 'x', '-2']) assert.equal(M.createBody({ kind: 'webhook', rate: r }).error, 'rate', r);
  assert.equal(M.createBody(null).error, 'kind');
});

test('the secret is shown once: a notice only when the answer carries one, with the grace window on rotation', () => {
  assert.deepEqual(M.secretNotice({ id: 'hk_1', secret: 'ahs_x' }, false), { id: 'hk_1', secret: 'ahs_x', rotated: false, graceMinutes: 0 });
  assert.deepEqual(M.secretNotice({ id: 'hk_1', secret: 'ahs_y', previous_valid_for_s: 600 }, true), { id: 'hk_1', secret: 'ahs_y', rotated: true, graceMinutes: 10 });
  assert.equal(M.secretNotice({ id: 'hk_1', secret: 'ahs_y' }, true).graceMinutes, 10);           // server omitted it: the documented 10 minutes
  for (const none of [null, {}, { id: 'a' }, { secret: 5 }]) assert.equal(M.secretNotice(none, false), null);
  // a listing carries no secret, so re-reading never brings one back
  assert.equal(M.panelState(LIST).hooks.some(h => 'secret' in h), false);
});

test('server refusals map to a known text, anything else shows the server text', () => {
  assert.equal(M.errorKey({ code: 'triggers.no_key' }), 'no_key');
  assert.equal(M.errorKey({ code: 'triggers.too_many' }), 'limit');
  assert.equal(M.errorKey({ code: 'triggers.owner_only' }), 'owner_only');
  for (const c of ['triggers.unheard_of', 'auth.session', '', undefined]) assert.equal(M.errorKey({ code: c }), '');
  assert.equal(M.errorKey(null), '');
});

test('only your own, editable, non-archived, non-space agents are listed', () => {
  const rows = [{ id: 'a', name: 'A', editable: true }, { id: 'b', editable: false }, { id: 'c', editable: true, archived: true },
    { id: 'd', editable: true, space_id: 'sp1' }, null];
  assert.deepEqual(M.editableAgents(rows).map(a => a.id), ['a']);
  assert.deepEqual(M.editableAgents(undefined), []);
});

test('the board entry exists only when the catalogue says handoff_record', () => {
  assert.equal(boardOn({ handoff_record: true }), true);
  for (const c of [undefined, null, {}, { handoff_record: false }]) assert.equal(boardOn(c), false);
  assert.equal(BOARD_TAB, 'lavagna-agente');
});

// every string the new panels use exists in both languages with the same placeholders
const get = (o, k) => k.split('.').reduce((a, p) => (a == null ? a : a[p]), o);
const loc = l => JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
const ph = s => (String(s).match(/\{(\w+)\}/g) || []).sort().join();

test('strings: en and it, same placeholders, none empty', () => {
  const en = loc('en'), it = loc('it');
  const keys = [];
  const walk = (o, p) => { for (const [k, v] of Object.entries(o)) { const q = `${p}.${k}`; if (v && typeof v === 'object') walk(v, q); else keys.push(q); } };
  walk(get(en, 'tab.chat.triggers'), 'tab.chat.triggers');
  walk(get(en, 'tab.chat.board'), 'tab.chat.board');
  keys.push('tab.chat.roster.review_proposals', 'tab.chat.approval.outcome.check.group_bad', 'tab.chat.approval.outcome.check.group_warn');
  assert.ok(keys.length > 60);
  for (const k of keys) {
    assert.ok(get(en, k), `en ${k}`); assert.ok(get(it, k), `it ${k}`);
    assert.equal(ph(get(en, k)), ph(get(it, k)), `placeholders ${k}`);
  }
  // every refusal the model can name has a text
  for (const c of ['off', 'person_only', 'owner_only', 'not_found', 'mail_off', 'no_key', 'fields_invalid', 'allow_invalid', 'rate_invalid', 'kind_invalid', 'space_unsupported', 'mail_alias', 'mail_domain', 'limit']) {
    assert.ok(get(en, `tab.chat.triggers.err.${c}`), c);
  }
  assert.match(get(en, 'tab.chat.triggers.url_hint'), /VPN/);       // «VPN», not another word, in every language
  assert.match(get(it, 'tab.chat.triggers.url_hint'), /VPN/);
});
