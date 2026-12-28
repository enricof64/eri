// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { listHtml, previewHtml, forgetHtml } from '../js/people/duplicates-ui.js';
import { duplicateCandidates } from '../js/people/duplicates.js';
import { peopleH } from './_people-h.mjs';

const h = peopleH('en');
const rows = [{ id: 1, name: 'Nova', first_name: 'Nova', nickname: 'Nova' }, { id: 2, name: 'Nova Example', first_name: 'Nova', last_name: 'Example', nickname: 'Nova' },
  { id: 3, name: 'Test Nova', first_name: 'Test', last_name: 'Nova' }, { id: 4, name: '<b>Zed</b>', first_name: 'Zed' }];

test('the list gives each group its reasons, the richest card checked first, and a hint on test cards', () => {
  const groups = duplicateCandidates(rows);
  const html = listHtml(h, { groups, placeholders: rows.filter((r) => r.name.startsWith('Test')) });
  assert.match(html, /Its name is the other card/);
  assert.match(html, /value="2"[^>]*checked/);
  assert.match(html, /Looks like a test card/);
  assert.match(html, /Delete this contact/);
  assert.doesNotMatch(html, /<b>Zed/);
});

test('the preview shows both cards side by side, the service counts and says there is no undo', () => {
  const a = { contact: { complete_name: 'Nova Example', nickname: 'Nova' }, fields: [{ type: 'phone', value: '+1 555 010 0111' }], notes: [{}] };
  const b = { contact: { complete_name: 'Nova <i>x</i>', nickname: 'Nova' }, fields: [], notes: [] };
  const html = previewHtml(h, { keepDetail: a, dropDetail: b, report: { moved: { notes: 0, interactions: 2, commitments: 1, relations: 0, tags: 1 }, card: { phones_added: 0, emails_added: 1 } } });
  assert.match(html, /Moves 0 notes, 2 timeline entries, 1 commitments/);
  assert.match(html, /no undo/);
  assert.match(html, /Merge these two cards/);
  assert.doesNotMatch(html, /<i>x/);
});

test('deleting a test card asks first and names the card', () => {
  assert.match(forgetHtml(h, { name: 'Test Nova' }), /Delete Test Nova for good\?/);
});
