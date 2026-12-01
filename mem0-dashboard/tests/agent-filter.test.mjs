// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §438: the «Agents» category of the chat list (js/chat/agent-filter.js). Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as AF from '../js/chat/agent-filter.js';
import { everywherePath } from '../js/chat/space-chat.js';

const glyph = a => a.emoji || String(a.name || '?')[0].toUpperCase();
const AGENTS = [
  { id: 'ag_posta', name: 'Posta' },
  { id: 'ag_chef', name: 'Chef', emoji: '🍳', color: '#f4b860' },
  { id: 'ag_old', name: 'Vecchio', archived: true },
];

test('parse keeps one sane id and survives garbage (an old multi-select keeps its first agent)', () => {
  assert.deepEqual(AF.parse(null), []);
  assert.deepEqual(AF.parse('nope'), []);
  assert.deepEqual(AF.parse('{"a":1}'), []);
  assert.deepEqual(AF.parse(JSON.stringify(['none', '', 7, 'x'.repeat(70), 'ag_chef', 'ag_posta'])), ['ag_chef']);
  assert.deepEqual(AF.parse(AF.serialize(['ag_chef'])), ['ag_chef']);
});

test('narrow: tap one agent to narrow, tap it again for all, another switches', () => {
  assert.deepEqual(AF.narrow([], 'ag_chef'), ['ag_chef']);
  assert.deepEqual(AF.narrow(['ag_chef'], 'ag_chef'), []);
  assert.deepEqual(AF.narrow(['ag_chef'], 'ag_posta'), ['ag_posta']);
  assert.deepEqual(AF.narrow(['ag_chef'], ''), []);
});

test('effective: no filter outside the tab, the whole roster inside, the narrowed one when set', () => {
  assert.deepEqual(AF.effective('', [], AGENTS), []);
  assert.deepEqual(AF.effective('chat', ['ag_chef'], AGENTS), []);
  assert.deepEqual(AF.effective(AF.TAB, [], AGENTS), ['ag_posta', 'ag_chef', 'ag_old']);
  assert.deepEqual(AF.effective(AF.TAB, ['ag_chef'], AGENTS), ['ag_chef']);
  // a narrowing that left the roster falls back to every agent
  assert.deepEqual(AF.effective(AF.TAB, ['ag_gone'], AGENTS), ['ag_posta', 'ag_chef', 'ag_old']);
  assert.deepEqual(AF.effective(AF.TAB, [], []), []);
});

test('noAgents: the tab is on and the roster is empty', () => {
  assert.equal(AF.noAgents(AF.TAB, []), true);
  assert.equal(AF.noAgents(AF.TAB, AGENTS), false);
  assert.equal(AF.noAgents('', []), false);
});

test('param carries every roster id, comma-separated; nothing when empty', () => {
  assert.equal(AF.param([]), '');
  assert.equal(AF.param(AF.effective(AF.TAB, [], AGENTS)), 'ag_posta,ag_chef,ag_old');
});

test('chips: by name, archived only while narrowed to them', () => {
  assert.deepEqual(AF.chips(AGENTS, [], glyph).map(o => o.id), ['ag_chef', 'ag_posta']);
  assert.equal(AF.chips(AGENTS, [], glyph)[0].glyph, '🍳');
  const withOld = AF.chips(AGENTS, ['ag_old'], glyph);
  assert.deepEqual(withOld.map(o => o.id), ['ag_chef', 'ag_posta', 'ag_old']);
  assert.equal(withOld.at(-1).archived, true);
});

test('prune drops agents that are gone', () => {
  assert.deepEqual(AF.prune(['ag_chef', 'ag_gone'], AGENTS), ['ag_chef']);
  assert.deepEqual(AF.prune(['ag_chef'], []), []);
});

test('matches: only chats held with one of the ids, empty = every chat', () => {
  assert.equal(AF.matches({ agent_id: null }, []), true);
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, ['ag_chef', 'ag_posta']), true);
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, ['ag_posta']), false);
  assert.equal(AF.matches({ agent_id: null }, ['ag_posta']), false);
  assert.equal(AF.matches({}, ['ag_posta']), false);
  assert.equal(AF.matches({ agent_id: '' }, ['ag_posta']), false);
});

test('emptyKey: only inside the Agents tab', () => {
  assert.equal(AF.emptyKey('', [], true), '');
  assert.equal(AF.emptyKey('chat', ['a'], false), '');
  assert.equal(AF.emptyKey(AF.TAB, [], false), 'tab.chat.agent_filter.empty_any');
  assert.equal(AF.emptyKey(AF.TAB, [], true), 'tab.chat.agent_filter.empty_any_search');
  assert.equal(AF.emptyKey(AF.TAB, ['a'], false), 'tab.chat.agent_filter.empty');
  assert.equal(AF.emptyKey(AF.TAB, ['a'], true), 'tab.chat.agent_filter.empty_search');
});

test('the list of every space carries the agent parameter too', () => {
  assert.match(everywherePath({ agents: ['ag_chef', 'ag_posta'] }), /[?&]agent=ag_chef%2Cag_posta/);
  assert.doesNotMatch(everywherePath({}), /agent=/);
});

test('isAgentChat: a chat bound to a non-blank agent id (the same rule as matches), never the plain assistant (SPEC 443)', () => {
  assert.equal(AF.isAgentChat({ agent_id: 'ag_chef' }), true);
  for (const c of [{}, { agent_id: null }, { agent_id: '' }, { agent_id: '  ' }, null, undefined]) assert.equal(AF.isAgentChat(c), false);
  const ids = ['ag_chef'];
  for (const c of [{ agent_id: 'ag_chef' }, {}, { agent_id: '' }]) assert.equal(AF.isAgentChat(c), AF.matches(c, ids));
});
