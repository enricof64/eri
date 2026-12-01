// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §144: the card of an ERI Code session started from the chat.
import test from 'node:test';
import assert from 'node:assert/strict';

import { applyStep, codeTaskRow, groupSteps } from '../js/chat/steps.js';

const SID = '0123456789abcdef0123456789abcdef';
const WS = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0';
const card = { id: 'codetask-0123456789ab', kind: 'code_task', task_id: '0123456789ab', state: 'approval',
  name: 'Acme', text: 'Aggiorna le dipendenze', mode: 'semi_auto', space: WS, status: 'ok', live: true };

test('a code_task step is kept live and becomes a «codetask» row', () => {
  let list = applyStep([], card);
  assert.equal(list.length, 1);
  // the same id replaces it: approval → running with its session
  list = applyStep(list, { ...card, state: 'running', session: SID });
  assert.equal(list.length, 1);
  const rows = groupSteps(list);
  assert.deepEqual(rows, [{ type: 'codetask', key: card.id, state: 'running', project: 'Acme',
    task: 'Aggiorna le dipendenze', mode: 'semi_auto', session: SID, space: WS, url: '' }]);
});

test('only well-formed sessions, spaces and https PR links survive', () => {
  assert.equal(codeTaskRow({ ...card, state: 'weird' }), null);
  assert.equal(codeTaskRow({ ...card, kind: 'tool' }), null);
  const r = codeTaskRow({ ...card, state: 'done', session: '../x', space: 'personal:a',
    url: 'javascript:alert(1)' });
  assert.equal(r.session, '');
  assert.equal(r.space, '');
  assert.equal(r.url, '');
  const ok = codeTaskRow({ ...card, state: 'done', session: SID, url: 'https://github.test/acme/app/pull/9' });
  assert.equal(ok.url, 'https://github.test/acme/app/pull/9');
  for (const st of ['approval', 'running', 'done', 'failed', 'denied', 'expired', 'cancelled'])
    assert.equal(codeTaskRow({ ...card, state: st }).state, st);
});
