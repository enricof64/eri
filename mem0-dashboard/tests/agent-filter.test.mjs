// SPEC §432: the agent filter of the chat list (js/chat/agent-filter.js). Fictional data only.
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

test('parse keeps only sane ids and survives garbage', () => {
  assert.deepEqual(AF.parse(null), []);
  assert.deepEqual(AF.parse('nope'), []);
  assert.deepEqual(AF.parse('{"a":1}'), []);
  assert.deepEqual(AF.parse(JSON.stringify(['a', 'a', '', 7, 'x'.repeat(70), 'none'])), ['a', 'none']);
  assert.deepEqual(AF.parse(AF.serialize(['ag_chef', 'none'])), ['ag_chef', 'none']);
});

test('toggle keeps the picking order and ignores an empty id', () => {
  let s = [];
  s = AF.toggle(s, 'b'); s = AF.toggle(s, 'a'); s = AF.toggle(s, 'c');
  assert.deepEqual(s, ['b', 'a', 'c']);
  assert.deepEqual(AF.toggle(s, 'a'), ['b', 'c']);
  assert.deepEqual(AF.toggle(s, ''), s);
});

test('param joins with commas, nothing when empty', () => {
  assert.equal(AF.param([]), '');
  assert.equal(AF.param(['ag_chef', AF.ASSISTANT]), 'ag_chef,none');
});

test('options: assistant first, agents by name, archived only when selected', () => {
  const plain = AF.options(AGENTS, [], 'ERI', glyph);
  assert.deepEqual(plain.map(o => o.id), ['none', 'ag_chef', 'ag_posta']);
  assert.equal(plain[0].assistant, true);
  assert.equal(plain[0].glyph, 'E');
  assert.equal(plain[1].glyph, '🍳');
  const withOld = AF.options(AGENTS, ['ag_old'], 'ERI', glyph);
  assert.deepEqual(withOld.map(o => o.id), ['none', 'ag_chef', 'ag_posta', 'ag_old']);
  assert.equal(withOld.at(-1).archived, true);
});

test('prune drops agents that are gone, keeps the assistant', () => {
  assert.deepEqual(AF.prune(['ag_chef', 'ag_gone', 'none'], AGENTS), ['ag_chef', 'none']);
});

test('matches: an agent or the assistant, empty = every chat', () => {
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, []), true);
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, ['ag_chef', 'ag_posta']), true);
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, ['ag_posta']), false);
  assert.equal(AF.matches({ agent_id: null }, ['ag_posta']), false);
  assert.equal(AF.matches({}, ['none']), true);
  assert.equal(AF.matches({ agent_id: '' }, ['none']), true);
  assert.equal(AF.matches({ agent_id: 'ag_chef' }, ['none']), false);
});

test('names and the empty-state key', () => {
  const o = AF.options(AGENTS, [], 'ERI', glyph);
  assert.deepEqual(AF.names(['ag_chef', 'none', 'ag_gone'], o, 'ERI'), ['Chef', 'ERI', 'ag_gone']);
  assert.equal(AF.emptyKey([], true), '');
  assert.equal(AF.emptyKey(['a'], false), 'tab.chat.agent_filter.empty');
  assert.equal(AF.emptyKey(['a'], true), 'tab.chat.agent_filter.empty_search');
});

test('the list of every space carries the agent parameter too', () => {
  assert.match(everywherePath({ agents: ['ag_chef', 'none'] }), /[?&]agent=ag_chef%2Cnone/);
  assert.doesNotMatch(everywherePath({}), /agent=/);
});
