// SPDX-License-Identifier: AGPL-3.0-only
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
  SS.setSpaces(null);
  assert.equal(SS.hasWorkSpaces(), false);
  SS.setSpaces(on(P));
  assert.equal(SS.hasWorkSpaces(), false);
  SS.setSpaces(on(P, W));
  assert.equal(SS.hasWorkSpaces(), true);
  SS.setSpaces({ enabled: false, spaces: [P, W] });
  assert.equal(SS.hasWorkSpaces(), false);
});

test('a deep link names a space the person has; it never makes one active', () => {
  assert.equal(SS.linkSpace(on(P, W), WS), W);
  assert.equal(SS.linkSpace(on(P, W), WS2), null);                    // not theirs
  assert.equal(SS.linkSpace(on(P, W), 'personal:alice'), null);       // only work spaces
  assert.equal(SS.linkSpace({ enabled: false, spaces: [P, W] }, WS), null);
  assert.equal(SS.linkRefused(on(P, W), WS2), true);
  assert.equal(SS.linkRefused(on(P, W), WS), false);
  assert.equal(SS.linkRefused(on(P, W), 'javascript:alert(1)'), false);  // not a space id: ignored
  assert.equal(SS.linkSpace(on(P, W), 'ws_<script>'), null);
  // the former active-space API is gone
  for (const gone of ['workSpace', 'spaceHeaders', 'helloSpaceId', 'workScope', 'suspendSpace', 'pickActive', 'readStored'])
    assert.equal(SS[gone], undefined, gone);
});

/** A localStorage stand-in; `fail` makes every access throw (private mode). */
function fakeStorage({ fail = false } = {}) {
  const m = new Map();
  const guard = fn => (...a) => { if (fail) throw new Error('blocked'); return fn(...a); };
  return { map: m, getItem: guard(k => (m.has(k) ? m.get(k) : null)), setItem: guard((k, v) => m.set(k, String(v))),
    removeItem: guard(k => m.delete(k)) };
}

test('«Modalità Lavoro»: per device, else the work_mode preference, never without a work space', () => {
  // the device's choice wins; no choice → the person's preference
  assert.equal(SS.lensOn(null, true, true), true);
  assert.equal(SS.lensOn(null, false, true), false);
  assert.equal(SS.lensOn(undefined, undefined, true), false);       // default off
  assert.equal(SS.lensOn(false, true, true), false);
  assert.equal(SS.lensOn(true, false, true), true);
  assert.equal(SS.lensOn(true, true, false), false);                // no work space: never
  const st = fakeStorage();
  globalThis.localStorage = st;
  assert.equal(SS.readLens(), null);
  SS.setSpaces(on(P, W));
  SS.setLens(true);                                                 // this visit only
  assert.equal(SS.workMode(), true);
  assert.equal(st.map.size, 0);
  SS.setLens(false, { remember: true });
  assert.equal(st.map.get('sb-work-mode'), '0');
  assert.equal(SS.readLens(), false);
  SS.setLens(true, { remember: true });
  assert.equal(SS.readLens(), true);
  // nothing remembers a space
  assert.ok(![...st.map.keys()].includes('sb-space'));
  // spaces turned off on the server: no lens
  SS.setSpaces({ enabled: false, spaces: [P, W] });
  assert.equal(SS.workMode(), false);
  // private mode: every access throws, nothing breaks
  globalThis.localStorage = fakeStorage({ fail: true });
  assert.equal(SS.readLens(), null);
  assert.doesNotThrow(() => SS.setLens(true, { remember: true }));
  SS.setLens(false);
  delete globalThis.localStorage;
});

test('X-Brain-Space comes from what a request is about, never from a remembered space', () => {
  SS.setSpaces(on(P, W));
  SS.setLens(true);
  // the archive a request names: user_id in its query or body
  assert.equal(SS.requestArchive('/v1/memories/?user_id=w-7k2m9q4z&x=1'), 'w-7k2m9q4z');
  assert.equal(SS.requestArchive('/v1/memories/search/', { user_id: 'alice' }), 'alice');
  assert.equal(SS.requestArchive('/v1/health/services'), '');
  // a work space's archive → its space; the person's own → nothing
  assert.deepEqual(SS.scopeHeaders('w-7k2m9q4z'), { 'X-Brain-Space': WS });
  assert.deepEqual(SS.scopeHeaders('alice'), {});
  assert.deepEqual(SS.scopeHeaders(''), {});
  assert.deepEqual(SS.spaceHeader(WS), { 'X-Brain-Space': WS });
  assert.deepEqual(SS.spaceHeader('personal:alice'), {});
  assert.deepEqual(SS.spaceHeader('ws_<script>'), {});
  // spaces off on the server: no work scope is known any more
  SS.setSpaces({ enabled: false, spaces: [P, W] });
  assert.deepEqual(SS.scopeHeaders('w-7k2m9q4z'), {});
  SS.setLens(false);
  // api() takes its header only from the request (no global one)
  const apiSrc = readFileSync(new URL('../js/api.js', import.meta.url), 'utf8');
  assert.match(apiSrc, /scopeHeaders\(archive \|\| requestArchive\(path, body\)\)/);
  assert.doesNotMatch(apiSrc, /spaceHeaders|workSpace/);
});


test('a space colour reaches a style only as #rrggbb', () => {
  assert.equal(SS.safeColor('#a1B2c3'), '#a1B2c3');
  for (const bad of ['red', '#fff', 'url(x)', '#a1b2c3;x:y', null]) assert.equal(SS.safeColor(bad), '');
});

test('the transport sends a space only when the call names one', async () => {
  const seen = [];
  globalThis.location = { protocol: 'https:', host: 'brain.example' };
  globalThis.fetch = async (url, opts) => {
    seen.push({ url, headers: opts.headers || {} });
    return new Response('{"ok":true}', { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const { assist, ChatSocket } = await import('../js/chat/client.js');
  SS.setSpaces(on(P, W));
  SS.setLens(true);                                   // the lens is the shell, not a header
  await assist('/v1/history/conversations');
  assert.equal(seen.at(-1).headers['X-Brain-Space'], undefined);
  await assist('/v1/history/conversations', { body: { project_id: 'f1' }, spaceId: WS });
  assert.equal(seen.at(-1).headers['X-Brain-Space'], WS);
  assert.equal(seen.at(-1).headers['Content-Type'], 'application/json');
  await assist('/v1/agenda/prefs', { space: false, spaceId: WS });   // personal wins
  assert.equal(seen.at(-1).headers['X-Brain-Space'], undefined);
  await assist('/v1/me', { spaceId: 'personal:alice' });
  assert.equal(seen.at(-1).headers['X-Brain-Space'], undefined);
  // the socket's hello: the space of the conversation on screen, or none
  assert.equal(new ChatSocket({ onMessage() {}, space: () => WS }).wantSpace(), WS);
  assert.equal(new ChatSocket({ onMessage() {}, space: () => 'ws_bad' }).wantSpace(), '');
  assert.equal(new ChatSocket({ onMessage() {} }).wantSpace(), '');
  SS.setLens(false);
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

test('lookingAt: the page\'s work space, else the lens\'s first, else personal; nothing stored', () => {
  const W2 = { id: WS2, kind: 'work', name: 'Beta', scope_id: 'w-beta' };
  const works = [W, W2];
  assert.equal(SS.lookingAt({ page: WS2, lens: false, works }), W2);       // the project / conversation on screen
  assert.equal(SS.lookingAt({ page: WS2, lens: true, works }), W2);
  assert.equal(SS.lookingAt({ page: '', lens: true, works }), W);          // lens: the first
  assert.equal(SS.lookingAt({ page: '', lens: true, works: [W2] }), W2);   // the only one
  assert.equal(SS.lookingAt({ page: '', lens: false, works }), null);      // personal
  assert.equal(SS.lookingAt({ page: 'ws_01JZZZZZZZZZZZZZZZZZZZZZZZ', lens: false, works }), null);  // not theirs
  assert.equal(SS.lookingAt({ page: WS, lens: true, works: [P] }), null);  // no work space
  assert.equal(SS.lookingAt(), null);
  // with the dashboard's state: the page says it, the shell clears it
  const st = new Map();
  globalThis.localStorage = { getItem: k => st.get(k) ?? null, setItem: (k, v) => st.set(k, v), removeItem: k => st.delete(k) };
  SS.setSpaces(on(P, W, W2));
  SS.setLens(false);
  assert.equal(SS.lookingAtNow(), null);
  SS.setPageSpace(WS2);
  assert.equal(SS.lookingAtNow(), W2);
  SS.setPageSpace('');
  SS.setLens(true);
  assert.equal(SS.lookingAtNow(), W);
  SS.setPageSpace('ws_<script>');
  assert.equal(SS.lookingAtNow(), W);
  SS.setLens(false);
  assert.equal(st.size, 0);
  delete globalThis.localStorage;
  // the dock, the voice chat and the palette follow it, with the work starters back
  for (const f of ['dock.js', 'voice-chat.js', 'search-palette.js'])
    assert.match(readFileSync(new URL(`../js/${f}`, import.meta.url), 'utf8'), /lookingAtNow\(\)/, f);
  const dock = readFileSync(new URL('../js/dock.js', import.meta.url), 'utf8');
  assert.match(dock, /lookingAtNow\(\) \? STARTERS_WORK : STARTERS/);
  assert.match(dock, /lookingAtNow\(\) \? t\('dock\.blurb_work'\)/);
});
