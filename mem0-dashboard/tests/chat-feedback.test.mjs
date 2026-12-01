// SPDX-License-Identifier: AGPL-3.0-only
// «Non va» (SPEC §152): who sees the button, the request, the dialog's view, the settings menu.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { canReport, feedbackPath, feedbackBody, feedbackView, pending, feedbackProjectChoices } from '../js/chat/feedback.js';

const ME = { user_id: 'alice' };

test('the button: the owner only, never a shared or read-only chat', () => {
  assert.equal(canReport({ id: 'c1', owner: 'alice', shared: false }, ME), true);
  assert.equal(canReport({ id: 'c1', owner: 'home', shared: true }, ME), false);
  assert.equal(canReport({ id: 'c1', owner: 'alice', read_only: true }, ME), false);
  assert.equal(canReport({ id: 'c1', space_id: 'ws_x', author: 'alice' }, ME), true);
  assert.equal(canReport({ id: 'c1', space_id: 'ws_x', author: 'bob' }, ME), false);
  assert.equal(canReport({ id: 'c1', space_id: 'ws_x', author: null }, ME), false);
  assert.equal(canReport(null, ME), false);
});

test('path and body', () => {
  assert.equal(feedbackPath('c 1', 'm/2'), '/v1/history/conversations/c%201/messages/m%2F2/feedback');
  assert.deepEqual(feedbackBody('  il  valore\nè sbagliato '), { note: 'il valore è sbagliato' });
  assert.equal(feedbackBody('x'.repeat(400)).note.length, 300);
  assert.deepEqual(feedbackBody(null), { note: '' });
});

test('view: none, pending, done with verdict and ticket, unknown values tamed', () => {
  assert.equal(feedbackView({ feedback: null }).state, 'none');
  const q = feedbackView({ feedback: { status: 'queued', note: 'n' } });
  assert.equal(q.state, 'queued'); assert.equal(pending(q), true);
  const d = feedbackView({ feedback: { status: 'done', verdict: {
    what_went_wrong: 'W', cause: 'C', evidence: ['e1', '', 'e2'], category: 'timeout', severity: 'high',
    confidence: 'weird', fix: 'F' }, ticket: { key: 'ACME-7', id: 'tk_1', space_id: 'ws_x', project_id: 'p1' } } });
  assert.equal(pending(d), false);
  assert.deepEqual(d.verdict, { whatWentWrong: 'W', cause: 'C', evidence: ['e1', 'e2'], category: 'timeout',
    severity: 'high', confidence: 'low', fix: 'F' });
  assert.deepEqual(d.ticket, { key: 'ACME-7', spaceId: 'ws_x', projectId: 'p1' });
  const s = feedbackView({ feedback: { status: 'done', verdict: { category: '??' }, ticket_skipped: 'no_project' } });
  assert.equal(s.verdict.category, 'reasoning'); assert.equal(s.ticketSkipped, 'no_project'); assert.equal(s.ticket, null);
});

test('settings menu: none first, then the projects of each work space, archived skipped', () => {
  const c = feedbackProjectChoices([
    { space: { id: 'ws_a', name: 'Acme' }, projects: [{ id: 'p1', name: 'ERI' }, { id: 'p2', name: 'Old', status: 'archived' }] },
    { space: { id: 'ws_b' }, projects: [] }, null]);
  assert.deepEqual(c, [{ id: '', label: null }, { id: 'ws_a/p1', label: 'Acme › ERI' }]);
});

test('every category and level has a label in both languages', () => {
  for (const f of ['it', 'en']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${f}.json`, import.meta.url), 'utf8'));
    const fb = j.tab.chat.feedback;
    for (const k of ['retrieval', 'tool_error', 'timeout', 'reasoning', 'prompt', 'ux', 'data']) assert.ok(fb.category[k], `${f} ${k}`);
    for (const k of ['low', 'medium', 'high']) assert.ok(fb.level[k], `${f} ${k}`);
  }
});
