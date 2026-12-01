// SPDX-License-Identifier: AGPL-3.0-only
// Local forks of a project (SPEC §86): the shared model and list of js/chat/forks.js. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as F from '../js/chat/forks.js';

const NOW = Date.UTC(2026, 9, 18, 12, 0, 0);
const S = NOW / 1000;
const ROWS = [
  { path: 'wt-old', name: 'wt-old', kind: 'worktree', branch: 'feat/old', state: 'abandoned', last_commit: S - 90 * 86400,
    ahead: 1, behind: 40, dirty: false, unpushed: 1, cleanable: false, blocked: ['not_merged'] },
  { path: 'wt-login', name: 'wt-login', kind: 'worktree', branch: 'feat/login', state: 'merged', merged_by: 'squash',
    last_commit: S - 3 * 86400, ahead: 2, behind: 5, dirty: false, unpushed: 2, cleanable: true, blocked: [],
    pr: { number: 7, state: 'merged', url: 'https://forge.test/acme/acme-care/pull/7' } },
  { path: 'wt-notes', name: 'wt-notes', kind: 'worktree', branch: 'feat/notes', state: 'merged', last_commit: S - 7200,
    dirty: true, changes: 3, cleanable: false, blocked: ['dirty'] },
  { path: 'acme-care-copy', name: 'acme-care-copy', kind: 'clone', branch: 'fix/copy', state: 'active', last_commit: S - 600,
    dirty: false, cleanable: false, blocked: ['not_merged', 'session'], pr: { number: 9, state: 'open', url: 'javascript:alert(1)' } },
];
const t = (k, v) => `${k}${v ? JSON.stringify(v) : ''}`;
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

test('states, order and counts', () => {
  assert.deepEqual(F.sortForks(ROWS).map(r => r.path), ['wt-notes', 'wt-login', 'acme-care-copy', 'wt-old']);
  assert.deepEqual(F.counts(ROWS), { merged: 2, active: 1, abandoned: 1, cleanable: 1, merged_dirty: 1 });
  assert.equal(F.stateKey({ state: 'merged' }), 'tab.chat.code.forks.state.merged');
  assert.equal(F.stateKey({ state: 'weird' }), 'tab.chat.code.forks.state.active');
  assert.equal(F.stateTone({ state: 'abandoned' }), 'warn');
});

test('the detail line: branch, age, ahead/behind, clean or dirty, PR', () => {
  const parts = F.metaParts(ROWS[1], NOW);
  assert.equal(parts[0].text, 'feat/login');
  assert.deepEqual(parts[1], { key: 'tab.chat.code.forks.age_d', vars: { count: 3 } });
  assert.equal(parts[2].text, '↑2 ↓5');
  assert.deepEqual(parts[3], { key: 'tab.chat.code.forks.clean' });
  assert.equal(parts[4].key, 'tab.chat.code.forks.pr.merged');
  // merged: the commits are in main, «not pushed» would only scare
  assert.ok(!parts.some(p => p.key === 'tab.chat.code.forks.unpushed'));
  const dirty = F.metaParts(ROWS[2], NOW);
  assert.ok(dirty.some(p => p.key === 'tab.chat.code.forks.dirty' && p.vars.n === 3 && p.tone === 'warn'));
  assert.deepEqual(F.age(S - 600, NOW), { key: 'tab.chat.code.forks.age_min', vars: { count: 10 } });
  assert.equal(F.age(null, NOW), null);
});

test('why a fork is kept', () => {
  assert.deepEqual(F.blockedKeys(ROWS[3]), ['tab.chat.code.forks.blocked.not_merged', 'tab.chat.code.forks.blocked.session']);
  assert.deepEqual(F.blockedKeys({}), []);
});

test('the list: only cleanable forks get «Pulisci», links are https only, text is escaped', () => {
  const rows = [...ROWS, { path: 'wt-<x>', name: '<img src=x>', state: 'merged', cleanable: true }];
  const html = F.listHtml({ forks: rows }, { t, escHtml: esc, nowMs: NOW, attr: 'data-code-act', project: 'acme-care' });
  assert.equal((html.match(/data-code-act="fork-clean"/g) || []).length, 2);
  assert.ok(html.includes('data-fork="wt-login"') && !html.includes('data-fork="wt-notes"'));
  assert.ok(html.includes('data-code-act="fork-clean-all"') && html.includes('clean_all{&quot;count&quot;:2}'));
  assert.ok(html.includes('href="https://forge.test/acme/acme-care/pull/7"'));
  assert.ok(!html.includes('javascript:'));
  assert.ok(!html.includes('<img') && html.includes('&lt;img src=x&gt;'));
  assert.ok(html.includes('tab.chat.code.forks.blocked.dirty'));
  // read-only (not an admin): no actions
  const ro = F.listHtml({ forks: rows }, { t, escHtml: esc, nowMs: NOW, canClean: false });
  assert.ok(!ro.includes('fork-clean'));
  assert.ok(F.listHtml({ forks: [] }, { t, escHtml: esc }).includes('tab.chat.code.forks.none'));
  // an unknown attribute name never reaches the markup
  assert.ok(F.listHtml({ forks: rows }, { t, escHtml: esc, attr: 'onclick' }).includes('data-act="fork-clean"'));
});

test('cleanup body and result', () => {
  assert.deepEqual(F.cleanBody('acme-care', ['wt-login']), { project: 'acme-care', paths: ['wt-login'] });
  assert.deepEqual(F.cleanBody('', null), { paths: [] });
  assert.deepEqual(F.result({ removed: [1, 2], skipped: [3], errors: [] }), { removed: 2, skipped: 1, errors: 0 });
  assert.deepEqual(F.result(null), { removed: 0, skipped: 0, errors: 0 });
  assert.equal(F.confirmText(t, 3), 'tab.chat.code.forks.confirm{"count":3}');
});
