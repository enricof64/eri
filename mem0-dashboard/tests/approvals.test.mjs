// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the in-chat approval cards (SPEC §26.3):
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  cleanCard, applyCard, actionable, countdown, stateKey, details, pinned, outcomeEvents, outcomeIcon,
  confirmCopy, noteView, noteFirstLine,
} from '../js/chat/approvals.js';

const ID = 'a'.repeat(32);
const NONCE = 'b'.repeat(32);
const NOW = 1_000_000;

test('cleanCard refuses bad ids and keeps the nonce only when valid', () => {
  assert.equal(cleanCard({ id: 'nope' }), null);
  assert.equal(cleanCard(null), null);
  const web = cleanCard({ id: ID, can_approve: false, title: 'ERI vuole fare una prova' });
  assert.equal(web.canApprove, false);
  assert.equal(web.nonce, null);
  const phone = cleanCard({ id: ID, can_approve: true, nonce: NONCE });
  assert.equal(phone.canApprove, true);
  assert.equal(cleanCard({ id: ID, can_approve: true, nonce: 'x' }).canApprove, false);
});

test('updates merge into the same card and never revive the nonce', () => {
  let cards = applyCard([], { id: ID, title: 'T', params_text: 'film: 4', status: 'pending',
    expires: NOW + 90, can_approve: true, nonce: NONCE });
  assert.equal(cards.length, 1);
  assert.ok(actionable(cards[0], NOW));
  assert.equal(countdown(cards[0], NOW), '1:30');
  cards = applyCard(cards, { id: ID, status: 'executed', summary: 'Importati: 4' });
  assert.equal(cards.length, 1);
  assert.equal(cards[0].title, 'T');
  assert.equal(cards[0].paramsText, 'film: 4');
  assert.equal(cards[0].nonce, null);
  assert.equal(actionable(cards[0], NOW), false);
  assert.equal(stateKey(cards[0], NOW), 'executed');
  assert.equal(applyCard(cards, { id: 'bad' }), cards);
});

test('state of a card the web cannot approve is «approve on the phone»', () => {
  const c = cleanCard({ id: ID, status: 'pending', expires: NOW + 10 });
  assert.equal(stateKey(c, NOW), 'phone');
  assert.equal(stateKey(c, NOW + 20), 'expired');
});

test('a final outcome leaves the fixed area (SPEC §26.5): pending and approved stay, the rest drop', () => {
  assert.equal(pinned(null), false);
  assert.equal(pinned({ status: 'pending' }), true);
  assert.equal(pinned({ status: 'approved' }), true);      // approved, still running
  for (const status of ['executed', 'failed', 'denied', 'expired', 'cancelled']) {
    assert.equal(pinned({ status }), false);
  }
  // the exact bug: an `executed` update used to pile up in the fixed area forever
  let cards = applyCard([], { id: ID, title: 'T', status: 'pending', expires: NOW + 90,
    can_approve: true, nonce: NONCE });
  cards = applyCard(cards, { id: ID, status: 'executed', summary: 'Importati: 4' });
  assert.deepEqual(cards.filter(pinned), []);
});

test('outcomeEvents: a debounced batch lists every outcome, else the single event', () => {
  assert.deepEqual(outcomeEvents(null), []);
  assert.deepEqual(outcomeEvents({}), []);
  assert.deepEqual(outcomeEvents({ event: 'not an object' }), []);
  const ev = { status: 'executed', title: 'Fatto: x' };
  assert.deepEqual(outcomeEvents({ event: ev }), [ev]);
  const batch = [ev, { status: 'failed' }];
  assert.deepEqual(outcomeEvents({ event: ev, approvals: batch }), batch);   // approvals wins
  assert.deepEqual(outcomeEvents({ event: ev, approvals: [] }), [ev]);       // empty list: fall back
});

test('outcomeIcon: a check mark unless the outcome failed', () => {
  assert.equal(outcomeIcon('executed'), 'task_alt');
  assert.equal(outcomeIcon(undefined), 'task_alt');
  assert.equal(outcomeIcon('failed'), 'error');
  assert.equal(outcomeIcon('denied'), 'block');
  assert.equal(outcomeIcon('expired'), 'schedule');
  assert.equal(outcomeIcon('cancelled'), 'cancel');
});

test('confirmCopy: the modal text comes from the server fields, only while actionable', () => {
  assert.equal(confirmCopy(null), null);
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW + 10 }), null);      // web cannot approve
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW + 10, canApprove: true, nonce: 'x' }), null);
  assert.equal(confirmCopy({ id: ID, status: 'executed', canApprove: true, nonce: NONCE }), null);  // already decided
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW - 1, canApprove: true, nonce: NONCE }), null); // expired
  const c = { id: ID, status: 'pending', expires: NOW + 60, canApprove: true, nonce: NONCE,
              title: 'ERI vuole riavviare litellm', paramsText: 'container: litellm' };
  assert.deepEqual(confirmCopy(c, NOW), { action: 'ERI vuole riavviare litellm', params: 'container: litellm' });
  // no title: the parameters alone are enough to state the action
  assert.deepEqual(confirmCopy({ ...c, title: '' }, NOW), { action: 'container: litellm', params: 'container: litellm' });
});

test('technical details are pretty JSON, plain text as is', () => {
  assert.equal(details('{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('[Libreria · importa]\n{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('fatto'), 'fatto');
  assert.equal(details(''), '');
});

// ── batch decision and compact outcomes (SPEC §312) ─────────────────────────
import {
  layout, syncSelection, toggleSelection, setAll, batchRequest, applyBatchResults, newBatchId,
  outcomeRow, sortOutcomeRows, outcomeCounts, cleanDisplay, errorKey, BATCH_MAX,
} from '../js/chat/approvals.js';

const GID = 'c'.repeat(32);
const mk = (n, extra = {}) => cleanCard({
  id: n.toString(16).padStart(32, '0'), title: `Request book ${n}`, params_text: `title: Book ${n}`,
  status: 'pending', expires: NOW + 600, can_approve: true, nonce: NONCE, group_id: GID,
  group_title: 'Request book', fingerprint: 'f'.repeat(16), ...extra,
});

test('cards of one group become ONE group, others stay single (old servers: no group_id)', () => {
  const cards = [mk(1), mk(2), mk(3, { risk: 'higher' }), cleanCard({ id: ID, status: 'pending', expires: NOW + 60, can_approve: true, nonce: NONCE })];
  const l = layout(cards, NOW);
  assert.deepEqual(l.map(x => x.type), ['group', 'single']);
  assert.equal(l[0].cards.length, 3);
  assert.equal(l[0].title, 'Request book');
  // one member only, no fingerprint, or not actionable: single cards
  assert.deepEqual(layout([mk(1)], NOW).map(x => x.type), ['single']);
  assert.deepEqual(layout([mk(1, { fingerprint: '' }), mk(2, { fingerprint: '' })], NOW).map(x => x.type), ['single', 'single']);
  assert.deepEqual(layout([mk(1, { can_approve: false }), mk(2)], NOW).map(x => x.type), ['single', 'single']);
  assert.deepEqual(layout([mk(1), mk(2, { status: 'approved' })], NOW).map(x => x.type), ['single', 'single']);
});

test('selection: all selected except higher risk; select all never adds a higher one', () => {
  const cards = [mk(1), mk(2), mk(3, { risk: 'higher' })];
  let sel = syncSelection(null, cards);
  assert.deepEqual([...sel.on].sort(), [cards[0].id, cards[1].id].sort());
  sel = toggleSelection(sel, cards[0].id);
  assert.equal(sel.on.has(cards[0].id), false);
  sel = syncSelection(sel, [...cards, mk(4)]);                // a new member joins: selected, the person's choice kept
  assert.equal(sel.on.has(cards[0].id), false);
  assert.equal(sel.on.has(mk(4).id), true);
  assert.deepEqual([...setAll(sel, cards, true).on].sort(), [cards[0].id, cards[1].id].sort());
  assert.equal(setAll(sel, cards, false).on.size, 0);
  sel = toggleSelection(sel, cards[2].id);                    // explicit tick of the higher one
  const req = batchRequest({ id: GID, cards }, sel, 'approve', 'b12345678');
  const hi = req.items.find(i => i.id === cards[2].id);
  assert.equal(hi.confirm_higher, true);
  assert.equal(req.items.find(i => i.id === cards[1].id).confirm_higher, undefined);
});

test('batch request: approve = selected only, deny = all, empty/oversize = null', () => {
  const cards = [mk(1), mk(2)];
  const g = { id: GID, cards };
  const sel = { on: new Set([cards[1].id]), seen: new Set() };
  const a = batchRequest(g, sel, 'approve', newBatchId());
  assert.deepEqual(a.items.map(i => i.id), [cards[1].id]);
  assert.equal(a.items[0].fingerprint, 'f'.repeat(16));
  assert.equal(a.items[0].nonce, NONCE);
  assert.equal(a.group_id, GID);
  assert.match(a.batch_id, /^[A-Za-z0-9_-]{8,64}$/);
  assert.equal(batchRequest(g, syncSelection(null, []), 'approve', 'b12345678'), null);
  assert.equal(batchRequest(g, sel, 'deny', 'b12345678').items.length, 2);
  const big = { id: GID, cards: Array.from({ length: BATCH_MAX + 1 }, (_, i) => mk(i + 1)) };
  assert.equal(batchRequest(big, null, 'deny', 'b12345678'), null);
});

test('per-item results move cards on; errors stay pending with a code', () => {
  const cards = [mk(1), mk(2), mk(3), mk(4)];
  const r = applyBatchResults(cards, [
    { id: cards[0].id, result: 'approved', status: 'approved' },
    { id: cards[1].id, result: 'expired' },
    { id: cards[2].id, result: 'error', code: 'changed' },
    { id: cards[3].id, result: 'already_decided', status: 'denied' },
  ]);
  assert.deepEqual(r.cards.map(c => c.status), ['approved', 'expired', 'pending', 'denied']);
  assert.equal(r.cards[0].nonce, null);
  assert.equal(r.cards[2].errorCode, 'changed');
  assert.deepEqual(r.counts, { approved: 1, expired: 1, error: 1, already_decided: 1 });
  assert.deepEqual(r.failed, [{ id: cards[2].id, code: 'changed' }]);
  assert.equal(errorKey('changed'), 'changed');
  assert.equal(errorKey('weird'), 'error');
});

test('compact outcome rows: requested is not done, failures first, counts in order', () => {
  const ok = outcomeRow({ approval_id: 'x', status: 'executed', title: 'Done: request', summary: 'queued',
    display: { summary: 'Search started on the indexers', status: 'requested', fields: [{ label: 'Title', value: 'Harbor Lights' }] },
    result: '{"esito":"richiesto"}' });
  assert.equal(ok.status, 'requested');
  assert.equal(ok.summary, 'Search started on the indexers');
  assert.deepEqual(ok.fields, [{ label: 'Title', value: 'Harbor Lights' }]);
  assert.match(ok.tech, /"esito": "richiesto"/);
  const old = outcomeRow({ status: 'executed', title: 'T', summary: 'S' });
  assert.deepEqual([old.status, old.summary, old.fields], ['done', 'S', []]);
  const rows = [old, outcomeRow({ status: 'expired' }), outcomeRow({ status: 'failed', summary: 'no luck' }), ok];
  assert.deepEqual(sortOutcomeRows(rows).map(r => r.status), ['failed', 'expired', 'requested', 'done']);
  assert.deepEqual(outcomeCounts(rows), [['failed', 1], ['expired', 1], ['requested', 1], ['done', 1]]);
  assert.equal(cleanDisplay(null), null);
  assert.equal(cleanDisplay({ status: 'weird', fields: [{ label: 'a', value: 1 }, { value: 'no label' }] }).fields.length, 1);
});

test('SPEC §393: the mcp_approval note hides behind its outcome card, else keeps one line', () => {
  const note = { id: 'n1', role: 'assistant', kind: 'mcp_approval', approval_id: ID,
    content: 'Done: Create the collection\n\n{"id":"x","titles":["A"]}' };
  const outcome = { id: 'o1', role: 'user', kind: 'approval_outcome', event: { approval_id: ID } };
  const batch = { id: 'o2', role: 'user', kind: 'approval_outcome', approvals: [{ approval_id: 'z' }, { approval_id: ID }] };
  assert.equal(noteView(note, [note, outcome], []), 'hide');
  assert.equal(noteView(note, [note, batch], []), 'hide');
  assert.equal(noteView(note, [note], [{ id: ID }]), 'hide');
  assert.equal(noteView(note, [note], []), 'trim');
  assert.equal(noteView({ ...note, approval_id: undefined }, [note, outcome], []), 'trim');
  assert.equal(noteView({ id: 'a', role: 'assistant', kind: 'message', content: 'hi' }, [outcome], []), null);
  assert.equal(noteView({ ...outcome }, [outcome], []), null);
  assert.equal(noteFirstLine(note.content), 'Done: Create the collection');
});
