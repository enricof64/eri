// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §21.8: the project form picks an icon, and an edit can clear it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { PROJECT_ICONS, pickIcon, iconForSave } from '../js/chat/project-look.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

test('a tap picks, a second tap on the same icon clears', () => {
  assert.equal(pickIcon('', '🏠'), '🏠');
  assert.equal(pickIcon('🏠', '💼'), '💼');
  assert.equal(pickIcon('🏠', '🏠'), '');
});

test('an edit sends "" to clear the icon, a new folder sends none', () => {
  assert.equal(iconForSave('🏠', true), '🏠');
  assert.equal(iconForSave('', true), '');
  assert.equal(iconForSave('', false), null);
  assert.ok(PROJECT_ICONS.length >= 12);
});

test('the form has the icon picker and sends the icon', () => {
  const src = read('../js/chat/page/actions.js');
  assert.match(src, /chat-icon-opt/);
  assert.match(src, /body\.icon = iconForSave/);
  assert.match(src, /name="icon"/);
});
