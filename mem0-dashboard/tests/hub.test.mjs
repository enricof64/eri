// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the Hub helpers (SPEC §42.12): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { filterItems, defaultTicked, permGroups, writesTicked, dropped, installState, installBody, badgeKey, networkKeys } from '../js/chat/hub.js';

test('filterItems: kind filtering', () => {
  const items = [
    { kind: 'agent', id: 'a1' }, { kind: 'skill', id: 's1' },
    { kind: 'agent', id: 'a2' }, { kind: 'skill', id: 's2' },
  ];
  assert.deepEqual(filterItems(items, '').map(i => i.id), ['a1', 's1', 'a2', 's2']);
  assert.deepEqual(filterItems(items, 'agent').map(i => i.id), ['a1', 'a2']);
  assert.deepEqual(filterItems(items, 'skill').map(i => i.id), ['s1', 's2']);
  assert.deepEqual(filterItems(null, 'agent'), []);
});

test('defaultTicked: all entries pre-ticked', () => {
  const perms = { entries: [
    { tool: 'a' }, { tool: 'b' }, { tool: 'c' },
  ] };
  assert.deepEqual(defaultTicked(perms), ['a', 'b', 'c']);
  assert.deepEqual(defaultTicked(null), []);
  assert.deepEqual(defaultTicked({}), []);
});

test('permGroups: entries grouped by group, unknown groups to write', () => {
  const perms = { entries: [
    { tool: 't1', group: 'read' }, { tool: 't2', group: 'write' },
    { tool: 't3', group: 'server' }, { tool: 't4', group: 'unknown' },
    { tool: 't5' }, // no group → default 'write' then to write again
  ] };
  const g = permGroups(perms);
  assert.deepEqual(g.read.map(e => e.tool), ['t1']);
  assert.deepEqual(g.write.map(e => e.tool), ['t2', 't4', 't5']);
  assert.deepEqual(g.server.map(e => e.tool), ['t3']);
  assert.deepEqual(g.device.map(e => e.tool), []);
  assert.deepEqual(g.all.map(e => e.tool), []);
});

test('writesTicked: true when ticked entry has write or "*" is ticked', () => {
  const perms = { entries: [
    { tool: '*', write: true }, { tool: 'read_a', write: false }, { tool: 'write_b', write: true },
  ] };
  // "*" ticked → true (all tools)
  assert.ok(writesTicked(perms, ['*']));
  // write_b ticked → true
  assert.ok(writesTicked(perms, ['write_b']));
  // "*" + read_a ticked → true (has *)
  assert.ok(writesTicked(perms, ['*', 'read_a']));
  // read_a ticked → false (read only)
  assert.ok(!writesTicked(perms, ['read_a']));
  // nothing ticked → false
  assert.ok(!writesTicked(perms, []));
  assert.ok(!writesTicked(perms, null));
});

test('writesTicked: does NOT count connectors', () => {
  const perms = { entries: [{ tool: 'read_a', write: false }], connectors: ['slack'] };
  // Ticked read-only tools + connectors → false (connectors don't count)
  assert.ok(!writesTicked(perms, ['read_a']));
});

test('installState: verification and writes checks', () => {
  const perms = { entries: [{ tool: 'write_a', write: true }] };

  // Unverified without confirmation → reason 'confirm'
  const cur1 = { verified: false, permissions: perms };
  assert.deepEqual(installState(cur1, ['write_a'], false, true), { ok: false, reason: 'confirm' });

  // Unverified with confirmation → ok
  assert.deepEqual(installState(cur1, ['write_a'], true, true), { ok: true, reason: null });

  // Unverified, writes ticked, not allowed → reason 'writes'
  assert.deepEqual(installState(cur1, ['write_a'], true, false), { ok: false, reason: 'writes' });

  // Verified → ok
  const cur2 = { verified: true, permissions: perms };
  assert.deepEqual(installState(cur2, ['write_a'], false, false), { ok: true, reason: null });

  // Read-only ticked, unverified, not confirmed → reason 'confirm'
  const perms3 = { entries: [{ tool: 'read_a', write: false }] };
  const cur3 = { verified: false, permissions: perms3 };
  assert.deepEqual(installState(cur3, ['read_a'], false, false), { ok: false, reason: 'confirm' });

  // Read-only ticked, unverified, confirmed → ok (no writes)
  assert.deepEqual(installState(cur3, ['read_a'], true, false), { ok: true, reason: null });
});

test('installBody: includes hub, kind, id, sha256; tools in entries order for agents only', () => {
  const perms = { entries: [
    { tool: 'first', group: 'read' }, { tool: 'second', group: 'write' }, { tool: 'third', group: 'write' },
  ] };
  const cur = {
    item: { hub: 'example', kind: 'agent', id: 'my-agent', sha256: 'abc123' },
    permissions: perms,
    sha256: 'abc123',
    commit: 'def456',
  };

  // Agent with ticked tools in mixed order → tools in entries order
  const body = installBody(cur, ['third', 'first'], false, 'en');
  assert.equal(body.hub, 'example');
  assert.equal(body.kind, 'agent');
  assert.equal(body.id, 'my-agent');
  assert.equal(body.sha256, 'abc123');
  assert.equal(body.commit, 'def456');
  assert.equal(body.lang, 'en');
  assert.deepEqual(body.tools, ['first', 'third']); // entries order, not tick order

  // Skill → no tools
  const curSkill = { item: { hub: 'example', kind: 'skill', id: 'my-skill' }, permissions: perms, sha256: 'xyz' };
  const bodySkill = installBody(curSkill, ['first'], false, 'en');
  assert.equal(bodySkill.tools, undefined);

  // Confirm flag
  const bodyConfirm = installBody(cur, ['first'], true, 'en');
  assert.equal(bodyConfirm.confirm_unverified, true);
});

test('badgeKey: bundled, official, else external', () => {
  assert.equal(badgeKey({ badge: 'bundled' }), 'bundled');
  assert.equal(badgeKey({ badge: 'official' }), 'official');
  assert.equal(badgeKey({ badge: 'other' }), 'external');
  assert.equal(badgeKey({ badge: 'unknown' }), 'external');
  assert.equal(badgeKey({}), 'external');
  assert.equal(badgeKey(null), 'external');
});

test('networkKeys: array of web and/or tool_servers', () => {
  assert.deepEqual(networkKeys({ network: ['web', 'tool_servers'] }), ['web', 'tool_servers']);
  assert.deepEqual(networkKeys({ network: ['web'] }), ['web']);
  assert.deepEqual(networkKeys({ network: [] }), []);
  assert.deepEqual(networkKeys({ network: null }), []);
  assert.deepEqual(networkKeys(null), []);
  assert.deepEqual(networkKeys({}), []);
});

test('dropped: a literal built-in the person lacks never counts as a write', () => {
  const perms = { entries: [
    { tool: 'ask_brain', group: 'read', write: false, available: true },
    { tool: 'no_such_tool', group: 'write', write: true, available: false },
    { tool: 'mail_*', group: 'write', write: true, available: false },
    { tool: 'mcp__x__*', group: 'server', write: true, available: false },
  ] };
  assert.equal(dropped(perms.entries[1]), true);
  assert.equal(dropped(perms.entries[2]), false);          // a pattern may match later
  assert.equal(dropped(perms.entries[3]), false);          // a server we cannot see: fail-closed
  assert.equal(writesTicked(perms, ['ask_brain', 'no_such_tool']), false);
  assert.equal(writesTicked(perms, ['mail_*']), true);
  assert.equal(writesTicked(perms, ['mcp__x__*']), true);
});
