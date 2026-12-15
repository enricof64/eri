// SPDX-License-Identifier: MPL-2.0
// SPEC §915.7: the chat board card model and markup. Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
const { boardModel, boardCardHtml, headline, newer, isOpen, toggleOpen } = await import('../js/chat/board-card.js');

const card = (o = {}) => ({ id: 'k1', n: 1, title: 'Tax A', state: 'todo', waiting: false, deps: [], executor: { kind: 'model' },
  result_short: '', sources: [], error: null, elapsed_s: 0, attempts: 0, approvals: [], ...o });
const snap = (o = {}, cards = [card()]) => ({ id: 'bg_1', rev: 3, state: 'running', source: 'person', limits: { cards: 6, parallel: 3 },
  done: 0, total: cards.length, cards, ...o });

test('model: states, waiting for a place, elapsed ticks from the snapshot, finished keeps its own time', () => {
  const m = boardModel(snap({}, [card({ state: 'doing', elapsed_s: 4 }), card({ id: 'k2', n: 2, state: 'doing', waiting: true }),
    card({ id: 'k3', n: 3, state: 'done', elapsed_s: 9.5, result_short: 'ok' })]), 10_000, { at: 7_000 });
  assert.deepEqual(m.cards.map(c => c.view), ['doing', 'waiting', 'done']);
  assert.equal(m.cards[0].elapsed, 7000); assert.ok(m.cards[0].ticking);
  assert.equal(m.cards[1].elapsed, null); assert.equal(m.cards[2].elapsed, 9500); assert.ok(!m.cards[2].ticking);
  assert.equal(m.running, 1);
});

test('stop is offered for open cards of a live board only; a stopped board offers nothing', () => {
  const live = boardModel(snap({}, [card({ state: 'todo' }), card({ id: 'k2', state: 'doing' }), card({ id: 'k3', state: 'done' })]));
  assert.deepEqual(live.cards.map(c => c.canStop), [true, true, false]); assert.ok(live.canStopAll);
  const synth = boardModel(snap({ state: 'synthesizing' }));
  assert.ok(!synth.canStopAll && !synth.cards[0].canStop);
  const done = boardModel(snap({ state: 'stopped' }, [card({ state: 'blocked', error: { code: 'cancelled', text: 'Stopped' } })]));
  assert.ok(!done.canStopAll && !done.cards[0].canStop && !done.live);
});

test('planning shows «Start now»; running does not', () => {
  assert.ok(boardModel(snap({ state: 'planning' })).canStart);
  assert.ok(!boardModel(snap()).canStart);
  assert.ok(boardCardHtml(snap({ state: 'planning' })).includes('data-board-start="bg_1"'));
  assert.ok(!boardCardHtml(snap()).includes('data-board-start'));
});

test('approval: pending while its card is in the chat; afterwards how it ended, or «no longer waiting» when unknown', () => {
  const s = snap({}, [card({ state: 'done', approvals: ['ap_1'] })]);
  assert.equal(boardModel(s, 0, { pending: ['ap_1'] }).cards[0].approval, 'pending');
  for (const st of ['done', 'failed', 'denied', 'expired', 'cancelled']) {
    assert.equal(boardModel(s, 0, { outcomes: { ap_1: st } }).cards[0].approval, st);
  }
  // not pending and no outcome entry yet (the list is still loading, or the entry is not in this page): never claims an answer
  assert.equal(boardModel(s, 0, { pending: [] }).cards[0].approval, 'unknown');
  assert.equal(boardModel(s, 0, { outcomes: { ap_1: 'weird' } }).cards[0].approval, 'unknown');
  assert.equal(boardModel(snap({}, [card({ state: 'done' })])).cards[0].approval, '');
});

test('newer: the higher rev wins, an older or malformed snapshot never replaces', () => {
  const a = snap({ rev: 5 }), b = snap({ rev: 4 });
  assert.equal(newer(a, b), a); assert.equal(newer(b, a), a); assert.equal(newer(null, a), a);
  assert.equal(newer(a, null), a); assert.equal(newer(a, { rev: 9 }), a);
});

test('headline: progress while running, one line once finished', () => {
  assert.equal(headline(boardModel(snap({ done: 1, total: 3 }, [card({ state: 'doing' }), card({ id: 'k2', state: 'done' }), card({ id: 'k3' })]))).includes('tab.chat.chatboard.running'), true);
  const fin = headline(boardModel(snap({ state: 'done', done: 2, total: 3 }, [card({ state: 'done' }), card({ id: 'k2', state: 'done' }), card({ id: 'k3', state: 'blocked' })])));
  assert.ok(fin.includes('tab.chat.chatboard.failed'));
});

test('open while live, collapsed when finished, the person\'s own choice wins', () => {
  const live = boardModel(snap({ id: 'o1' })), fin = boardModel(snap({ id: 'o2', state: 'done' }));
  assert.ok(isOpen(live) && !isOpen(fin));
  toggleOpen(fin); assert.ok(isOpen(fin));
  assert.ok(!boardCardHtml(snap({ id: 'o3', state: 'done' })).includes('chat-board-cards'));
  assert.ok(boardCardHtml(snap({ id: 'o4' })).includes('chat-board-cards'));
});

test('markup escapes titles and results, carries the stop controls, state is text', () => {
  const html = boardCardHtml(snap({ id: 'e1' }, [card({ title: 'A<b>', state: 'doing', result_short: '<i>x</i>' })]));
  assert.ok(!html.includes('A<b>') && !html.includes('<i>x</i>'));
  assert.ok(html.includes('data-board-stop="e1"') && html.includes('data-board-stop-card="k1"'));
  assert.ok(html.includes('tab.chat.chatboard.card_doing'));
  assert.equal(boardCardHtml(null), '');
});

test('page store: board_update keeps the highest rev; a stale event is ignored', async () => {
  const B = await import('../js/chat/page/board.js');
  B.resetBoards();
  B.onBoardUpdate({ conversation_id: 'c1', board_id: 'bg_9', rev: 4, board: snap({ id: 'bg_9', rev: 4 }) });
  B.onBoardUpdate({ conversation_id: 'c1', board_id: 'bg_9', rev: 2, board: snap({ id: 'bg_9', rev: 2 }) });
  assert.equal(B.boardFor('bg_9').snap.rev, 4);
  B.onBoardUpdate({ conversation_id: 'c1', board_id: 'bg_9', rev: 5, board: snap({ id: 'bg_9', rev: 5, state: 'done' }) });
  assert.equal(B.boardFor('bg_9').snap.state, 'done');
  B.onBoardUpdate({ conversation_id: 'c1', board_id: 'bg_8' });            // no snapshot: nothing stored
  assert.equal(B.boardFor('bg_8'), null);
});

test('page store: a board that was asked for before the page was ready is asked again, not marked gone', async () => {
  const B = await import('../js/chat/page/board.js');
  B.resetBoards();
  B.requestBoard('bg_7');                       // default host: no request function yet → it rejects, the id is not poisoned
  await new Promise(r => setTimeout(r, 5));
  let asked = 0;
  B.setHost({ call: async () => { asked++; return { id: 'bg_7', board: snap({ id: 'bg_7' }) }; }, currentId: () => 'c1', redraw() {} });
  B.resetBoards();
  B.requestBoard('bg_7');
  await new Promise(r => setTimeout(r, 5));
  assert.equal(asked, 1); assert.ok(B.boardFor('bg_7'));
});
