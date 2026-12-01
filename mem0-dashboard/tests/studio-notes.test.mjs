// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the Agent Studio notes panel model (SPEC §422): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { editableAgents, linesToText, textToLines, panelState, gaugeText, isDirty, saveBody, journalRow } from '../js/chat/studio-notes-model.js';

const t = (k, v = {}) => `${k}:${JSON.stringify(v)}`;
const VIEW = { enabled: true, version: 7, lines: ['Report week 46: 1,240 visits', 'Check the SEO draft on Monday'],
  gauge: { loaded: 2, total: 2, max: 40, bytes: 61, max_bytes: 4096, not_loaded: 0 },
  journal: [{ at: 1763560000, run: 'run_8', actor: 'agent', summary: '+1 line, -0' }, { at: 1763560100, actor: 'owner', summary: '+0 lines, -1' }] };

test('text and lines round-trip, one fact per line, blanks dropped', () => {
  assert.equal(linesToText(['a', 'b']), 'a\nb');
  assert.deepEqual(textToLines('  a \n\n b\n  \n'), ['a', 'b']);
  assert.deepEqual(textToLines(null), []);
  assert.equal(linesToText(undefined), '');
});

test('panel state: the answer of the server, the newest journal line first', () => {
  const s = panelState(VIEW);
  assert.equal(s.available, true);
  assert.equal(s.version, 7);
  assert.equal(s.journal[0].actor, 'owner');
  assert.equal(s.canUndo, true);
  assert.deepEqual(panelState(null), { available: false });
  assert.equal(panelState({ enabled: false, lines: [], journal: [] }).canUndo, false);
});

test('gauge: «N lines not loaded» only when the budget leaves lines out', () => {
  assert.match(gaugeText(panelState(VIEW), t), /gauge:/);
  const over = panelState({ ...VIEW, gauge: { ...VIEW.gauge, total: 43, loaded: 40, not_loaded: 3 } });
  assert.equal(gaugeText(over, t), 'tab.chat.studio.notes.gauge_over:{"n":3}');
});

test('dirty and save body carry the version the lines were read at', () => {
  const s = panelState(VIEW);
  assert.equal(isDirty(s, linesToText(s.lines)), false);
  assert.equal(isDirty(s, linesToText(s.lines) + '\nnew'), true);
  assert.deepEqual(saveBody(s, 'x\n\ny'), { lines: ['x', 'y'], expected_version: 7 });
});

test('journal row: who, formatted time, summary', () => {
  assert.deepEqual(journalRow({ at: 2, actor: 'undo', summary: 's' }, ms => `T${ms}`), { who: 'undo', at: 'T2000', summary: 's' });
  assert.deepEqual(journalRow({}, () => 'x'), { who: 'agent', at: '', summary: '' });
});

test('editableAgents keeps editable, not archived ones', () => {
  assert.deepEqual(editableAgents([{ id: 'a', name: 'A', editable: true }, { id: 'b', editable: false }, { id: 'c', editable: true, archived: true }, null]),
    [{ id: 'a', name: 'A', emoji: '' }]);
});
