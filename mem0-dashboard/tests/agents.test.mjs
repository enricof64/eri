// Unit tests of the chat's agent helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  toolsMode, agentForm, agentBody, parseKnowledge, parseKeywords, knowledgeText, agentGlyph, pickerAgents,
  findAgent, checklist, cssColor, TOOLS_ALL, TOOLS_NONE, TOOLS_CUSTOM,
} from '../js/chat/agents.js';

test('tool modes: null = all, [] = none, list = custom', () => {
  assert.equal(toolsMode(null), TOOLS_ALL);
  assert.equal(toolsMode(undefined), TOOLS_ALL);
  assert.equal(toolsMode([]), TOOLS_NONE);
  assert.equal(toolsMode(['web_search']), TOOLS_CUSTOM);
});

test('form -> body: tools by mode, starters and knowledge by line, nulls for empties', () => {
  const base = { name: '  Cook ', emoji: '', color: 'red', model: '', starters: 'a\n\n b \n',
                 knowledge: '/Recipes\npl-9\n', tools: ['web_search', 'web_search'] };
  const all = agentBody({ ...base, toolsMode: TOOLS_ALL });
  assert.equal(all.tools, null);
  assert.equal(all.name, 'Cook');
  assert.equal(all.emoji, null);
  assert.equal(all.color, null);
  assert.equal(all.model, null);
  assert.deepEqual(all.starters, ['a', 'b']);
  assert.deepEqual(all.knowledge, [{ type: 'nextcloud', path: '/Recipes' }, { type: 'document', id: 'pl-9' }]);
  assert.deepEqual(agentBody({ ...base, toolsMode: TOOLS_NONE }).tools, []);
  assert.deepEqual(agentBody({ ...base, toolsMode: TOOLS_CUSTOM }).tools, ['web_search']);
  assert.equal(agentBody({ ...base, visibility: 'world' }).visibility, 'private');
  assert.equal(agentBody({ ...base, starters: 'x\n'.repeat(20) }).starters.length, 8);
});

test('agent -> form -> body round trip', () => {
  const a = { name: 'Garden', emoji: '🌱', color: '#228833', instructions: 'Be brief.',
              model: 'fast-model', tools: ['web_*', 'device:*'], starters: ['When?'],
              knowledge: [{ type: 'nextcloud', path: '/Garden' }, { type: 'document', id: 'd1' }],
              visibility: 'everyone', description: 'Plants', summary: 'Garden care',
              keywords: ['garden', 'plant*'] };
  const f = agentForm(a);
  assert.equal(f.toolsMode, TOOLS_CUSTOM);
  assert.equal(f.knowledge, '/Garden\nd1');
  const b = agentBody(f);
  for (const k of ['name', 'emoji', 'color', 'instructions', 'model', 'tools', 'starters', 'knowledge',
                   'visibility', 'description', 'summary', 'keywords']) assert.deepEqual(b[k], a[k], k);
  assert.equal(f.keywords, 'garden, plant*');
  assert.equal(agentForm(null).toolsMode, TOOLS_ALL);
});

test('keywords parsing (SPEC §154)', () => {
  assert.deepEqual(parseKeywords(' Garden ,garden\nplant*, x,  big   tree '), ['garden', 'plant*', 'big tree']);
  assert.deepEqual(parseKeywords(''), []);
  assert.equal(parseKeywords(Array.from({ length: 40 }, (_, i) => `k${i}`).join(',')).length, 30);
});

test('knowledge parsing and text', () => {
  assert.deepEqual(parseKnowledge(''), []);
  assert.equal(knowledgeText([{ type: 'document', id: 'x' }, { type: 'nextcloud', path: '/y' }]), 'x\n/y');
});

test('glyph, colour, picker order, lookup, checklist', () => {
  assert.equal(agentGlyph({ name: 'bob', emoji: '' }), 'B');
  assert.equal(agentGlyph({ name: 'x', emoji: '🎬' }), '🎬');
  assert.equal(agentGlyph({ name: '' }), '?');
  assert.equal(cssColor('#a1B2c3'), '#a1B2c3');
  assert.equal(cssColor('javascript:1'), '');
  const list = [
    { id: '1', name: 'Zeta', owner: 'alice' },
    { id: '2', name: 'Alpha', owner: 'other', shared: true, editable: false },
    { id: '3', name: 'Beta', owner: 'family', shared: true, editable: true },
    { id: '4', name: 'Old', owner: 'alice', archived: true },
  ];
  assert.deepEqual(pickerAgents(list, 'alice').map(a => a.id), ['1', '3', '2']);
  assert.equal(findAgent(list, '3').name, 'Beta');
  assert.equal(findAgent(list, ''), null);
  const cat = [{ name: 'web_search', kind: 'server' }];
  assert.deepEqual(checklist(cat, ['web_search', 'mcp_*']).map(t => t.name), ['web_search', 'mcp_*']);
});
