// Spaces in the dashboard (SPEC §56): switcher rules, the header, the chat in
// a work space, Sistema → Spazi. Pure modules + the transport with a stubbed
// fetch; no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as SS from '../js/space-state.js';
import * as SC from '../js/chat/space-chat.js';
import * as M from '../js/tabs/spazi-model.js';

const WS = 'ws_01JAAAAAAAAAAAAAAAAAAAAAAA';
const WS2 = 'ws_01JBBBBBBBBBBBBBBBBBBBBBBB';
const P = { id: 'personal:alice', kind: 'personal', name: 'Personale', scope_id: 'alice' };
const W = { id: WS, kind: 'work', name: 'Lavoro', role: 'owner', scope_id: 'w-7k2m9q4z', color: '#f5b76c' };
const on = (...spaces) => ({ enabled: true, spaces, default_space: 'personal:alice' });

test('switcher only with spaces on and two or more spaces', () => {
  assert.equal(SS.switcherVisible(null), false);
  assert.equal(SS.switcherVisible({ enabled: false, spaces: [P, W] }), false);   // flag off
  assert.equal(SS.switcherVisible(on(P)), false);                               // one space
  assert.equal(SS.switcherVisible(on(P, W)), true);
});

test('hasWorkSpaces: true only with spaces on and at least one work space', () => {
  SS.setSpaces(null, null);
  assert.equal(SS.hasWorkSpaces(), false);
  SS.setSpaces(on(P), null);
  assert.equal(SS.hasWorkSpaces(), false);
  SS.setSpaces(on(P, W), null);
  assert.equal(SS.hasWorkSpaces(), true);
  SS.setSpaces({ enabled: false, spaces: [P, W] }, null);
  assert.equal(SS.hasWorkSpaces(), false);
});

test('the active space: stored, deep link, and never one the person lacks', () => {
  assert.equal(SS.pickActive(on(P, W), WS, ''), W);
  assert.equal(SS.pickActive(on(P, W), WS2, ''), null);                 // gone → Personal
  assert.equal(SS.pickActive(on(P, W), '', WS), W);                     // ?space= wins
  assert.equal(SS.pickActive(on(P, W), WS, 'personal:alice'), null);    // a link back to Personal
  assert.equal(SS.pickActive({ enabled: false, spaces: [P, W] }, WS, WS), null);
  assert.equal(SS.linkRefused(on(P, W), WS2), true);
  assert.equal(SS.linkRefused(on(P, W), WS), false);
  assert.equal(SS.linkRefused(on(P, W), 'javascript:alert(1)'), false);  // not a space id: ignored
  assert.equal(SS.pickActive(on(P, W), '', 'ws_<script>'), null);
});

test('X-Brain-Space only in a work space, never while a personal tab suspends it', () => {
  SS.setSpaces(on(P, W), null);
  assert.deepEqual(SS.spaceHeaders(), {});
  assert.equal(SS.helloSpaceId(), '');
  SS.setSpaces(on(P, W), W);
  assert.deepEqual(SS.spaceHeaders(), { 'X-Brain-Space': WS });
  assert.equal(SS.helloSpaceId(), WS);
  assert.equal(SS.workScope(), 'w-7k2m9q4z');
  SS.suspendSpace(true);                        // Sistema: install and personal settings
  assert.deepEqual(SS.spaceHeaders(), {});
  assert.deepEqual(SS.spaceHeaders({ always: true }), { 'X-Brain-Space': WS });   // the dock
  assert.equal(SS.helloSpaceId(), '');
  SS.suspendSpace(false);
  // flag turned off on the server: nothing is sent any more
  SS.setSpaces({ enabled: false, spaces: [P] }, SS.pickActive({ enabled: false, spaces: [P] }, WS, ''));
  assert.deepEqual(SS.spaceHeaders(), {});
  assert.equal(SS.workSpace(), null);
});

test('a space colour reaches a style only as #rrggbb', () => {
  assert.equal(SS.safeColor('#a1B2c3'), '#a1B2c3');
  for (const bad of ['red', '#fff', 'url(x)', '#a1b2c3;x:y', null]) assert.equal(SS.safeColor(bad), '');
});

test('the transport adds the header to brain-assist calls only in a work space', async () => {
  const seen = [];
  globalThis.location = { protocol: 'https:', host: 'brain.example' };
  globalThis.fetch = async (url, opts) => {
    seen.push({ url, headers: opts.headers || {} });
    return new Response('{"ok":true}', { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const { assist } = await import('../js/chat/client.js');
  SS.setSpaces(on(P, W), null);
  await assist('/v1/history/conversations');
  assert.equal(seen.at(-1).headers['X-Brain-Space'], undefined);
  SS.setSpaces(on(P, W), W);
  await assist('/v1/history/conversations', { body: { project_id: 'f1' } });
  assert.equal(seen.at(-1).headers['X-Brain-Space'], WS);
  assert.equal(seen.at(-1).headers['Content-Type'], 'application/json');
  await assist('/v1/agenda/prefs', { space: false });
  assert.equal(seen.at(-1).headers['X-Brain-Space'], undefined);
  SS.setSpaces(on(P, W), null);
});

test('new work chat: the projects, the folder already made, the last one used', () => {
  const projects = [{ id: 'pr_b', name: 'Beta' }, { id: 'pr_a', name: 'Acme Care' },
    { id: 'pr_x', name: 'Old', status: 'archived' }];
  const folders = [{ id: 'f1', brain_project_id: 'pr_a' }, { id: 'f2' }];
  const c = SC.projectChoices(projects, folders);
  assert.deepEqual(c.map(x => [x.id, x.folderId]), [['pr_a', 'f1'], ['pr_b', null]]);
  assert.equal(SC.preselect(c, 'pr_b'), 'pr_b');
  assert.equal(SC.preselect(c, 'pr_gone'), 'pr_a');
  assert.equal(SC.preselect([], 'pr_b'), '');
  assert.equal(SC.lastProjectKey(WS), `sb-chat-lastproj:${WS}`);
});

test('spaceLabelsShown: true only with 2+ distinct ws_ space_ids', () => {
  // Single workspace
  assert.equal(SC.spaceLabelsShown([{ space_id: WS }]), false);
  // Two workspaces
  assert.equal(SC.spaceLabelsShown([{ space_id: WS }, { space_id: WS2 }]), true);
  // Same workspace twice (counts as one)
  assert.equal(SC.spaceLabelsShown([{ space_id: WS }, { space_id: WS }]), false);
  // Non-ws_ space_id ignored (personal)
  assert.equal(SC.spaceLabelsShown([{ space_id: 'personal:alice' }]), false);
  // Mixed: one personal, two workspaces
  assert.equal(SC.spaceLabelsShown([{ space_id: 'personal:alice' }, { space_id: WS }, { space_id: WS2 }]), true);
  // No space_id
  assert.equal(SC.spaceLabelsShown([{ id: 'f1' }]), false);
  // Null input
  assert.equal(SC.spaceLabelsShown(null), false);
  // Empty array
  assert.equal(SC.spaceLabelsShown([]), false);
});

test('spaceLabel: with showSpace=false returns only project name', () => {
  assert.equal(SC.spaceLabel('Lavoro', 'Acme Care', true), 'Lavoro · Acme Care');
  assert.equal(SC.spaceLabel('Lavoro', 'Acme Care', false), 'Acme Care');
  assert.equal(SC.spaceLabel('Lavoro', '', false), '');
  assert.equal(SC.spaceLabel('Lavoro', '', true), 'Lavoro');
  // Default is showSpace=true
  assert.equal(SC.spaceLabel('Lavoro', 'Acme Care'), 'Lavoro · Acme Care');
});

test('visibility is sent for work chats only', () => {
  assert.deepEqual(SC.withVisibility({ project_id: 'f1' }, true, 'private'), { project_id: 'f1', visibility: 'private' });
  assert.deepEqual(SC.withVisibility({ project_id: 'f1' }, false, 'private'), { project_id: 'f1' });
  assert.deepEqual(SC.withVisibility({}, true, ''), {});
  assert.deepEqual(SC.withVisibility({}, true, 'everyone'), {});
});

test('Recenti: the project label and the needs_project hint, nothing on personal rows', () => {
  assert.equal(SC.convSpaceMeta({ id: 'c1', title: 'x' }), null);
  assert.deepEqual(SC.convSpaceMeta({ space_id: WS, project: { name: 'Acme Care' }, visibility: 'project', can_manage: true }),
    { project: 'Acme Care', needsProject: false, private: false, canManage: true });
  assert.deepEqual(SC.convSpaceMeta({ space_id: WS, needs_project: true, visibility: 'private' }),
    { project: '', needsProject: true, private: true, canManage: false });
  assert.equal(SC.spaceLabel('Lavoro', 'Acme Care'), 'Lavoro · Acme Care');
  assert.equal(SC.spaceLabel('Lavoro', ''), 'Lavoro');
});

test('Spazi: roles an owner and an admin may give', () => {
  assert.deepEqual(M.roleOptions({ kind: 'work', role: 'owner' }), ['owner', 'admin', 'member']);
  assert.deepEqual(M.roleOptions({ kind: 'work', role: 'admin' }), ['admin', 'member']);
  assert.deepEqual(M.roleOptions({ kind: 'work', role: 'member' }), []);
  assert.deepEqual(M.roleOptions({ kind: 'personal', role: 'owner' }), []);
  assert.equal(M.canManage({ kind: 'work', role: 'member' }), false);
});

test('Spazi: invitations', () => {
  const b = M.inviteBody({ userId: ' bob ', role: 'member', scope: 'selected', projects: ['pr_a', 'pr_a'], code: true });
  assert.deepEqual(b, { user_id: 'bob', role: 'member', project_scope: 'selected', projects: ['pr_a'], code: true });
  assert.equal(M.inviteValid(b), true);
  assert.equal(M.inviteValid(M.inviteBody({ userId: 'bob', scope: 'selected', projects: [] })), false);
  // owners/admins have ERI Code by role; a guest role is not offered (Phase 4)
  assert.deepEqual(M.inviteBody({ userId: 'bob', role: 'admin', scope: 'all', code: true }),
    { user_id: 'bob', role: 'admin', project_scope: 'all' });
  assert.equal(M.inviteBody({ userId: 'bob', role: 'guest' }).role, 'member');
});

test('Spazi: a member PATCH carries only what changed', () => {
  const before = { user_id: 'bob', role: 'member', project_scope: 'selected', projects: { pr_a: 'member' }, code: false };
  assert.deepEqual(M.memberPatch(before, { role: 'member', scope: 'selected', projects: ['pr_a'], code: false }), {});
  assert.deepEqual(M.memberPatch(before, { role: 'member', scope: 'selected', projects: ['pr_a', 'pr_b'], code: true }),
    { projects: ['pr_a', 'pr_b'], code: true });
  assert.deepEqual(M.memberPatch(before, { role: 'admin', scope: 'all', projects: [], code: false }),
    { role: 'admin', project_scope: 'all' });
  assert.deepEqual(M.memberPatch({ role: 'member', project_scope: 'all' }, { role: 'member', scope: 'selected', projects: ['pr_a'] }),
    { project_scope: 'selected', projects: ['pr_a'] });
});

test('Spazi: only connections the space does not use yet can be linked', () => {
  const own = [{ id: 'a1', provider: 'github', login: 'alice', web_url: 'https://github.example' },
    { id: 'b2', provider: 'forgejo', login: 'alice', web_url: 'https://forge.example' }];
  const linked = [{ id: 'l1', provider: 'github', login: 'alice', web_url: 'https://github.example', linked: true }];
  assert.deepEqual(M.linkable(own, linked).map(c => c.id), ['b2']);
  assert.equal(M.cleanName('  Lavoro   Acme  '), 'Lavoro Acme');
  assert.equal(M.cleanName('   '), '');
});

test('nginx lets the dashboard link a forge connection to a work space, nothing more', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  const C = 'a'.repeat(32);
  for (const ok of [`/assist/v1/code/connections/${C}/spaces`, `/assist/v1/code/connections/${C}/spaces/${WS}`,
    '/assist/v1/agenda/prefs', '/assist/v1/skills/settings']) assert.ok(re.test(ok), ok);
  for (const no of [`/assist/v1/code/connections/${C}/spaces/personal:alice`, `/assist/v1/code/connections/${C}/spaces/x/y`,
    '/assist/v1/app/spaces']) assert.ok(!re.test(no), no);
});

test('the shell carries the switcher, hidden until the server says otherwise', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  // Desktop: the segmented control and the «LAVORO» pill; mobile: the space
  // pill of the header (redesign 2026-10).
  for (const id of ['space-switch', 'mh-space', 'space-badge'])
    assert.match(html, new RegExp(`id="${id}"[^>]*hidden`), id);
});

test('nginx: a location regex with { or } is quoted, or nginx refuses the whole config', () => {
  // An unquoted `{` ends the regex: `(/ws_[…]{26})?` made the dashboard's
  // nginx crash-loop at start ("pcre2_compile() failed: missing closing parenthesis").
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  for (const line of conf.split('\n')) {
    const m = line.match(/^\s*location\s+~\*?\s+(.*)\{\s*$/);
    if (!m) continue;
    const rx = m[1].trim();
    if (/[{}]/.test(rx)) assert.ok(/^".*"$/.test(rx) || /^'.*'$/.test(rx), `unquoted: ${rx.slice(0, 60)}`);
  }
});

test('nginx: Lavoro reaches the hub, tracker, attachments and policy of a work space, and nothing else of /v1/app', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  const P = 'pr_01JPAAAAAAAAAAAAAAAAAAAAAA';
  const A = 'ta_01JTAAAAAAAAAAAAAAAAAAAAAA';
  for (const ok of [`/app/spaces/${WS}/projects/${P}/hub`, `/app/spaces/${WS}/projects/${P}/code`,
    `/app/spaces/${WS}/projects/${P}/links/check`, `/app/spaces/${WS}/projects/${P}/tracker`,
    `/app/spaces/${WS}/projects/${P}/tracker/preview`, `/app/spaces/${WS}/projects/${P}/tracker/import`,
    `/app/spaces/${WS}/projects/${P}/tracker/webhook`, `/app/spaces/${WS}/projects/${P}/tracker/webhook/test`,
    `/app/spaces/${WS}/tickets/ACME-12/attachments`, `/app/spaces/${WS}/tickets/tk_01JTAAAAAAAAAAAAAAAAAAAAAA/attachments`,
    `/app/spaces/${WS}/attachments/${A}`, `/app/spaces/${WS}/agent-policy`,
    `/app/spaces/${WS}/projects/${P}/forks`, `/app/spaces/${WS}/projects/${P}/forks/cleanup`,
    "/code/forks", "/code/forks/cleanup", "/code/forks/graph", "/code/forks/commit",
    `/app/spaces/${WS}/projects/${P}/forks/graph`, `/app/spaces/${WS}/projects/${P}/forks/commit`,
    `/app/spaces/${WS}/projects/${P}/architecture`, `/app/spaces/${WS}/projects/${P}/architecture/render`])
    assert.ok(re.test('/assist/v1' + ok), ok);
  for (const no of ['/app/spaces', `/app/spaces/${WS}`, `/app/spaces/${WS}/members`, `/app/spaces/${WS}/sync/identities`,
    `/app/spaces/${WS}/sync/held`, `/app/spaces/personal:alice/projects/${P}/hub`, `/app/spaces/${WS}/projects/${P}/hub/x`,
    `/app/spaces/${WS}/projects/../hub`, `/app/spaces/${WS}/attachments/../../x`, `/app/spaces/${WS}/tickets/a/b/attachments`,
    '/app/approvals', '/internal/x', `/app/spaces/${WS}/projects/${P}/forks/x`, "/code/forks/../x",
    `/app/spaces/${WS}/projects/${P}/architecture/x`, `/app/spaces/${WS}/projects/${P}/architecture/render/x`])
    assert.ok(!re.test('/assist/v1' + no), no);
});
