// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the Agent Studio «Tool permissions» model (SPEC §891): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/chat/studio-toolmodes-model.js';

const tool = (name, kind, extra = {}) => ({ name, selector: `mcp:acme:${name}`, kind, title: '', description: `${name} does a thing`,
  default: kind === 'read' || kind === 'preview' ? 'allow' : 'ask', set: null, mode: kind === 'read' || kind === 'preview' ? 'allow' : 'ask',
  locked: null, available: true, offered: true, ...extra });
const SERVERS = [{ id: 's1', slug: 'acme', name: 'Acme Ledger', tools: [
  tool('get_balance', 'read'), tool('prepare_entry', 'preview'), tool('add_entry', 'write'),
  tool('delete_entry', 'destructive', { locked: 'name_destructive' }), tool('get_report', 'read', { set: 'ask', mode: 'ask' })] }];

test('the flag is the server\'s, never inferred', () => {
  assert.equal(M.available({ tool_modes: true }), true);
  assert.equal(M.available({}), false);
  assert.equal(M.available(null), false);
});

test('a locked write has «Allow» disabled, a locked read would not', () => {
  const c = M.controls(SERVERS[0].tools[3]);
  assert.deepEqual(c.map(x => [x.mode, x.on, x.disabled]), [['allow', false, true], ['ask', true, false], ['deny', false, false]]);
  assert.equal(M.controls(SERVERS[0].tools[0])[0].disabled, false);
  assert.equal(M.lockKey('name_payment'), 'name_payment');
  assert.equal(M.lockKey('something_new'), 'other');
});

test('search matches name, description and kind, every word; an empty integration is dropped', () => {
  assert.equal(M.filterServers(SERVERS, '')[0].tools.length, 5);
  assert.deepEqual(M.filterServers(SERVERS, 'entry')[0].tools.map(t => t.name), ['prepare_entry', 'add_entry', 'delete_entry']);
  assert.deepEqual(M.filterServers(SERVERS, 'destructive entry')[0].tools.map(t => t.name), ['delete_entry']);
  assert.deepEqual(M.filterServers(SERVERS, 'nothing here'), []);
});

test('counts per integration', () => {
  SERVERS[0].tools[4].mode = 'ask';
  assert.deepEqual(M.counts(SERVERS[0]), { allow: 2, ask: 3, deny: 0 });
});

test('bulk: reads allow clears what is not the default, writes ask never widens, locked stay out', () => {
  assert.deepEqual(M.bulk(SERVERS, 'reads_allow'), { 'mcp:acme:get_report': null });
  const s2 = [{ tools: [tool('add_entry', 'write', { set: 'allow', mode: 'allow' }), tool('add_row', 'write'),
    tool('delete_entry', 'destructive', { locked: 'name_destructive', set: 'deny', mode: 'deny' })] }];
  assert.deepEqual(M.bulk(s2, 'writes_ask'), { 'mcp:acme:add_entry': null, 'mcp:acme:delete_entry': null });
  assert.deepEqual(M.bulk(s2, 'reset'), { 'mcp:acme:add_entry': null, 'mcp:acme:delete_entry': null });
  assert.deepEqual(M.bulk(SERVERS, 'nonsense'), {});
});

test('a click: same mode or a locked allow sends nothing; a mode equal to the default clears the row', () => {
  const [read, , write, del] = SERVERS[0].tools;
  assert.equal(M.change(write, 'ask'), null);
  assert.equal(M.change(del, 'allow'), null);
  assert.deepEqual(M.change(write, 'allow'), { 'mcp:acme:add_entry': 'allow' });
  assert.deepEqual(M.change(write, 'deny'), { 'mcp:acme:add_entry': 'deny' });
  assert.deepEqual(M.change({ ...read, set: 'deny', mode: 'deny' }, 'allow'), { 'mcp:acme:get_balance': null });
  assert.equal(M.change(write, 'maybe'), null);
});

test('server codes map to messages, unknown ones fall through', () => {
  assert.equal(M.errorKey({ code: 'agents.tool_mode_floor' }), 'floor');
  assert.equal(M.errorKey({ code: 'agents.tool_mode_forbidden' }), 'forbidden');
  assert.equal(M.errorKey({ code: 'agents.tool_unknown' }), 'unknown');
  assert.equal(M.errorKey({ code: 'x' }), '');
  assert.equal(M.errorKey(null), '');
  assert.deepEqual(M.putBody({ a: 'ask' }), { modes: { a: 'ask' } });
});

test('a preview step has «Ask» disabled and a click on it sends nothing', () => {
  const pv = tool('prepare_entry', 'preview', { ask_blocked: 'preview' });
  assert.deepEqual(M.controls(pv).map(x => [x.mode, x.disabled]), [['allow', false], ['ask', true], ['deny', false]]);
  assert.equal(M.change(pv, 'ask'), null);
  assert.equal(M.errorKey({ code: 'agents.tool_mode_preview' }), 'preview');
  assert.equal(M.lockKey('destructive_hint'), 'destructive_hint');
});
