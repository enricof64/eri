// SPDX-License-Identifier: AGPL-3.0-only
// «+» on Projects always makes a plain project (a chat folder), even inside a work space:
// the Work space of a project is opened later, from the project itself.
// `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

test('project-new opens the plain project form whatever the view', () => {
  const ev = read('../js/chat/page/events.js');
  const m = ev.match(/case 'project-new':[^\n]*\n([\s\S]*?)break;/);
  assert.ok(m, 'project-new case exists');
  assert.match(m[1], /projectForm\(null\)/);
  assert.doesNotMatch(m[1], /viewSpace|workProjectForm/);
});

test('the work-project-only form is gone', () => {
  assert.doesNotMatch(read('../js/chat/page/boot.js'), /workProjectForm/);
  assert.doesNotMatch(read('../js/chat/page/events.js'), /workProjectForm/);
});

test('one project page: the visibility chip is the same for a project with a Work space', () => {
  const src = read('../js/chat/project-page.js');
  const fn = src.slice(src.indexOf('export function visibilityOf'), src.indexOf('export function bodyHtml'));
  assert.doesNotMatch(fn, /space_id/);
  assert.match(fn, /page_private/);
});
