// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the ERI Skills helpers (SPEC §42): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { skillGroups, promptState, fitsAlways, skillBody, MODES, fold, matches, byCollection,
  collectionBody, tickedTokens, agentNeeds, reaches, TARGETS, splitLearned, learnedBadges, usageLine,
  undoConfirmKey, LEARN_WHY, folderScripts } from '../js/chat/skills.js';
import { readFileSync } from 'node:fs';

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

// ── procedural memory (SPEC §159) ───────────────────────────────────────────

test('learned procedures: own group, badges, usage line, undo text', () => {
  const g = splitLearned([{ id: 'a' }, { id: 'b', learned: { why: 'task' } }, null, { id: 'c' }]);
  assert.deepEqual(g.learned.map(s => s.id), ['b']);
  assert.deepEqual(g.others.map(s => s.id), ['a', 'c']);
  assert.deepEqual(learnedBadges({ id: 'x' }), []);
  const b = learnedBadges({ learned: { why: 'correction', new: true }, stale: 'contested' });
  assert.deepEqual(b.map(x => x.key), ['tab.chat.studio.sk.learn.why.correction', 'tab.chat.studio.sk.learn.new',
    'tab.chat.studio.sk.learn.contested']);
  assert.equal(learnedBadges({ learned: { why: 'weird' }, stale: 'unused' })[0].key, 'tab.chat.studio.sk.learn.why.task');
  assert.equal(learnedBadges({ learned: { why: 'task' }, stale: 'unused' })[1].tone, 'warn');
  assert.equal(learnedBadges({ learned: { why: 'task', state: 'proven' } })[1].key, 'tab.chat.studio.sk.learn.proven');
  assert.equal(learnedBadges({ learned: { why: 'task', state: 'learning' } }).length, 1);
  assert.ok(LEARN_WHY.includes('diagnosis') && LEARN_WHY.includes('import'));
  assert.equal(usageLine({ usage: { uses: 0 } }).key, 'tab.chat.studio.sk.learn.never_used');
  const u = usageLine({ usage: { uses: 3, last_used_at: 1767225600 } });
  assert.deepEqual(u, { key: 'tab.chat.studio.sk.learn.used', vars: { n: 3, date: '2026-01-01' } });
  assert.equal(undoConfirmKey({ learned: { undo: true, versions: 1 } }), 'tab.chat.studio.sk.learn.undo_confirm_delete');
  assert.equal(undoConfirmKey({ learned: { undo: true, versions: 3 } }), 'tab.chat.studio.sk.learn.undo_confirm');
  assert.equal(promptState({ enabled: true, mode: 'on_request', in_prompt: 'tomorrow' }).key, 'tomorrow');
});

test('nginx forwards the versions, undo, revert and export routes, nothing more', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.split('\n').find(l => l.includes('location ~ "^/assist/v1/(chat/completions'));
  const rx = new RegExp(loc.match(/"(\^[^"]+)"/)[1]);
  for (const p of ['skills/export', 'skills/ab-12/versions', 'skills/ab-12/versions/3', 'skills/ab-12/undo',
    'skills/ab-12/revert', 'skills/settings']) assert.ok(rx.test(`/assist/v1/${p}`), p);
  for (const p of ['skills/learned/candidates', 'skills/ab/versions/x', 'skills/ab/undo/x'])
    assert.ok(!rx.test(`/assist/v1/${p}`), p);
});

test('bundled files (§184): sizes, summary, reasons, reviewed digest', async () => {
  const { fmtBytes, filesSummary, fileReason, reviewedFiles } = await import('../js/chat/skills.js');
  assert.equal(fmtBytes(512), '512 B');
  assert.equal(fmtBytes(14 * 1024), '14 KB');
  assert.equal(fmtBytes(1.25 * 1024 * 1024), '1.3 MB');
  assert.deepEqual(filesSummary([{ path: 'a.md', bytes: 10 }, { path: 'b.json', bytes: 5 }]), { n: 2, bytes: 15 });
  assert.deepEqual(filesSummary(null), { n: 0, bytes: 0 });
  assert.equal(fileReason('symlink'), 'symlink');
  assert.equal(fileReason('too_large'), 'big');
  assert.equal(fileReason('weird'), 'other');
  assert.equal(reviewedFiles({ files_sha256: 'ab', notes: ['files_bundled'] }), 'ab');
  assert.equal(reviewedFiles({ files_sha256: null, notes: [] }), '');
  assert.equal(reviewedFiles({ files_sha256: null, notes: ['files_unavailable'] }), null);
  assert.equal(reviewedFiles(null), null);
});

test('bundled files (§184): every reason and note has an it/en string', async () => {
  const { FILE_REASONS } = await import('../js/chat/skills.js');
  for (const l of ['it', 'en']) {
    const sk = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url))).tab.chat.studio.sk;
    for (const r of [...Object.values(FILE_REASONS), 'other']) assert.ok(sk.files.reason[r], `${l}: files.reason.${r}`);
    for (const k of ['note_files', 'note_files_skipped', 'note_files_unavailable']) assert.ok(sk.imp[k], `${l}: imp.${k}`);
    for (const k of ['title', 'summary', 'hint', 'skipped_title', 'open', 'loading']) assert.ok(sk.files[k], `${l}: files.${k}`);
  }
});

test('folder skills (§184): the reviewed digest goes with the install, scripts only when that skill was confirmed', () => {
  const folder = { count: 91, bytes: 3_800_000, has_scripts: true, scripts: ['scripts/search.py', 'scripts/core.py'],
    files_sha256: 'dig1', refused: [], error: null };
  const pv = { url: 'https://hub.example/index.json', kind: 'hub', skills: [
    { path: 'ui-ux-pro-max', sha256: 'x', folder, notes: ['contains_scripts'] },
    { path: 'plain', sha256: 'y', folder: { count: 2, bytes: 10, has_scripts: false, scripts: [], files_sha256: 'dig2', error: null } },
    { path: 'broken', sha256: 'z', folder: { count: 0, has_scripts: true, files_sha256: null, error: 'skills.hub_files' } },
    { path: 'text', sha256: 'w' }] };
  const all = ['ui-ux-pro-max', 'plain', 'broken', 'text'];
  const off = collectionBody(pv, all).items;
  assert.deepEqual(off[0], { path: 'ui-ux-pro-max', sha256: 'x', files_sha256: 'dig1' });   // no yes: scripts stay off
  assert.deepEqual(off[1], { path: 'plain', sha256: 'y', files_sha256: 'dig2' });
  assert.deepEqual(off[2], { path: 'broken', sha256: 'z' });                                 // no usable digest: text only
  assert.deepEqual(off[3], { path: 'text', sha256: 'w' });
  const on = collectionBody(pv, all, { scripts: ['ui-ux-pro-max', 'plain', 'broken'] }).items;
  assert.equal(on[0].scripts_ok, true);
  assert.equal(on[1].scripts_ok, undefined);                                                 // nothing to confirm there
  assert.equal(on[2].scripts_ok, undefined);
  assert.deepEqual(folderScripts(pv.skills[0]), { n: 2, names: ['scripts/search.py', 'scripts/core.py'] });
  assert.deepEqual(folderScripts(pv.skills[1]), { n: 0, names: [] });
  assert.deepEqual(folderScripts(null), { n: 0, names: [] });
});

test('the scripts texts exist in both languages with the same placeholders', () => {
  for (const lang of ['en', 'it']) {
    const sk = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')).tab.chat.studio.sk;
    for (const k of ['title', 'warn', 'allow_install', 'allow', 'where', 'state_on', 'state_off', 'confirm', 'on', 'off']) {
      assert.ok(sk.scripts[k], `${lang} scripts.${k}`);
    }
    assert.ok(sk.col.note.contains_scripts);
    assert.match(sk.scripts.warn, /\{n\}.*\{names\}/);
  }
});
