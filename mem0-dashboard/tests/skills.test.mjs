// Unit tests of the ERI Skills helpers (SPEC §42): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { skillGroups, promptState, fitsAlways, skillBody, MODES, fold, matches, byCollection,
  collectionBody, tickedTokens, agentNeeds, reaches, TARGETS } from '../js/chat/skills.js';

test('groups by origin, server order kept, unknown origins dropped', () => {
  const g = skillGroups([
    { id: 'adhd-focus', origin: 'builtin' }, { id: 'b', origin: 'personal' },
    { id: 'a', origin: 'personal' }, { id: 's', origin: 'shared' }, { id: 'x', origin: 'other' }, null,
  ]);
  assert.deepEqual(g.builtin.map(s => s.id), ['adhd-focus']);
  assert.deepEqual(g.shared.map(s => s.id), ['s']);
  assert.deepEqual(g.personal.map(s => s.id), ['b', 'a']);
});

test('prompt state: off, always, on request, demoted', () => {
  assert.equal(promptState({ enabled: false, in_prompt: null }).key, 'off');
  assert.equal(promptState({ enabled: true, mode: 'always', in_prompt: 'always' }).key, 'always');
  assert.equal(promptState({ enabled: true, mode: 'on_request', in_prompt: 'on_request' }).key, 'on_request');
  const d = promptState({ enabled: true, mode: 'always', in_prompt: 'on_request' });
  assert.equal(d.key, 'demoted');
  assert.equal(d.tone, 'warn');
});

test('fits always-on by chars or body', () => {
  assert.ok(fitsAlways({ chars: 10 }, { always: 10 }));
  assert.ok(!fitsAlways({ chars: 11 }, { always: 10 }));
  assert.ok(!fitsAlways({ body: 'x'.repeat(6001) }, null));
});

test('skill body: validation, trimming, admin-only fields on creation', () => {
  assert.deepEqual(skillBody({ name: ' ', body: 'x' }), { error: 'tab.chat.studio.sk.err_name' });
  assert.deepEqual(skillBody({ name: 'a', body: '  ' }), { error: 'tab.chat.studio.sk.err_body' });
  assert.deepEqual(skillBody({ name: 'a', body: 'xx', mode: 'always' }, { limits: { always: 1 } }),
    { error: 'tab.chat.studio.sk.err_long' });
  const b = skillBody({ name: ' Cene ', description: ' d ', body: 'a\r\nb', mode: 'boh', shared: true, default_on: true });
  assert.deepEqual(b, { name: 'Cene', description: 'd', body: 'a\nb', mode: 'on_request' });
  const s = skillBody({ name: 'T', body: 'x', mode: 'always', shared: true, default_on: true }, { admin: true });
  assert.equal(s.shared, true);
  assert.equal(s.default_on, true);
  assert.equal(skillBody({ name: 'T', body: 'x', shared: true }, { admin: true, creating: false }).shared, undefined);
  assert.deepEqual(MODES, ['always', 'on_request', 'catalog']);
});

test('catalog state, search with folded accents, grouping by collection', () => {
  assert.equal(promptState({ enabled: true, mode: 'catalog', in_prompt: 'catalog' }).key, 'catalog');
  assert.equal(fold('Brainstórming'), 'brainstorming');
  const s = { id: 'diagram-design-1a2b', name: 'diagram-design', description: 'Editorial SVG', collection: 'github.com/acme/kit/skills' };
  assert.ok(matches(s, '')); assert.ok(matches(s, 'svg DIAGRAM')); assert.ok(matches(s, 'acme'));
  assert.ok(!matches(s, 'svg tarot'));
  const g = byCollection([{ id: 'a' }, { id: 'b', collection: 'c1', enabled: true }, { id: 'c', collection: 'c1' },
    { id: 'd', collection: 'c2', enabled: true }, null]);
  assert.deepEqual(g.loose.map(x => x.id), ['a']);
  assert.deepEqual(g.collections.map(c => [c.name, c.skills.length, c.on]), [['c1', 2, 1], ['c2', 1, 1]]);
});

test('collection body: only ticked, reviewed skills; mode optional; tokens', () => {
  const pv = { url: 'https://github.com/acme/kit', commit: 'a'.repeat(40), folder: 'skills', kind: 'skills', skills: [
    { path: 'a/SKILL.md', sha256: 'x', tokens: 10 }, { path: 'b/SKILL.md', sha256: 'y', tokens: 5 },
    { path: 'c/SKILL.md', sha256: null, error: 'skills.import_too_large', tokens: 0 }] };
  assert.deepEqual(collectionBody(pv, []), { error: 'tab.chat.studio.sk.col.err_none' });
  const b = collectionBody(pv, ['a/SKILL.md', 'c/SKILL.md']);
  assert.deepEqual(b, { url: pv.url, commit: pv.commit, folder: 'skills', kind: 'skills',
    items: [{ path: 'a/SKILL.md', sha256: 'x' }], enabled: true });
  assert.equal(collectionBody(pv, ['b/SKILL.md'], { mode: 'on_request' }).mode, 'on_request');
  assert.equal(collectionBody(pv, ['b/SKILL.md'], { mode: 'boh' }).mode, undefined);
  const sh = collectionBody(pv, ['b/SKILL.md'], { shared: true, defaultOn: true });
  assert.equal(sh.shared, true); assert.equal(sh.default_on, true);
  assert.equal(tickedTokens(pv, ['a/SKILL.md', 'b/SKILL.md']), 15);
});

test('collection body carries the language; agent needs', () => {
  const pv = { url: 'https://hub.example/index.json', kind: 'hub', skills: [{ path: 'focus', sha256: 'x' }] };
  assert.equal(collectionBody(pv, ['focus'], { lang: 'it' }).lang, 'it');
  assert.equal(collectionBody(pv, ['focus']).lang, undefined);
  assert.deepEqual(agentNeeds({ requires: {} }).map(x => x.key), ['ready']);
  const n = agentNeeds({ missing_tools: ['x'], requires: { tool_servers: [{ slug: 't' }], connectors: ['mealie'], device: true } });
  assert.deepEqual(n.map(x => x.key), ['tools', 'servers', 'connectors', 'device']);
  assert.equal(n[0].vars.tools, 'x');
});

test('target (§42.11): which side a skill reaches; the form sends a valid one only', () => {
  assert.deepEqual(TARGETS, ['chat', 'code', 'both']);
  assert.equal(reaches({ target: 'code' }, 'chat'), false);
  assert.equal(reaches({ target: 'code' }, 'code'), true);
  assert.equal(reaches({ target: 'both' }, 'chat'), true);
  assert.equal(reaches({}, 'code'), true);                       // old server: both
  assert.equal(reaches({ target: 'chat' }, ''), true);
  assert.equal(skillBody({ name: 'p', body: 'b', target: 'code' }).target, 'code');
  assert.equal(skillBody({ name: 'p', body: 'b', target: 'x' }).target, undefined);
});
