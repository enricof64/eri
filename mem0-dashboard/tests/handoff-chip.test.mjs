// SPDX-License-Identifier: AGPL-3.0-only
// Hand-off chip and board links (SPEC §434): the model, the links, the strings.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { pick, indexByTicket, chipOf, chipsOn, boardPath, agentPath, parseBoardLink, boardKey, STATUSES, TONES, BOARD_TAB } from '../js/work/handoff-chip-model.js';
import { withAgent } from '../js/tabs/lavagna-agente-model.js';

const WS = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0';
const A = (id, ticket, assignee, status, at) => ({ id, ticket_id: ticket, assignee, status, updated_at: at, mode: 'work' });

test('only the server flag turns chips on', () => {
  assert.equal(chipsOn({ handoff_record: true }), true);
  assert.equal(chipsOn({}), false);
  assert.equal(chipsOn(null), false);
});

test('a live hand-off wins over a newer finished one; cancelled never shows', () => {
  const rows = [A('1', 't', 'a', 'done', '2026-11-21'), A('2', 't', 'b', 'blocked', '2026-11-19'), A('3', 't', 'c', 'cancelled', '2026-11-22')];
  assert.equal(pick(rows).assignee, 'b');
  assert.equal(pick([rows[0], rows[2]]).assignee, 'a');
  assert.equal(pick([rows[2]]), null);
  assert.equal(pick(null), null);
});

test('index by ticket: tickets without a record are simply absent', () => {
  const ix = indexByTicket([A('1', 't1', 'a', 'running', '1'), A('2', 't2', 'b', 'cancelled', '2'), { id: 'x' }, null]);
  assert.deepEqual(Object.keys(ix), ['t1']);
});

test('the chip: name when known, unknown status is waiting, no assignee no chip', () => {
  assert.deepEqual(chipOf(A('1', 't', 'a', 'running', '1'), { a: 'Ada' }), { agent: 'a', name: 'Ada', status: 'running', mode: 'work' });
  assert.equal(chipOf(A('1', 't', 'a', 'weird', '1'), {}).status, 'queued');
  assert.equal(chipOf(A('1', 't', 'a', 'weird', '1'), {}).name, '');
  assert.equal(chipOf(null, {}), null);
  assert.deepEqual(STATUSES.filter(s => !TONES[s]), []);
});

test('board and agent links: plain ids only, both ways', () => {
  assert.equal(boardPath(WS, 'abc123'), `/?space=${WS}&board=abc123`);
  assert.equal(boardPath(WS, 'x&y=1'), null);
  assert.equal(boardPath('', 'abc'), null);
  assert.equal(agentPath('abc123'), '/?studio=agents&focus=abc123');
  assert.equal(agentPath('a b'), null);
  assert.deepEqual(parseBoardLink(`?space=${WS}&board=abc`), { sid: WS, agent: 'abc' });
  assert.equal(parseBoardLink('?board=abc'), null);      // a board is per space
  assert.equal(parseBoardLink(`?space=${WS}`), null);
  assert.equal(boardKey('../x', 'a'), null);
  assert.equal(BOARD_TAB, 'lavagna-agente');
});

test('an agent named by a link is kept on the board picker even with no hand-off', () => {
  assert.deepEqual(withAgent([{ id: 'a', open: 1, total: 1 }], 'b', { b: 'Bo' }).map(x => x.id), ['a', 'b']);
  assert.equal(withAgent([], 'ghost', {}).length, 0);        // an unknown id is not invented
  assert.equal(withAgent([{ id: 'a', open: 0, total: 0 }], 'a', { a: 'A' }).length, 1);
});

test('strings: en and it, same placeholders, the word VPN never Tailscale', () => {
  const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  const it = JSON.parse(readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8'));
  const ph = s => (String(s).match(/\{\w+\}/g) || []).sort().join();
  for (const k of ['agent_unknown', 'chip', 'chip_label']) {
    assert.ok(en.work.handoff[k] && it.work.handoff[k], k);
    assert.equal(ph(en.work.handoff[k]), ph(it.work.handoff[k]), k);
  }
  for (const s of STATUSES) assert.ok(en.work.handoff.status[s] && it.work.handoff.status[s], s);
  assert.ok(en.agentboard.open_agent && it.agentboard.open_agent && en.tab.chat.roster.board && it.tab.chat.roster.board);
  assert.ok(!/tailscale/i.test(JSON.stringify([en.work.handoff, it.work.handoff])));
});
