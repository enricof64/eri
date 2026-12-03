// SPDX-License-Identifier: AGPL-3.0-only
// Lavoro on the web: the shell of a work space and the pure rules of
// js/work/model.js (SPEC §58–§71). No DOM, no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

import * as SM from '../js/shell-model.js';
import * as M from '../js/work/model.js';

const PROJECT_SECTIONS = ['progetti', 'ticket', 'lavagna-agente', 'lavoro', 'altro'];

test('SPEC §834: no work mode — a person with a project space gets one normal «Progetti» group with every project section', () => {
  const groups = SM.navGroups(true);
  assert.equal(groups[0].group, 'progetti');
  assert.deepEqual(groups[0].items.map(x => x.id), PROJECT_SECTIONS);
  for (const x of groups[0].items) assert.equal(x.space, true, x.id);
  // the personal navigation is intact after it, once each
  const ids = groups.flatMap(g => g.items.map(x => x.id));
  for (const x of SM.TABS) assert.ok(ids.includes(x.id), x.id);
  assert.equal(new Set(ids).size, ids.length);
  // nothing of the retired lens is left in the model
  for (const name of ['WORK_NAV', 'BOTTOM_WORK']) assert.equal(SM[name], undefined, name);
  // no project space: nothing changes
  assert.deepEqual(SM.navGroups(false), SM.NAV);
  assert.deepEqual(SM.bottomItems(false).map(x => x.id || x.action), ['oggi', 'cerca', 'eri', 'memorie', 'more']);
});

test('no section is redirected away; project sections need a project space; landing is always Oggi', () => {
  // every personal section, with or without work spaces
  for (const id of ['oggi', 'calendario', 'task', 'crm', 'finanza', 'salute', 'grafo', 'wiki', 'sistema'])
    for (const hw of [false, true]) assert.equal(SM.tabAllowed(id, hw), true, id);
  assert.equal(SM.tabAllowed('nope', true), false);
  for (const id of PROJECT_SECTIONS) {
    assert.equal(SM.tabAllowed(id, true), true, id);
    // the agent board keeps its address (a board link) whatever the person has
    assert.equal(SM.tabAllowed(id, false), id === 'lavagna-agente', id);
  }
  assert.equal(SM.landing(), 'oggi');
  // ERI (mobile) everywhere
  assert.equal(SM.tabAllowed('eri', true), true);
  assert.equal(SM.tabAllowed('eri', false), true);
});

test('the personal shell does not change when there is no project space', () => {
  const personal = SM.navGroups(false).flatMap(g => g.items.map(x => x.id));
  for (const id of PROJECT_SECTIONS) assert.ok(!personal.includes(id), id);
  assert.deepEqual(SM.bottomItems(false).map(x => x.id || x.action), ['oggi', 'cerca', 'eri', 'memorie', 'more']);
  assert.ok(SM.sheetItems(false).every(x => x.id && !x.section && !x.action));
});

test('every feature that lived only in the Work lens is reachable from the normal shell (sidebar, bar or sheet)', () => {
  // desktop: the sidebar group lists the sections that hold them
  const sidebar = SM.navGroups(true).flatMap(g => g.items.map(x => x.id));
  for (const id of PROJECT_SECTIONS) assert.ok(sidebar.includes(id), `sidebar: ${id}`);
  // mobile: Progetti is in the bar; the sheet has the rest and every administration section
  const bar = SM.bottomItems(true).map(x => x.id).filter(Boolean);
  assert.ok(bar.includes('progetti'));
  const sheet = SM.sheetItems(true);
  const reachable = new Set([...bar, ...sheet.map(x => x.id)]);
  for (const id of PROJECT_SECTIONS) assert.ok(reachable.has(id), `mobile: ${id}`);
  assert.deepEqual(sheet.filter(x => x.section).map(x => x.section),
    ['members', 'forges', 'accounts', 'folders', 'agents', 'settings']);
  assert.ok(sheet.filter(x => x.section).every(x => x.id === 'altro'), 'tiles open the administration page');
  // every personal section stays reachable too, once
  const tabs = sheet.filter(x => !x.section).map(x => x.id);
  for (const x of SM.TABS) assert.ok(tabs.includes(x.id) || bar.includes(x.id), x.id);
  assert.equal(new Set(tabs).size, tabs.length);
  // no toggle, no «Tutte le sezioni»
  assert.ok(!sheet.some(x => x.action));
  // the page that holds the administration sections knows each of them
  for (const x of SM.WORK_MORE) assert.ok(readFileSync(new URL('../js/tabs/altro.js', import.meta.url), 'utf8').includes(`${x.section}`), x.section);
});

test('old links and stored state degrade gracefully (no stranded person)', () => {
  // an old `sb-tab` of a project section without a project space lands on Oggi, not on a dead page
  for (const id of PROJECT_SECTIONS.filter(x => x !== 'lavagna-agente')) {
    const id2 = SM.tabAllowed(SM.ALIASES[id] || id, false) ? id : SM.landing();
    assert.equal(id2, 'oggi', id);
  }
  // with one, the same section is simply shown (the saved tab is not rewritten)
  for (const id of PROJECT_SECTIONS) assert.equal(SM.tabAllowed(id, true), true, id);
  // the stored «Work mode on» of a device is dropped at boot, and nothing in the code reads it back
  const app = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
  assert.match(app, /SS\.clearLegacyLens\(\)/);
  for (const f of ['app.js', 'spaces.js', 'chat-page.js', 'shell-model.js', 'dock.js', 'search-palette.js']) {
    const src = readFileSync(new URL(`../js/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /readLens|lensOn\(|setLens|workMode\(|toggleWorkMode|data-action="work-mode"/, f);
  }
  // the person's old `work_mode` preference is not read by the web
  assert.doesNotMatch(app, /\.workMode\b/);
});

test('due dates: overdue, today, tomorrow, this week, later', () => {
  assert.equal(M.dueInfo(null, '2026-10-15'), null);
  assert.deepEqual(M.dueInfo('2026-10-13', '2026-10-15'), { key: 'overdue', tone: 'rose', days: 2 });
  assert.equal(M.dueInfo('2026-10-15', '2026-10-15').key, 'today');
  assert.equal(M.dueInfo('2026-10-16T00:00:00Z', '2026-10-15').key, 'tomorrow');
  assert.equal(M.dueInfo('2026-10-19', '2026-10-15').key, 'soon');
  assert.equal(M.dueInfo('2026-11-30', '2026-10-15').key, 'date');
});

test('«Assegnati a me»: due first, then priority, then latest activity; no duplicates', () => {
  const a = { id: 'a', due: '2026-10-20', priority: 'none', updated_at: '1' };
  const b = { id: 'b', due: '2026-10-16', priority: 'none', updated_at: '1' };
  const c = { id: 'c', due: null, priority: 'urgent', updated_at: '1' };
  const d = { id: 'd', due: null, priority: 'none', updated_at: '9' };
  assert.deepEqual(M.sortTickets([a, c, d, b]).map(x => x.id), ['b', 'a', 'c', 'd']);
  const work = { assigned: [a, c], due_soon: [a, b] };
  assert.deepEqual(M.myRows(work).map(x => x.id), ['b', 'a', 'c']);
  assert.deepEqual(M.myRows(null), []);
});

test('board: workflow order, open columns only unless asked, unknown status kept by category', () => {
  const tks = [{ id: '1', status: 'todo', status_category: 'unstarted' }, { id: '2', status: 'gone', status_category: 'started' },
    { id: '3', status: 'done', status_category: 'done' }];
  const cols = M.board(tks, null);
  assert.deepEqual(cols.map(c => c.id), ['backlog', 'todo', 'in_progress', 'in_review']);
  assert.deepEqual(cols.find(c => c.id === 'in_progress').items.map(x => x.id), ['2']);
  assert.equal(M.board(tks, null, { withClosed: true }).find(c => c.id === 'done').items.length, 1);
});

test('edit: only changed fields, always with the version read', () => {
  const before = { title: 'A', body: 'x', type: 'task', priority: 'none', assignee: null, due: '2026-10-20', labels: ['b', 'a'], version: 7 };
  assert.deepEqual(M.ticketPatch(before, { title: 'A', body: 'x', type: 'task', priority: 'none', assignee: '', due: '2026-10-20', labels: ['a', 'b'] }), {});
  assert.deepEqual(M.ticketPatch(before, { title: 'B', assignee: 'bob', due: '', labels: ['a'] }),
    { title: 'B', assignee: 'bob', due: null, labels: ['a'], version: 7 });
  assert.deepEqual(M.parseLabels(' iOS, paywall,ios ,, '), ['ios', 'paywall']);
});

test('ticket references safe for a path', () => {
  assert.ok(M.isTicketRef('ACME-12'));
  assert.ok(M.isTicketRef('tk_01JTAAAAAAAAAAAAAAAAAAAAAA'));
  for (const bad of ['', '12', '../x', 'ACME-12/comments', 'a b']) assert.ok(!M.isTicketRef(bad), bad);
});

test('repos: primary and mirrors (SPEC §52), labels from any URL form', () => {
  const p = { links: [
    { kind: 'repo', ref: 'https://github.com/acme/app.git', role: 'primary', meta: { provider: 'github' } },
    { kind: 'repo', ref: 'git@forge.example:acme/app.git', role: 'mirror' },
    { kind: 'tracker', ref: 'https://github.com/acme/app' }] };
  const r = M.repos(p);
  assert.equal(M.repoLabel(r.primary.ref), 'github.com/acme/app');
  assert.equal(M.repoLabel(r.mirrors[0].ref), 'forge.example/acme/app');
  assert.equal(M.trackers(p).length, 1);
  // a single unclassified repo counts as primary, a lone mirror never does
  assert.ok(M.repos({ links: [{ kind: 'repo', ref: 'https://github.com/a/b' }] }).primary);
  assert.equal(M.repos({ links: [{ kind: 'repo', ref: 'x', role: 'mirror' }] }).primary, null);
  assert.equal(M.repoLabel('https://user:tok@github.com/a/b'), 'github.com/a/b');
});

test('code: CI from the default branch, PRs to review exclude my own and drafts', () => {
  const forge = { repo: { default_branch: 'main' }, ci: [
    { branch: 'feat', status: 'completed', conclusion: 'failure' },
    { branch: 'main', status: 'completed', conclusion: 'success' }],
  pulls: [{ number: 1, author: 'Alice-GH' }, { number: 2, author: 'bob' }, { number: 3, author: 'carol', draft: true }] };
  assert.equal(M.ciState(forge).state, 'ok');
  assert.equal(M.ciState({ ci: [{ status: 'in_progress' }] }).state, 'running');
  assert.equal(M.ciState({ ci: [{ status: 'completed', conclusion: 'failure' }] }).tone, 'rose');
  assert.equal(M.ciState({}), null);
  const mine = M.loginsOf([{ login: 'alice-gh', user_id: 'alice' }, { login: 'bobby', user_id: 'bob' }], 'alice');
  assert.deepEqual(M.prsToReview(forge, mine).map(p => p.number), [2]);
});

test('tracker and webhook states (SPEC §68–§70)', () => {
  assert.equal(M.trackerState({ imported: true }, false).state, 'off');
  assert.equal(M.trackerState({ imported: true, paused_reason: 'no_connection' }, true).reason, 'no_connection');
  assert.equal(M.trackerState({ imported: false }, true).state, 'not_imported');
  assert.equal(M.trackerState({ imported: true }, true).state, 'syncing');
  assert.equal(M.webhookState({ enabled: false }).state, 'disabled');
  assert.equal(M.webhookState({ configured: false }).state, 'none');
  assert.equal(M.webhookState({ configured: true, installed: false }).state, 'manual');
  assert.equal(M.webhookState({ configured: true, installed: true, deliveries: 3 }).state, 'receiving');
});

test("the agents' policy body: known operations and values only (SPEC §66.3)", () => {
  const body = M.policyBody({ read: 'approve', create: 'deny', close: 'approve', edit_others: 'nope', max_writes_10m: '15', extra: 'allow' });
  assert.deepEqual(body, { create: 'deny', close: 'approve', max_writes_10m: 15 });
  assert.deepEqual(M.policyChoices('read'), ['allow', 'deny']);
  assert.equal(M.policyBody({ max_writes_10m: '-3' }).max_writes_10m, undefined);
});

test('folders (SPEC §62): normalised like the server, never the root or ..', () => {
  assert.equal(M.folderRef('nextcloud_folder', 'Lavoro\\Acme/ '), '/Lavoro/Acme');
  assert.equal(M.folderRef('note_folder', '/Lavoro//Acme/'), 'Lavoro/Acme');
  assert.equal(M.folderRef('note_folder', '../x'), '');
  assert.equal(M.folderRef('nextcloud_folder', '/'), '');
});

test('activity lines say what changed, never the text', () => {
  assert.deepEqual(M.eventLine({ kind: 'status', key: 'ACME-1', diff: { status: 'done' } }), { kind: 'status', key: 'ACME-1', value: 'done' });
  assert.equal(M.eventLine({ kind: 'field', key: 'A-1', diff: { assignee: 'bob' } }).kind, 'assign');
  assert.equal(M.eventLine({ kind: 'weird', key: 'A-1' }).kind, 'other');
  assert.equal(M.badge({ key: 'ACME' }), 'ACM');
  assert.equal(M.badge({ name: 'Sito vetrina' }), 'SV');
});

test('project colors: valid hex, lowercased, empty when missing or invalid', () => {
  assert.equal(M.projectColor({ color: '#FF5733' }), '#ff5733');
  assert.equal(M.projectColor({ color: '#ff5733' }), '#ff5733');
  assert.equal(M.projectColor({ color: null }), '');
  assert.equal(M.projectColor({ color: '' }), '');
  assert.equal(M.projectColor({ color: '#fff' }), '');
  assert.equal(M.projectColor({ color: '#FF57330' }), '');
  assert.equal(M.projectColor({ color: 'red' }), '');
  assert.equal(M.projectColor({}), '');
  assert.equal(M.projectColor(null), '');
});

test('my work of one space out of GET /v1/me/work', () => {
  const w = { spaces: [{ space: { id: 'ws_a' }, counts: { assigned: 1 } }, { space: { id: 'ws_b' } }] };
  assert.equal(M.workOf(w, 'ws_b').space.id, 'ws_b');
  assert.equal(M.workOf(w, 'ws_c'), null);
  assert.equal(M.workOf(null, 'ws_a'), null);
});

test('nginx sends no new header: the dashboard names the space in the path and the selector', () => {
  const api = readFileSync(new URL('../js/work/api.js', import.meta.url), 'utf8');
  // every brain-assist route of Lavoro is under /v1/app/spaces/<sid>/
  assert.match(api, /assist\(`\/v1\/app\/spaces\/\$\{enc\(sid\)\}\$\{path\}`/);
  // «my work» is the person's, never sent with a space header
  assert.match(api, /meWork = \(\) => mem\('', '\/v1\/me\/work'\)/);
});

test('attachments: images by their stored type, ticket files apart from comment files, size cap', () => {
  assert.equal(M.isImage({ mime: 'image/png' }), true);
  assert.equal(M.isImage({ mime: 'IMAGE/JPEG' }), true);
  assert.equal(M.isImage({ mime: 'image/svg+xml' }), false);   // never shown in place
  assert.equal(M.isImage({ mime: 'application/pdf' }), false);
  assert.equal(M.isImage(null), false);
  const tk = { attachments: [
    { id: 'ta_1', mime: 'image/png' },
    { id: 'ta_2', mime: 'application/pdf', comment_id: 'tc_1' },
    { id: 'ta_3', mime: 'image/webp', comment_id: 'tc_1' },
    { id: 'ta_4', mime: 'text/plain' }] };
  const { own, byComment } = M.splitAttachments(tk);
  assert.deepEqual(own.map(a => a.id), ['ta_1', 'ta_4']);
  assert.deepEqual(byComment.tc_1.map(a => a.id), ['ta_2', 'ta_3']);
  assert.deepEqual(M.splitAttachments({}), { own: [], byComment: {} });
  const { ok, tooBig } = M.checkFiles([{ name: 'a.png', size: 10 }, { name: 'b.mov', size: 30 }, { name: 'empty', size: 0 }], 20);
  assert.deepEqual(ok.map(f => f.name), ['a.png']);
  assert.deepEqual(tooBig.map(f => f.name), ['b.mov']);
  assert.equal(M.MAX_FILE_BYTES, 20 * 1024 * 1024);
  assert.equal(M.pastedName('image/png', new Date(2026, 9, 18, 9, 5, 7)), 'screenshot-20261018-090507.png');
  assert.equal(M.pastedName('application/x-foo', new Date(2026, 0, 1, 0, 0, 0)), 'screenshot-20260101-000000.bin');
});

test('the ticket drawer: thumbnails through the inline door, paste and drop, comment files, listeners per render', () => {
  const ui = readFileSync(new URL('../js/work/ticket-ui.js', import.meta.url), 'utf8');
  const api = readFileSync(new URL('../js/work/api.js', import.meta.url), 'utf8');
  assert.match(api, /attachments\/\$\{enc\(aid\)\}\?inline=1/);
  assert.match(api, /fd\.append\('comment_id', commentId\)/);
  for (const ev of ['paste', 'drop', 'dragover']) assert.match(ui, new RegExp(`addEventListener\\('${ev}'`));
  assert.match(ui, /bound\?\.abort\(\)/);
  assert.match(ui, /URL\.revokeObjectURL/);
  assert.match(ui, /type="file" multiple/);
});

test('ERI on a ticket: the drawer by state, the PR typed in «Chiudi con PR» (SPEC §85)', () => {
  assert.equal(M.isEri('agent:eri'), true);
  assert.equal(M.isEri('eri'), false);
  // older server: nothing; a closed ticket with nothing on it: nothing
  assert.equal(M.eriView(null, true), null);
  assert.equal(M.eriView({ available: true }, false), null);
  assert.deepEqual(M.eriView({ available: true }, true), { state: 'start' });
  assert.deepEqual(M.eriView({ available: false, reason: 'no_repo' }, true), { state: 'off', reason: 'no_repo' });
  const plan = { status: 'idle', can_open: true, id: 'abc', session_mode: 'plan', plan_state: 'proposed', can_execute: true };
  assert.deepEqual(M.eriView({ session: plan }, true), { state: 'plan_ready', sessionId: 'abc', canExecute: true });
  assert.equal(M.eriView({ session: { ...plan, plan_state: 'exploring', can_execute: false, working: true } }, true).state, 'planning');
  assert.equal(M.eriView({ session: { status: 'running', working: true, can_open: true, id: 'x' } }, true).state, 'working');
  // who may not open the session gets no id; an ended session lets ERI start again
  assert.equal(M.eriView({ session: { status: 'running', working: true, can_open: false } }, true).sessionId, null);
  assert.deepEqual(M.eriView({ available: true, session: { status: 'finished' } }, true), { state: 'start' });
  assert.equal(M.prInput(' #12 '), '12');
  assert.equal(M.prInput('https://github.example/acme/app/pull/9'), 'https://github.example/acme/app/pull/9');
  for (const bad of ['0', '#000', 'PR tre', 'javascript:alert(1)', 'https://u:p@github.example/acme/app/pull/9',
    'https://github.example/acme/app/issues/9']) assert.equal(M.prInput(bad), null, bad);
  const ui = readFileSync(new URL('../js/work/ticket-ui.js', import.meta.url), 'utf8');
  const api = readFileSync(new URL('../js/work/api.js', import.meta.url), 'utf8');
  for (const act of ['eri-plan', 'eri-work', 'eri-execute', 'eri-open']) assert.match(ui, new RegExp(`'${act}'`));
  assert.match(api, /\/tickets\/\$\{enc\(ref\)\}\/eri`/);
  assert.match(api, /\/eri\/execute`/);
  assert.match(api, /\/close-with-pr`/);
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  assert.match(conf, /\/\(attachments\|eri\|eri\/execute\|close-with-pr\)\|/);
});

// «Architettura» (issue #355)
test('architecture: clean scope paths', () => {
  assert.equal(M.archCleanScope('src/core'), 'src/core');
  assert.equal(M.archCleanScope('/src/core/'), 'src/core');
  assert.equal(M.archCleanScope('  /a/b/  '), 'a/b');
  assert.equal(M.archCleanScope(''), '');
  assert.equal(M.archCleanScope('/'), '');
  assert.equal(M.archCleanScope('..'), '');
  assert.equal(M.archCleanScope('a/../b'), '');
  assert.equal(M.archCleanScope('a/./b'), '');
  assert.equal(M.archCleanScope('a//b'), '');
  assert.equal(M.archCleanScope('a/b/../c'), '');
  assert.equal(M.archCleanScope('src/$bad'), '');
  assert.equal(M.archCleanScope('api_service'), 'api_service');
  assert.equal(M.archCleanScope('api.v2'), 'api.v2');
  assert.equal(M.archCleanScope('app+web'), 'app+web');
  assert.equal(M.archCleanScope('api-service'), 'api-service');
});

test('architecture: message validation from iframe', () => {
  const fakeWindow = {};
  const e1 = { source: fakeWindow, data: { eri: 'arch/1', type: 'node', id: 'x' } };
  assert.equal(M.archIsMessage(e1, fakeWindow), true);
  const e2 = { source: {}, data: { eri: 'arch/1', type: 'node' } };
  assert.equal(M.archIsMessage(e2, fakeWindow), false);
  const e3 = { source: fakeWindow, data: { eri: 'nope', type: 'node' } };
  assert.equal(M.archIsMessage(e3, fakeWindow), false);
  const e4 = { source: fakeWindow, data: { eri: 'arch/1', type: null } };
  assert.equal(M.archIsMessage(e4, fakeWindow), false);
  assert.equal(M.archIsMessage({ source: fakeWindow, data: 'string' }, fakeWindow), false);
});

test('architecture: export filenames', () => {
  assert.ok(M.archFileName('acme-shop', 'services', '', 'svg').includes('acme-shop-services'));
  assert.ok(M.archFileName('acme-shop', 'modules', 'api/core', 'svg').includes('api_core'));
  assert.ok(M.archFileName('repo', 'files', 'src/components', 'png').endsWith('.png'));
  assert.ok(M.archFileName('', 'modules', '', 'svg').includes('architecture'));
  assert.ok(M.archFileName('My-App_v2', 'services', '', 'mmd').includes('my-app_v2'));
});

test('architecture: breadcrumb trail enrichment', () => {
  const trail = [
    { level: 'services', scope: '', label: 'Services' },
    { level: 'modules', scope: 'api', label: 'API' }
  ];
  const crumbs = M.archCrumbs(trail);
  assert.equal(crumbs[0].last, false);
  assert.equal(crumbs[1].last, true);
  assert.equal(M.archCrumbs(null).length, 0);
  assert.equal(M.archCrumbs([]).length, 0);
});

test('architecture: drill navigation', () => {
  const trail = [{ level: 'services', scope: '', label: 'Root' }];
  const detail = { label: 'API Service', drill: { level: 'modules', scope: 'api' } };
  const newTrail = M.archDrill(trail, detail);
  assert.equal(newTrail.length, 2);
  assert.equal(newTrail[1].level, 'modules');
  assert.equal(newTrail[1].scope, 'api');
  assert.equal(newTrail[1].label, 'API Service');
  assert.deepEqual(M.archDrill(trail, {}), trail);
  assert.deepEqual(M.archDrill(trail, null), trail);
});

test('architecture: node detail view', () => {
  const service = { label: 'nginx', kind: 'service', image: 'nginx:latest', ports: ['80', '443'], path: 'compose.yml' };
  const view = M.archNodeView(service);
  assert.equal(view.title, 'nginx');
  assert.equal(view.kind, 'service');
  assert.equal(view.path, 'compose.yml');
  assert.ok(view.facts.some(f => f[0] === 'tab.progetti.arch.facts.image'));
  assert.ok(view.facts.some(f => f[0] === 'tab.progetti.arch.facts.ports'));

  const file = { label: 'main.py', kind: 'file', path: 'src/main.py', nodes: 42, files: [{ path: 'sub.py', nodes: 5 }], files_total: 3 };
  const fv = M.archNodeView(file);
  assert.equal(fv.kind, 'file');
  assert.equal(fv.files.length, 1);
  assert.equal(fv.more, 2);

  const empty = M.archNodeView(null);
  assert.deepEqual(empty, {});
});

test('architecture: the viewer URL with scope', () => {
  const WS = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0', P = 'pr_01JAAAAAAAAAAAAAAAAAAAAAAA';
  assert.equal(M.archRenderUrl(WS, P, 'modules', { theme: 'dark', lang: 'it', scope: 'api/core' }),
    `/assist/v1/app/spaces/${WS}/projects/${P}/architecture/render?level=modules&theme=dark&lang=it&scope=api%2Fcore`);
  // scope only in URL when non-empty
  assert.equal(M.archRenderUrl(WS, P, 'modules', { scope: '' }),
    `/assist/v1/app/spaces/${WS}/projects/${P}/architecture/render?level=modules&theme=light&lang=en`);
  // invalid scope cleaned
  assert.equal(M.archRenderUrl(WS, P, 'modules', { scope: '../x' }),
    `/assist/v1/app/spaces/${WS}/projects/${P}/architecture/render?level=modules&theme=light&lang=en`);
  // anything unexpected falls back to the defaults
  assert.equal(M.archRenderUrl(WS, P, 'x"><script>', { theme: 'neon', lang: 'it&x=1' }),
    `/assist/v1/app/spaces/${WS}/projects/${P}/architecture/render?level=services&theme=light&lang=en`);
  assert.ok(M.archRenderUrl('a/b', '../c', 'services').includes('/spaces/a%2Fb/projects/..%2Fc/'));
});

test('architecture: when and from', () => {
  assert.equal(M.archWhen('', 'it'), '');
  assert.equal(M.archWhen('nope', 'it'), '');
  const s = M.archWhen('2026-10-21T06:00:00Z', 'it', 'UTC');
  assert.ok(s.includes('21') && s.includes('ottobre') && s.includes('06'), s);
  assert.equal(M.archFiles(null), '');
  assert.equal(M.archFiles({ files: ['docker-compose.yml'] }), 'docker-compose.yml');
  assert.equal(M.archFiles({ files: ['docker-compose.dev.yml', 'docker-compose.yml', 'web/compose.yaml'] }),
    'docker-compose.yml +2');
});

test('multi-space projects: merge from multiple spaces, tag with space, sort by updated_at', () => {
  const alice = { id: 'ws_alice', name: 'Alice', kind: 'work', role: 'owner' };
  const beta = { id: 'ws_beta', name: 'Beta', kind: 'work', role: 'admin' };
  const lists = [
    { space: alice, projects: [
      { id: 'p1', name: 'Acme', updated_at: '2026-10-20T00:00:00Z' },
      { id: 'p2', name: 'Beta', updated_at: '2026-10-19T00:00:00Z' }
    ] },
    { space: beta, projects: [
      { id: 'p3', name: 'Zeta', updated_at: '2026-10-21T00:00:00Z' }
    ] }
  ];
  const merged = M.mergeProjects(lists);
  assert.deepEqual(merged.map(p => [p.id, p._sid, p._space]), [
    ['p3', 'ws_beta', 'Beta'],
    ['p1', 'ws_alice', 'Alice'],
    ['p2', 'ws_alice', 'Alice']
  ]);
  assert.equal(M.showSpaceLabel(lists), true);
  assert.equal(M.showSpaceLabel([lists[0]]), false);
  assert.equal(M.showSpaceLabel(null), false);
  assert.equal(M.showSpaceLabel([]), false);
});

test('deep link to a project: valid and invalid ids', () => {
  // Valid: ws_<26 base32 chars> and pr_<26 base32 chars> (Crockford: 0-9A-HJKMNP-TV-Z, case-insensitive)
  // Valid 26-char IDs: 0123456789ABCDEFGHJKMNPQRS (0-9 = 10, A-H = 8, J-K = 2, M-N = 2, P-S = 4 → 26 total)
  const valid = '?space=ws_0123456789ABCDEFGHJKMNPQRS&project=pr_0123456789ABCDEFGHJKMNPQRS';
  const link = M.projectLink(valid);
  assert.deepEqual(link, {
    sid: 'ws_0123456789ABCDEFGHJKMNPQRS',
    pid: 'pr_0123456789ABCDEFGHJKMNPQRS'
  });
  // Invalid: missing params
  assert.equal(M.projectLink(''), null);
  assert.equal(M.projectLink(null), null);
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQRS'), null);
  assert.equal(M.projectLink('?project=pr_0123456789ABCDEFGHJKMNPQRS'), null);
  // Invalid: wrong prefixes
  assert.equal(M.projectLink('?space=ss_0123456789ABCDEFGHJKMNPQRS&project=pr_0123456789ABCDEFGHJKMNPQRS'), null);
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQRS&project=pp_0123456789ABCDEFGHJKMNPQRS'), null);
  // Invalid: wrong length (needs exactly 26 chars)
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQ&project=pr_0123456789ABCDEFGHJKMNPQRS'), null);
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQRS&project=pr_0123456789ABCDEFGHJKMNPQ'), null);
  // Invalid: non-Crockford chars (I, L, O, U excluded; 'c' also invalid since base32 is case-insensitive in our regex)
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQRI&project=pr_0123456789ABCDEFGHJKMNPQRS'), null);
  assert.equal(M.projectLink('?space=ws_0123456789ABCDEFGHJKMNPQRS&project=pr_0123456789ABCDEFGHJKMNPQRU'), null);
});

test('fallback_code_graph key exists in both locales', () => {
  const it = JSON.parse(readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8'));
  const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  assert.ok(it?.tab?.progetti?.arch?.fallback_code_graph, 'fallback_code_graph missing from it.json');
  assert.ok(en?.tab?.progetti?.arch?.fallback_code_graph, 'fallback_code_graph missing from en.json');
  assert.equal(typeof it.tab.progetti.arch.fallback_code_graph, 'string');
  assert.equal(typeof en.tab.progetti.arch.fallback_code_graph, 'string');
});

test('source assertions: progetti.js passes the project and its space, never enters one', () => {
  const progetti = readFileSync(new URL('../js/tabs/progetti.js', import.meta.url), 'utf8');
  assert.match(progetti, /brainProject: S\.pid, space: S\.sid/);
  assert.doesNotMatch(progetti, /switchTo\(|workSpace\(/);
});

test('source assertions: chat.js has startInProject', () => {
  const chat = readdirSync(new URL('../js/chat/page/', import.meta.url)).map(f => readFileSync(new URL(`../js/chat/page/${f}`, import.meta.url), 'utf8')).join('\n');
  assert.match(chat, /startInProject/);
});

// ── one list of projects (SPEC §130) ────────────────────────────────────────

test('isPersonalSid: a personal space id, nothing else', () => {
  assert.equal(M.isPersonalSid('personal:enrico'), true);
  assert.equal(M.isPersonalSid('personal:a1-b_2'), true);
  assert.equal(M.isPersonalSid('ws_0123456789ABCDEFGHJKMNPQRS'), false);
  assert.equal(M.isPersonalSid('personal:'), false);
  assert.equal(M.isPersonalSid('personal:Capital'), false);
  assert.equal(M.isPersonalSid(''), false);
  assert.equal(M.isPersonalSid(null), false);
});

test('multi-space projects: merge includes the personal space\'s own projects', () => {
  const alice = { id: 'ws_alice', name: 'Alice', kind: 'work', role: 'owner' };
  const personal = { id: 'personal:enrico', name: 'Personale', kind: 'personal' };
  const lists = [
    { space: alice, projects: [{ id: 'p1', name: 'Acme', updated_at: '2026-10-20T00:00:00Z' }] },
    { space: personal, projects: [{ id: 'p2', name: 'Home lab', updated_at: '2026-10-22T00:00:00Z' }] },
  ];
  const merged = M.mergeProjects(lists);
  assert.deepEqual(merged.map(p => [p.id, p._sid, p._space]), [
    ['p2', 'personal:enrico', 'Personale'],
    ['p1', 'ws_alice', 'Alice'],
  ]);
  // Personal + one work space contributing projects: the label is shown (SPEC §95.10).
  assert.equal(M.showSpaceLabel(lists), true);
});

test('ticketsNotice: prefers the default projects space when it is a work one', () => {
  const alice = { id: 'ws_alice', name: 'Alice', kind: 'work', role: 'owner' };
  const beta = { id: 'ws_beta', name: 'Beta', kind: 'work', role: 'admin' };
  const personal = { id: 'personal:enrico', name: 'Personale', kind: 'personal' };
  const spaces = [personal, alice, beta];
  const n = M.ticketsNotice({ id: 'ws_beta', kind: 'work', name: 'Beta' }, spaces);
  assert.equal(n.key, 'tab.progetti.tickets_move');
  assert.equal(n.target.id, 'ws_beta');
});

test('ticketsNotice: falls back to the first work space when the default is personal or unknown', () => {
  const alice = { id: 'ws_alice', name: 'Alice', kind: 'work', role: 'owner' };
  const personal = { id: 'personal:enrico', name: 'Personale', kind: 'personal' };
  const spaces = [personal, alice];
  assert.equal(M.ticketsNotice({ id: 'personal:enrico', kind: 'personal' }, spaces).target.id, 'ws_alice');
  assert.equal(M.ticketsNotice(null, spaces).target.id, 'ws_alice');
  // a default space the person no longer has falls back too
  assert.equal(M.ticketsNotice({ id: 'ws_gone', kind: 'work' }, spaces).target.id, 'ws_alice');
});

test('ticketsNotice: no work space at all — a notice with nothing to move to', () => {
  const personal = { id: 'personal:enrico', name: 'Personale', kind: 'personal' };
  const n = M.ticketsNotice(null, [personal]);
  assert.equal(n.key, 'tab.progetti.tickets_move_none');
  assert.equal(n.target, null);
  assert.deepEqual(M.ticketsNotice(null, null), n);
});

// ── «Nuovo ticket» draft (ticket #46) ────────────────────────────────────────

test('draftKey: one slot per person × space × project, a fixed project or the picker', () => {
  assert.equal(M.draftKey('enrico', 'ws_a', 'pr_1'), 'work-ticket-draft:enrico:ws_a:pr_1');
  assert.equal(M.draftKey('enrico', 'ws_a', null), 'work-ticket-draft:enrico:ws_a:picker');
  assert.notEqual(M.draftKey('enrico', 'ws_a', 'pr_1'), M.draftKey('chiara', 'ws_a', 'pr_1'));
  assert.notEqual(M.draftKey('enrico', 'ws_a', 'pr_1'), M.draftKey('enrico', 'ws_b', 'pr_1'));
  // never blank/undefined pieces: a safe key either way
  assert.equal(M.draftKey('', '', undefined), 'work-ticket-draft:-:-:picker');
});

test('draftIsBlank: only an empty title and body count as nothing worth keeping', () => {
  assert.equal(M.draftIsBlank(null), true);
  assert.equal(M.draftIsBlank({ title: '', body: '' }), true);
  assert.equal(M.draftIsBlank({ title: '  ', body: '\n' }), true);
  // picker defaults alone (type/priority set, nothing typed) are still blank
  assert.equal(M.draftIsBlank({ title: '', body: '', type: 'bug', priority: 'high' }), true);
  assert.equal(M.draftIsBlank({ title: 'Fix the thing', body: '' }), false);
  assert.equal(M.draftIsBlank({ title: '', body: 'Steps to repro…' }), false);
});

test('parseDraft: a known shape with safe defaults, never throws on garbage', () => {
  assert.equal(M.parseDraft(null), null);
  assert.equal(M.parseDraft(''), null);
  assert.equal(M.parseDraft('not json'), null);
  assert.equal(M.parseDraft('42'), null);
  assert.equal(M.parseDraft('[]'), null);
  // a blank draft (nothing worth resuming) parses to null too
  assert.equal(M.parseDraft(JSON.stringify({ title: '', body: '' })), null);
  const full = { project: 'pr_1', title: 'Fix the thing', body: 'Steps…', type: 'bug', priority: 'high', assignee: 'me', due: '2026-11-03', labels: 'app, bug' };
  assert.deepEqual(M.parseDraft(JSON.stringify(full)), full);
  // an unknown type/priority falls back rather than carrying a bad value forward
  const bad = JSON.stringify({ title: 'x', body: '', type: 'nope', priority: 'nope', project: 1, assignee: 2, due: 3, labels: 4 });
  assert.deepEqual(M.parseDraft(bad), { project: '', title: 'x', body: '', type: 'task', priority: 'none', assignee: '', due: '', labels: '' });
});

test('project tabs follow the links: no code base, no code tabs; unknown shows all', async () => {
  const { tabOffered } = await import('../js/work/model.js');
  const none = { code: false, architecture: false, maps: false, tickets: false, board: false };
  for (const k of ['ticket', 'codice', 'mappe', 'architettura']) {
    assert.equal(tabOffered(k, none), false, k);
    assert.equal(tabOffered(k, undefined), true, k);
    assert.equal(tabOffered(k, { ...none, code: true, architecture: true, maps: true, tickets: true }), true, k);
  }
  for (const k of ['panoramica', 'file', 'note', 'documenti', 'chat', 'membri', 'wiki']) assert.equal(tabOffered(k, none), true, k);
  assert.equal(tabOffered('ticket', { ...none, tickets: true }), true);   // a tracker alone brings tickets
  assert.equal(tabOffered('codice', { ...none, tickets: true }), false);
});

test('project home: the section cards are the offered sections but the home, in order', async () => {
  const { homeSections, tabOffered } = await import('../js/work/model.js');
  const keys = ['panoramica', 'ticket', 'codice', 'file', 'chat', 'membri'];
  assert.deepEqual(homeSections(keys), ['ticket', 'codice', 'file', 'chat', 'membri']);
  const base = { code: false, architecture: false, maps: false, tickets: false, board: false };
  assert.deepEqual(homeSections(keys.filter(k => tabOffered(k, base))), ['file', 'chat', 'membri']);   // a base project: no code sections
});

test('switching a section never re-renders the project page (no scroll reset)', () => {
  const src = readFileSync(new URL('../js/tabs/progetti.js', import.meta.url), 'utf8');
  const body = src.slice(src.indexOf('function gotoTab('), src.indexOf('async function onClick('));
  assert.ok(!/renderProject\(|root\.innerHTML/.test(body), 'gotoTab must only move the active marks and render the panel');
});
