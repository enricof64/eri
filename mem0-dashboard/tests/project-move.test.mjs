// SPDX-License-Identifier: AGPL-3.0-only
// «Sposta in…» (SPEC §57): who is offered the move, the request body, how the
// dry run is read, the nginx route. Pure modules; no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as PM from '../js/project-move.js';

const WS = 'ws_01JAAAAAAAAAAAAAAAAAAAAAAA';
const WS2 = 'ws_01JBBBBBBBBBBBBBBBBBBBBBBB';
const PR = 'pr_01JCCCCCCCCCCCCCCCCCCCCCCC';
const P = { id: 'personal:alice', kind: 'personal', name: 'Personale', role: 'owner' };
const W = { id: WS, kind: 'work', name: 'Lavoro', role: 'owner', project_scope: 'all' };
const W2m = { id: WS2, kind: 'work', name: 'Cliente', role: 'member', project_scope: 'all' };

test('the move is offered only between spaces the person administers', () => {
  assert.equal(PM.canMove([P], P.id), false);                       // nowhere to go
  assert.equal(PM.canMove([P, W], P.id), true);
  assert.equal(PM.canMove([P, W], WS), true);                        // back to Personal
  assert.equal(PM.canMove([P, W2m], P.id), false);                   // a plain member cannot import
  assert.equal(PM.canMove([P, W2m], WS2), false);                    // … nor export
  assert.equal(PM.canMove([P, { ...W, role: 'admin' }], WS), true);
  assert.equal(PM.canMove([P, { ...W, project_scope: 'selected' }], WS), false);
  assert.deepEqual(PM.moveTargets([P, W, W2m], P.id).map(s => s.id), [WS]);
  assert.deepEqual(PM.moveTargets([P, W, W2m], WS).map(s => s.id), ['personal:alice']);
});

test('the body: a preview, or the confirmed run with the preview\'s plan', () => {
  assert.deepEqual(PM.moveBody({ target: WS }), { target_space_id: WS, dry_run: true, share_chats: false });
  assert.deepEqual(PM.moveBody({ target: WS, dryRun: false, share: true, planId: 'pl_1' }),
    { target_space_id: WS, dry_run: false, share_chats: true, plan_id: 'pl_1' });
  assert.equal('plan_id' in PM.moveBody({ target: WS, planId: 'pl_1' }), false);   // never on a preview
  assert.deepEqual(PM.moveBody({ target: WS, dryRun: false, planId: 'pl_1', closeIdle: true }),
    { target_space_id: WS, dry_run: false, share_chats: false, plan_id: 'pl_1', close_idle: true });
  assert.equal('close_idle' in PM.moveBody({ target: WS, closeIdle: true }), false);  // never on a preview
});

test('SPEC §129: the blocking ERI Code sessions, and whether close_idle can clear them all', () => {
  assert.deepEqual(PM.codeOpenSessions(null), []);
  assert.deepEqual(PM.codeOpenSessions({}), []);
  const idle = { id: 's1', title: 'stray', status: 'idle', closeable: true };
  const running = { id: 's2', title: 'busy', status: 'running', closeable: false };
  assert.deepEqual(PM.codeOpenSessions({ code_open_sessions: [idle] }), [idle]);
  assert.equal(PM.allCloseable([]), false);
  assert.equal(PM.allCloseable([idle]), true);
  assert.equal(PM.allCloseable([idle, running]), false);
});

test('the preview lists what moves, never zeroes, and what blocks', () => {
  const d = { counts: { memories: 3, journal: 0, chats: 2, agent_memory_sessions: null, left_behind: 1,
    code_sessions: 1 }, blockers: { code_open: 2, running_turns: 0 } };
  assert.deepEqual(PM.countRows(d), [['memories', 3], ['chats', 2], ['code_sessions', 1], ['left_behind', 1]]);
  assert.deepEqual(PM.blockerRows(d), [['code_open', 2]]);
  assert.deepEqual(PM.countRows(null), []);
  assert.equal(PM.asksShare(P, W), true);
  assert.equal(PM.asksShare(W, P), false);
  assert.equal(PM.errorKey('move.blocked'), 'move_blocked');
  assert.equal(PM.errorKey('weird.code'), '');
});

test('every count, blocker and error has its words in English and Italian', () => {
  for (const lang of ['en', 'it']) {
    const L = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    const m = L.tab.sistema.spazi.move;
    for (const k of PM.COUNT_KEYS) assert.ok(m.count[k], `${lang} count.${k}`);
    for (const k of PM.BLOCKER_KEYS) assert.ok(m.block[k], `${lang} block.${k}`);
    for (const c of PM.ERROR_CODES) assert.ok(m.err[c.replace('.', '_')], `${lang} err.${c}`);
    for (const k of PM.STATUS_KEYS) assert.ok(m.status[k], `${lang} status.${k}`);
    assert.ok(m.close_idle_btn, `${lang} close_idle_btn`);
  }
});

test('nginx lets the dashboard move a project, nothing more', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of [`/assist/v1/spaces/personal:alice/projects/${PR}/move`,
    `/assist/v1/spaces/${WS}/projects/${PR}/move`]) assert.ok(re.test(ok), ok);
  for (const no of [`/assist/v1/spaces/${WS}/projects/${PR}`, `/assist/v1/spaces/${WS}/projects/${PR}/move/x`,
    `/assist/v1/spaces/x/projects/${PR}/move`, `/assist/v1/spaces/personal:../projects/${PR}/move`,
    `/assist/v1/spaces/${WS}/projects/../move`, '/assist/v1/spaces']) assert.ok(!re.test(no), no);
});
