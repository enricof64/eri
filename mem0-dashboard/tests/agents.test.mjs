// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat's agent helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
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

// SPEC §264: autonomy, alias, consult opt-ins and budget in the form and the API body
import { autonomyBody, autonomyOptions, AUTONOMY_LEVELS } from '../js/chat/agents.js';

test('autonomy defaults to off and round-trips through the form', () => {
  assert.equal(agentForm(null).autonomy, 'off');
  const f = agentForm({ autonomy: 'propose', alias: 'fin', callable: true, can_consult: true, budget: { monthly: 5 } });
  assert.deepEqual([f.autonomy, f.alias, f.callable, f.canConsult, f.budget], ['propose', 'fin', true, true, '5']);
  const b = agentBody({ ...f, name: 'x' });
  assert.equal(b.autonomy, 'propose'); assert.equal(b.alias, 'fin');
  assert.deepEqual(b.budget, { monthly: 5 }); assert.equal(b.callable, true); assert.equal(b.can_consult, true);
});

test('autonomyBody never sends an unknown level and cleans alias and budget', () => {
  assert.equal(autonomyBody({ autonomy: 'root' }).autonomy, 'off');
  assert.equal(autonomyBody({}).autonomy, 'off');
  assert.equal(autonomyBody({ alias: ' @Fin ' }).alias, 'fin');
  assert.equal(autonomyBody({ alias: '  ' }).alias, null);
  assert.equal(autonomyBody({ budget: '-3' }).budget, null);
  assert.equal(autonomyBody({ budget: 'abc' }).budget, null);
  assert.deepEqual(autonomyBody({ budget: '2,5' }).budget, { monthly: 2.5 });
});

test('the selector offers act only when the server allows it (or it is already set)', () => {
  assert.deepEqual(autonomyOptions(false, 'off'), ['off', 'read', 'propose']);
  assert.deepEqual(autonomyOptions(true, 'off'), AUTONOMY_LEVELS);
  assert.deepEqual(autonomyOptions(false, 'act'), AUTONOMY_LEVELS);
});

test('nginx lets the proposals and per-agent routes of SPEC §264 through', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of ['/assist/v1/agents/proposals', '/assist/v1/agents/proposals/0123abcd/approve',
    '/assist/v1/agents/proposals/0123abcd/reject', '/assist/v1/agents/abc123/proposals']) assert.ok(re.test(ok), ok);
});

test('sharing with chosen people (SPEC §447)', async () => {
  const { shareBody, serviceRows, publishReport } = await import('../js/chat/agents.js');
  const base = { name: 'x', toolsMode: TOOLS_ALL, sharedWith: ['carol', 'carol', 'dora'], shareHousehold: ['media'] };
  const p = agentBody({ ...base, visibility: 'people' });
  assert.equal(p.visibility, 'people');
  assert.deepEqual(p.shared_with, ['carol', 'dora']);
  assert.deepEqual(p.share_household, ['media']);
  const e = agentBody({ ...base, visibility: 'everyone' });
  assert.equal(e.shared_with, undefined);
  assert.deepEqual(e.share_household, ['media']);
  const v = agentBody({ ...base, visibility: 'private' });
  assert.equal(v.shared_with, undefined);
  assert.equal(v.share_household, undefined);
  assert.deepEqual(shareBody({ visibility: 'people', sharedWith: [] }), { shared_with: [] });
  const f = agentForm({ name: 'a', visibility: 'people', shared_with: ['carol'] });
  assert.deepEqual(f.sharedWith, ['carol']);
  assert.deepEqual(agentForm(null).sharedWith, []);

  const plan = { servers: [{ slug: 'chef', state: 'per_person' }, { slug: 'media', state: 'household_unmarked' },
    { slug: 'unraid', state: 'admin_only' }, { slug: 'old', state: 'household' }, { slug: 'g', state: 'shared' }] };
  const act = (h) => Object.fromEntries(serviceRows(plan, h).map(r => [r.slug, r.action]));
  assert.deepEqual(act([]), { chef: 'auto', media: 'confirm', unraid: 'none', old: 'as_is', g: 'done' });
  assert.equal(act(['media']).media, 'confirmed');
  assert.equal(serviceRows(plan).find(r => r.slug === 'unraid').can_confirm, false);
  assert.equal(serviceRows(plan).find(r => r.slug === 'media').can_confirm, true);

  assert.deepEqual(publishReport(null), []);
  assert.deepEqual(publishReport({ not_members: ['dora'], held: ['chef'], shared: [] }).map(r => r.key), ['not_members', 'held']);
});
