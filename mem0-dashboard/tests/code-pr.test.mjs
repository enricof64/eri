// SPDX-License-Identifier: AGPL-3.0-only
// The session's PR in ERI Code (SPEC §97): chip, «Mergia», «+1 h», limit warnings. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';

const PR = (pr) => ({ pr: { number: 12, url: 'https://github.com/acme/app/pull/12', state: 'open', ...pr } });

test('prChip: none without a PR', () => {
  for (const s of [null, {}, { pr: null }, { pr: {} }]) assert.equal(C.prChip(s), null);
});

test('prChip: «PR #12 · CI 9/10 · in attesa» (passed / total)', () => {
  const chip = C.prChip(PR({ ci: { state: 'pending', total: 10, passed: 9, pending: 1 } }));
  assert.deepEqual(chip, { number: 12, url: 'https://github.com/acme/app/pull/12',
    label: ['PR #12', 'CI 9/10', 'tab.chat.code.prs.pending'], tone: 'warn' });
});

test('prChip: green and ready, red, merged, closed, no CI yet', () => {
  let c = C.prChip(PR({ merge_ready: true, ci: { state: 'success', total: 10, passed: 10 } }));
  assert.deepEqual([c.label, c.tone], [['PR #12', 'CI 10/10', 'tab.chat.code.prs.ready'], 'ok']);
  c = C.prChip(PR({ ci: { state: 'failure', total: 8, passed: 6, failed: 2 } }));
  assert.deepEqual([c.label, c.tone], [['PR #12', 'CI 6/8', 'tab.chat.code.prs.ci_red'], 'err']);
  c = C.prChip(PR({ merged: true, state: 'closed', ci: { state: 'success', total: 2, passed: 2 } }));
  assert.deepEqual([c.label.at(-1), c.tone], ['tab.chat.code.prs.merged', 'ok']);
  c = C.prChip(PR({ state: 'closed' }));
  assert.deepEqual([c.label.at(-1), c.tone], ['tab.chat.code.prs.closed', 'muted']);
  c = C.prChip(PR({}));
  assert.deepEqual([c.label, c.tone], [['PR #12', 'tab.chat.code.prs.pending'], 'muted']);
});

test('canMerge: only a ready PR not merged yet', () => {
  assert.equal(C.canMerge(null), false);
  assert.equal(C.canMerge(PR({ merge_ready: true })), true);
  assert.equal(C.canMerge(PR({ merge_ready: false })), false);
  assert.equal(C.canMerge(PR({ merge_ready: true, merged: true })), false);
});

test('canExtend: Auto / Bypass, or after a limit warning', () => {
  assert.equal(C.canExtend({ permission_mode: 'auto' }, {}), true);
  assert.equal(C.canExtend({ permission_mode: 'bypass' }, {}), true);
  assert.equal(C.canExtend({ permission_mode: 'ask' }, {}), false);
  assert.equal(C.canExtend({ permission_mode: 'ask' }, { budgetWarned: true }), true);
  assert.equal(C.canExtend(null, null), false);
});

test('budgetWarningText: minutes from seconds, calls as they are', () => {
  assert.equal(C.budgetWarningText(null), null);
  assert.equal(C.budgetWarningText({ type: 'done' }), null);
  assert.deepEqual(C.budgetWarningText({ type: 'budget_warning', limit: 'auto_wall', remaining: 300, unit: 's' }),
    { key: 'tab.chat.code.budget_warn.wall', params: { remaining: 5 } });
  assert.deepEqual(C.budgetWarningText({ type: 'budget_warning', limit: 'prompt_calls', remaining: 9, unit: 'calls' }),
    { key: 'tab.chat.code.budget_warn.calls', params: { remaining: 9 } });
  assert.equal(C.budgetWarningText({ type: 'budget_warning', limit: 'other', remaining: 1 }), null);
});
