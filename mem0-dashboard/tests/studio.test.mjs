// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the Agent Studio helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  SUBVIEWS,
  studioGroups, toolGroups, isSelected, groupState, toggleGroup, toggleTool, extraSelected,
  presetFromAgent, parsePreset, exportFileName, draftFromBody, sourceState, groupTemplates,
  templateValues, agentsUsing, ownerChoices, serverPrefix, PRESET_KEYS,
  catalogAgentRows, integratedFor,
  parseImport, bundleFileName, importDecisions, importCounts, updateChanges,
} from '../js/chat/studio.js';

test('SUBVIEWS contains agents, presets, sources, skills (no hub)', () => {
  assert.deepEqual(SUBVIEWS, ['agents', 'presets', 'sources', 'skills']);
});

const CAT = [
  { name: 'ask_brain', kind: 'server', group: 'builtin' },
  { name: 'web_search', kind: 'server', group: 'builtin' },
  { name: 'oapi__chef__cerca', kind: 'mcp', server: 'ERI Chef', protocol: 'openapi', group: 'openapi:chef',
    server_slug: 'chef', server_id: 's1', tool: 'cerca', risk: 'read' },
  { name: 'oapi__chef__salva', kind: 'mcp', server: 'ERI Chef', protocol: 'openapi', group: 'openapi:chef',
    server_slug: 'chef', server_id: 's1', tool: 'salva', risk: 'write', trusted: false },
  { name: 'mcp__gh__issues', kind: 'mcp', server: 'GitHub', protocol: 'mcp', group: 'mcp:gh', server_slug: 'gh' },
  { name: 'device:set_timer', kind: 'device', group: 'device' },
  { name: 'device:*', kind: 'device', group: 'device' },
];

test('studio groups: mine, shared accounts, others; archived out', () => {
  const g = studioGroups([
    { id: 1, name: 'b', owner: 'alice', editable: true },
    { id: 2, name: 'a', owner: 'alice', editable: true },
    { id: 3, name: 'f', owner: 'family', shared: true, editable: true },
    { id: 4, name: 'p', owner: 'bob', editable: false, visibility: 'everyone' },
    { id: 5, name: 'z', owner: 'alice', editable: true, archived: true },
  ], 'alice');
  assert.deepEqual(g.mine.map(a => a.id), [2, 1]);
  assert.deepEqual(g.shared.map(a => a.id), [3]);
  assert.deepEqual(g.others.map(a => a.id), [4]);
});

test('tool groups: built-in, servers by name with their pattern, phone last', () => {
  const g = toolGroups(CAT);
  assert.deepEqual(g.map(x => x.key), ['builtin', 'openapi:chef', 'mcp:gh', 'device']);
  assert.equal(g[1].pattern, 'oapi__chef__*');
  assert.equal(g[2].pattern, 'mcp__gh__*');
  assert.equal(g[3].pattern, 'device:*');
  assert.deepEqual(g[3].tools.map(x => x.name), ['device:set_timer']);
  assert.equal(serverPrefix('openapi'), 'oapi__');
});

test('group toggle uses the pattern for servers, names for built-ins', () => {
  const [builtin, chef] = toolGroups(CAT);
  let sel = toggleGroup(['oapi__chef__cerca'], chef, true);
  assert.deepEqual(sel, ['oapi__chef__*']);
  assert.equal(groupState(chef, sel), 'all');
  assert.ok(isSelected(sel, 'oapi__chef__salva', chef));
  sel = toggleGroup(sel, builtin, true);
  assert.deepEqual(sel, ['oapi__chef__*', 'ask_brain', 'web_search']);
  assert.equal(groupState(builtin, sel), 'all');
  sel = toggleGroup(sel, chef, false);
  assert.deepEqual(sel, ['ask_brain', 'web_search']);
  assert.equal(groupState(chef, sel), 'none');
});

test('turning one tool off inside a pattern expands the rest', () => {
  const chef = toolGroups(CAT)[1];
  const sel = toggleTool(['oapi__chef__*', 'web_search'], 'oapi__chef__salva', chef, false);
  assert.deepEqual(sel, ['web_search', 'oapi__chef__cerca']);
  assert.equal(groupState(chef, sel), 'some');
  assert.deepEqual(toggleTool(sel, 'oapi__chef__salva', chef, true),
    ['web_search', 'oapi__chef__cerca', 'oapi__chef__salva']);
});

test('extra selections: patterns and tools not in the catalogue', () => {
  const g = toolGroups(CAT);
  assert.deepEqual(extraSelected(['web_*', 'ask_brain', 'oapi__finance__*', 'oapi__chef__*'], g),
    ['web_*', 'oapi__finance__*']);
});

test('preset export has the packaged keys, knowledge only when set', () => {
  const p = presetFromAgent({ id: 'x', owner: 'alice', name: 'Chef', tools: ['a'], starters: ['s'], instructions: 'i' });
  assert.deepEqual(Object.keys(p), PRESET_KEYS);
  assert.equal(p.visibility, 'private');
  assert.equal(presetFromAgent({ name: 'x', tools: null }).tools, null);
  assert.deepEqual(presetFromAgent({ name: 'x', knowledge: [{ type: 'nextcloud', path: '/A' }] }).knowledge,
    [{ type: 'nextcloud', path: '/A' }]);
});

test('preset files are parsed defensively', () => {
  assert.deepEqual(parsePreset('{'), { error: 'json' });
  assert.deepEqual(parsePreset('[]'), { error: 'shape' });
  assert.deepEqual(parsePreset('{"tools":[]}'), { error: 'name' });
  assert.deepEqual(parsePreset('{"name":"x","tools":"all"}'), { error: 'shape' });
  assert.deepEqual(parsePreset('x'.repeat(70000)), { error: 'size' });
  const r = parsePreset(JSON.stringify({ name: 'ERI Chef', tools: ['oapi__chef__*'], owner: 'eve', id: 'zzz' }));
  assert.deepEqual(r.preset, { name: 'ERI Chef', tools: ['oapi__chef__*'] });
});

test('export file name', () => {
  assert.equal(exportFileName('ERI Chef'), 'eri-chef.agent.json');
  assert.equal(exportFileName('Città & co.'), 'citta-co.agent.json');
  assert.equal(exportFileName(''), 'agent.agent.json');
});

test('draft agent from the builder body', () => {
  assert.deepEqual(draftFromBody({ name: ' ', instructions: 'i', tools: [], starters: ['x'] }),
    { name: 'Draft', instructions: 'i', model: null, tools: [], knowledge: [] });
  assert.equal(draftFromBody({ name: 'A' }).tools, null);
});

test('tool source state', () => {
  assert.equal(sourceState({ enabled: false }).key, 'off');
  assert.equal(sourceState({ enabled: true, last_error: 'x' }).tone, 'err');
  assert.equal(sourceState({ enabled: true }).key, 'pending');
  assert.equal(sourceState({ enabled: true, tools_fetched_at: 1, tools_available: 0 }).key, 'no_tools');
  assert.equal(sourceState({ enabled: true, tools_fetched_at: 1, tools_available: 3 }).key, 'ok');
});

test('templates grouped in the server order, values and missing fields', () => {
  const g = groupTemplates([{ id: 'a', group: 'remote' }, { id: 'b', group: 'eri' }], ['eri', 'home', 'remote']);
  assert.deepEqual(g.map(x => x.group), ['eri', 'remote']);
  const tpl = { fields: [{ key: 'base', required: true, default: 'http://chef-agent:8000' },
    { key: 'token', required: true, default: '' }, { key: 'opt', required: false, default: '' }] };
  assert.deepEqual(templateValues(tpl, { token: ' s ' }),
    { values: { base: 'http://chef-agent:8000', token: 's' }, missing: [] });
  assert.deepEqual(templateValues(tpl, {}).missing, ['token']);
});

test('agents using a source and owner choices', () => {
  const ags = [{ id: 1, tools: ['oapi__chef__*'] }, { id: 2, tools: null }, { id: 3, tools: ['mcp__chef__x'] }];
  assert.deepEqual(agentsUsing(ags, 'chef', 'openapi').map(a => a.id), [1]);
  assert.deepEqual(ownerChoices({ user_id: 'alice', scope: ['alice', 'family', 'other'], declared_scope: 'alice+family' }),
    ['alice', 'family']);
  assert.deepEqual(ownerChoices(null), []);
});

test('catalogAgentRows: bundled not installed → install with presetId', () => {
  const hubData = {
    items: [{ kind: 'agent', id: 'chef', key: 'chef-key', hub: 'bundled', name: 'Chef', description: 'Cook', emoji: '👨‍🍳', verified: true }],
    hubs: [],
  };
  const rows = catalogAgentRows(hubData, [], []);
  assert.equal(rows[0].action, 'install');
  assert.equal(rows[0].presetId, 'chef');
  assert.equal(rows[0].origin, null);
});

test('catalogAgentRows: hub not installed → review with origin', () => {
  const hubData = {
    items: [{ kind: 'agent', id: 'a1', key: 'a1-key', hub: 'hub1', name: 'Agent1', description: '', emoji: null, verified: true }],
    hubs: [{ id: 'hub1', name: 'My Hub' }],
  };
  const rows = catalogAgentRows(hubData, [], []);
  assert.equal(rows[0].action, 'review');
  assert.equal(rows[0].origin, 'My Hub');
  assert.equal(rows[0].presetId, null);
});

test('catalogAgentRows: installed with different sha → update', () => {
  const hubData = {
    items: [{ kind: 'agent', id: 'a1', key: 'a1-key', hub: 'bundled', name: 'A1', installed_id: 'inst1', sha256: 'new-sha', verified: true }],
    hubs: [],
  };
  const agents = [{ id: 'inst1', hub: { sha256: 'old-sha' } }];
  const rows = catalogAgentRows(hubData, [], agents);
  assert.equal(rows[0].action, 'update');
});

test('catalogAgentRows: installed with same sha → open', () => {
  const hubData = {
    items: [{ kind: 'agent', id: 'a1', key: 'a1-key', hub: 'bundled', name: 'A1', installed_id: 'inst1', sha256: 'same-sha', verified: true }],
    hubs: [],
  };
  const agents = [{ id: 'inst1', hub: { sha256: 'same-sha' } }];
  const rows = catalogAgentRows(hubData, [], agents);
  assert.equal(rows[0].action, 'open');
});

test('catalogAgentRows: fallback to presets when hubData null', () => {
  const presets = [{ id: 'p1', name: 'Preset1', description: 'desc', emoji: '📌', installed_id: null, missing_servers: [] }];
  const rows = catalogAgentRows(null, presets, []);
  assert.equal(rows[0].action, 'install');
  assert.equal(rows[0].key, 'bundled:agent:p1');
  assert.equal(rows[0].presetId, 'p1');
});

test('integratedFor: finds connected integration', () => {
  const items = [
    { template: 'slack', state: 'connected', configure_at: { web: '/settings/slack' } },
    { template: 'github', state: 'off' },
  ];
  const result = integratedFor('slack', items);
  assert(result);
  assert.equal(result.state, 'connected');
});

test('integratedFor: finds provided_by_server integration', () => {
  const items = [{ template: 'github', state: 'provided_by_server' }];
  const result = integratedFor('github', items);
  assert(result);
});

test('integratedFor: returns null for off state', () => {
  const items = [{ template: 'slack', state: 'off' }];
  const result = integratedFor('slack', items);
  assert.equal(result, null);
});

test('integratedFor: returns null when not found', () => {
  const items = [{ template: 'slack', state: 'connected' }];
  const result = integratedFor('github', items);
  assert.equal(result, null);
});

// ── backups (SPEC §186) ─────────────────────────────────────────────────────

test('parseImport: bundle, preset, list, errors', () => {
  const b = { format: 'eri.agents-bundle', version: 1, agents: [{ preset: { name: 'A' } }] };
  assert.equal(parseImport(JSON.stringify(b)).count, 1);
  assert.equal(parseImport(JSON.stringify({ name: 'Solo' })).count, 1);
  assert.equal(parseImport(JSON.stringify([{ name: 'a' }, { name: 'b' }])).count, 2);
  assert.equal(parseImport('{').error, 'json');
  assert.equal(parseImport('[]').error, 'shape');
  assert.equal(parseImport(JSON.stringify({ ...b, version: 2 })).error, 'version');
  assert.equal(parseImport(JSON.stringify({ format: 'x', agents: [] })).error, 'shape');
  assert.equal(parseImport(JSON.stringify({ description: 'no name' })).error, 'name');
  assert.equal(parseImport('x'.repeat(2000001)).error, 'size');
});

test('bundleFileName uses the local date', () => {
  assert.equal(bundleFileName(new Date(2026, 10, 8, 23, 0)), 'eri-agents-2026-11-08.json');
});

test('importDecisions only for conflicts and known modes', () => {
  const res = [{ index: 0, target: { id: 'a' } }, { index: 1, target: null }, { index: 2, target: { id: 'b' } }];
  assert.deepEqual(importDecisions(res, { 0: 'overwrite', 1: 'skip', 2: 'nope' }), { 0: 'overwrite' });
  assert.deepEqual(importCounts([{ action: 'create' }, { action: 'copy', target: {} }, { action: 'error' }]),
    { create: 1, copy: 1, overwrite: 0, skip: 0, error: 1, conflicts: 1 });
});

test('updateChanges: who changed what', () => {
  assert.deepEqual(updateChanges([
    { field: 'name', hub: true, mine: false, conflict: false },
    { field: 'description', hub: false, mine: true, conflict: false },
    { field: 'instructions', hub: true, mine: true, conflict: false },
    { field: 'color', hub: true, mine: true, conflict: true },
  ]).map(x => x.who), ['hub', 'mine', 'both', 'conflict']);
});

test('catalogAgentRows: an ignored hub version is not offered as an update', () => {
  const hubData = { items: [{ kind: 'agent', id: 's', key: 'k', hub: 'h', installed_id: 'x', sha256: 'new' }], hubs: [] };
  const inst = [{ id: 'x', hub: { sha256: 'old', ignored: 'new' } }];
  assert.equal(catalogAgentRows(hubData, [], inst)[0].action, 'open');
  assert.equal(catalogAgentRows(hubData, [], [{ id: 'x', hub: { sha256: 'old' } }])[0].action, 'update');
});

test('setGroupMode: all, none and some keep the selection coherent', async () => {
  const { setGroupMode, groupState, toolGroups } = await import('../js/chat/studio.js');
  const cat = [{ name: 'oapi__cms__a', kind: 'mcp', protocol: 'openapi', server_slug: 'cms', server: 'CMS', group: 'openapi:cms' },
    { name: 'oapi__cms__b', kind: 'mcp', protocol: 'openapi', server_slug: 'cms', server: 'CMS', group: 'openapi:cms' }];
  const g = toolGroups(cat).find(x => x.kind === 'server');
  assert.deepEqual(setGroupMode(['web_search'], g, 'all'), ['web_search', 'oapi__cms__*']);
  assert.deepEqual(setGroupMode(['oapi__cms__*', 'web_search'], g, 'none'), ['web_search']);
  const some = setGroupMode(['oapi__cms__*'], g, 'some');
  assert.deepEqual(some.sort(), ['oapi__cms__a', 'oapi__cms__b']);
  assert.equal(groupState(g, some), 'some');
  assert.deepEqual(setGroupMode(['web_search'], g, 'some'), ['web_search']);
});
