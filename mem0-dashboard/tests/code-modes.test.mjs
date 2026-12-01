// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests for the new code mode system (js/chat/code.js)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';

test('CODE_MODES listed', () => {
  assert.deepEqual(C.CODE_MODES, ['classic', 'plan', 'semi_auto', 'full_auto']);
});

test('AUTO_MODES is semi_auto and full_auto', () => {
  assert(C.AUTO_MODES.has('semi_auto'));
  assert(C.AUTO_MODES.has('full_auto'));
  assert(!C.AUTO_MODES.has('classic'));
  assert(!C.AUTO_MODES.has('plan'));
});

test('codeModeOf maps old fields correctly', () => {
  // New code_mode field wins
  assert.equal(C.codeModeOf({ code_mode: 'plan' }, null), 'plan');
  assert.equal(C.codeModeOf({ code_mode: 'semi_auto' }, { codeMode: 'full_auto' }), 'full_auto');
  
  // Old session_mode/permission_mode mappings
  assert.equal(C.codeModeOf({ session_mode: 'classic' }, null), 'classic');
  assert.equal(C.codeModeOf({ session_mode: 'plan' }, null), 'plan');
  assert.equal(C.codeModeOf({ session_mode: 'task' }, null), 'plan');
  assert.equal(C.codeModeOf({ session_mode: 'auto' }, null), 'semi_auto');
  
  assert.equal(C.codeModeOf({ permission_mode: 'ask' }, null), 'classic');
  assert.equal(C.codeModeOf({ permission_mode: 'plan' }, null), 'plan');
  assert.equal(C.codeModeOf({ permission_mode: 'auto' }, null), 'semi_auto');
  assert.equal(C.codeModeOf({ permission_mode: 'bypass' }, null), 'full_auto');
  
  // permission_mode wins over session_mode
  assert.equal(C.codeModeOf({ session_mode: 'classic', permission_mode: 'bypass' }, null), 'full_auto');
  
  // Defaults to classic
  assert.equal(C.codeModeOf(null, null), 'classic');
  assert.equal(C.codeModeOf({}, null), 'classic');
});

test('codeModeOptions filters by offered modes', () => {
  assert.deepEqual(C.codeModeOptions({}), ['classic', 'plan', 'semi_auto']);
  assert.deepEqual(C.codeModeOptions({ code_modes: ['classic', 'plan'] }), ['classic', 'plan']);
  assert.deepEqual(C.codeModeOptions({ code_modes: ['classic', 'plan', 'semi_auto', 'full_auto'] }),
    ['classic', 'plan', 'semi_auto', 'full_auto']);
});

test('modeNeedsConfirm: going to looser auto mode needs confirmation', () => {
  // Transitioning to semi_auto from non-auto needs confirmation
  assert(C.modeNeedsConfirm('classic', 'semi_auto'));
  assert(C.modeNeedsConfirm('plan', 'semi_auto'));
  
  // From semi_auto to full_auto needs confirmation (full_auto is looser)
  assert(C.modeNeedsConfirm('semi_auto', 'full_auto'));
  
  // Transitioning to full_auto always needs confirmation unless already full_auto
  assert(C.modeNeedsConfirm('classic', 'full_auto'));
  assert(C.modeNeedsConfirm('plan', 'full_auto'));
  assert(!C.modeNeedsConfirm('full_auto', 'full_auto'));
  
  // Non-auto transitions don't need confirmation
  assert(!C.modeNeedsConfirm('classic', 'plan'));
  assert(!C.modeNeedsConfirm('plan', 'classic'));
  
  // Going from auto to non-auto doesn't need confirmation (stricter)
  assert(!C.modeNeedsConfirm('semi_auto', 'plan'));
  assert(!C.modeNeedsConfirm('full_auto', 'classic'));
});

test('modeSwitchBody creates correct request payload', () => {
  assert.deepEqual(C.modeSwitchBody('plan'), { code_mode: 'plan' });
  assert.deepEqual(C.modeSwitchBody('semi_auto', { confirmed: true }), { code_mode: 'semi_auto', confirmed: true });
  assert.deepEqual(C.modeSwitchBody('plan', { planTasks: true, openspecInit: true }),
    { code_mode: 'plan', plan_tasks: true, openspec_init: true });
  assert.deepEqual(C.modeSwitchBody('full_auto', { confirmed: true }),
    { code_mode: 'full_auto', confirmed: true });
  // plan_tasks only added when true
  assert.deepEqual(C.modeSwitchBody('plan', { planTasks: false }),
    { code_mode: 'plan' });
});

test('modeAvailable checks workspace compatibility', () => {
  // Plan needs git workspace
  assert(C.modeAvailable('classic', 'worktree'));
  assert(C.modeAvailable('plan', 'worktree'));
  assert(C.modeAvailable('semi_auto', 'direct'));
  assert(!C.modeAvailable('plan', 'direct'));
});

test('openspecConsentNeeded checks for plan mode', () => {
  // Only plan mode needs consent
  assert(!C.openspecConsentNeeded('classic', 'worktree', {}));
  assert(!C.openspecConsentNeeded('semi_auto', 'worktree', {}));
  
  // Plan on new workspace always needs it
  assert(C.openspecConsentNeeded('plan', 'new', {}));
  
  // Plan on existing workspace with OpenSpec doesn't need it
  assert(!C.openspecConsentNeeded('plan', 'worktree', { openspec: true }));
  
  // Plan on existing workspace without OpenSpec needs it
  assert(C.openspecConsentNeeded('plan', 'worktree', { openspec: false }));
});

test('modeReady validates form for creation', () => {
  const validForm = { codeMode: 'classic', mode: 'worktree', openspecInit: false };
  const validProject = { git: true, openspec: true };
  
  assert(C.modeReady(validForm, validProject));
  
  // Invalid mode
  assert(!C.modeReady({ codeMode: 'invalid', mode: 'worktree' }, validProject));
  
  // Plan on direct workspace is never available
  assert(!C.modeReady({ codeMode: 'plan', mode: 'direct', openspecInit: true }, null));
  
  // Plan on worktree without openspec consent needed
  assert(!C.modeReady({ codeMode: 'plan', mode: 'worktree', openspecInit: false }, null));
  assert(C.modeReady({ codeMode: 'plan', mode: 'worktree', openspecInit: true }, null));
});

test('modeFields builds request body', () => {
  const form = { codeMode: 'plan', planTasks: true, mode: 'worktree', openspecInit: true };
  const body = C.modeFields(form, { git: true, openspec: false });
  assert.equal(body.code_mode, 'plan');
  assert.equal(body.plan_tasks, true);
  assert.equal(body.openspec_init, true);
  
  // Auto mode needs confirmation
  const autoForm = { codeMode: 'semi_auto', mode: 'worktree' };
  const autoBody = C.modeFields(autoForm, {}, true);
  assert.equal(autoBody.code_mode, 'semi_auto');
  assert.equal(autoBody.auto_confirmed, true);
});

test('newLive initializes with codeMode instead of sessionMode/permissionMode', () => {
  const live = C.newLive();
  assert.equal(live.codeMode, null);
  assert(!('sessionMode' in live));
  assert(!('permissionMode' in live));
});

test('sessionModeOf is now an alias to codeModeOf (backward compat)', () => {
  const session = { session_mode: 'classic' };
  assert.equal(C.sessionModeOf(session, null), C.codeModeOf(session, null));
});

test('riskyActionDisplay formats single action', () => {
  assert.deepEqual(
    C.riskyActionDisplay({ category: 'push_default', what: 'git push origin main' }),
    ['tab.chat.code.risky.category.push-default', 'git push origin main']
  );
  
  // With safety ref
  assert.deepEqual(
    C.riskyActionDisplay({ category: 'force_push', what: 'git push -f', safety: { ref: 'abc1234' } }),
    ['tab.chat.code.risky.category.force-push', 'git push -f', 'abc1234']
  );
  
  // With safety sha and backup_tag
  assert.deepEqual(
    C.riskyActionDisplay({ category: 'git_rewrite', what: 'rebase', safety: { sha: 'abc1234567890', backup_tag: 'v1.0' } }),
    ['tab.chat.code.risky.category.git-rewrite', 'rebase', 'abc1234 [v1.0]']
  );
  
  // Empty/null returns empty array
  assert.deepEqual(C.riskyActionDisplay(null), []);
  assert.deepEqual(C.riskyActionDisplay({}), []);
});

test('riskySummary formats risky array', () => {
  const risky = [
    { category: 'push_default', what: 'git push origin main' },
    { category: 'merge_default', what: 'merge PR #42' },
  ];
  const summary = C.riskySummary(risky);
  assert.equal(summary.count, 2);
  assert.equal(summary.rows.length, 2);
  assert(summary.rows[0][0] === 'tab.chat.code.risky.category.push-default');
  assert(summary.rows[1][0] === 'tab.chat.code.risky.category.merge-default');
});

test('riskySummary returns null for empty risky', () => {
  assert.equal(C.riskySummary([]), null);
  assert.equal(C.riskySummary(null), null);
  assert.equal(C.riskySummary([{}]), null);  // action with no displayable parts
});
