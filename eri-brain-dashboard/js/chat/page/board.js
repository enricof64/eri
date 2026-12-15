// SPDX-License-Identifier: MPL-2.0
// The chat board in the page (SPEC §915.7): keeps the latest snapshot of each board (live from `board_update`
// events, or from `GET /v1/app/tasks-bg/{id}` when a chat is reopened) and runs its three controls. It imports only
// board-card.js, so the message renderer can use it without a cycle: the page registers what it needs (`setHost`).
import { newer } from '../board-card.js';

let host = { call: async () => { throw new Error('board host not set'); }, currentId: () => '', redraw: () => {} };
let queued = 0;
const boards = {};          // board id → {snap, at}
/** The page lends its request function (it adds the work space), the open chat's id and how to redraw. */
export const setHost = h => { host = { ...host, ...h }; };
// redraws are coalesced: a board can announce several changes a second
function scheduleRedraw() {
  if (queued) return;
  queued = setTimeout(() => { queued = 0; host.redraw(); }, 120);
}

export const boardFor = id => boards[id] || null;

/** Keep `snap` when it is newer than what is stored; true when something changed. */
export function remember(id, snap) {
  const prev = boards[id]?.snap || null;
  const next = newer(prev, snap);
  if (next === prev) return false;
  boards[id] = { snap: next, at: Date.now() };
  return true;
}

/** `conversation_updated` with reason `board_update`: redraw only when it is the chat on screen. */
export function onBoardUpdate(msg) {
  const id = msg.board_id || msg.board?.id;
  if (!id || !msg.board) return;
  if (remember(id, msg.board) && msg.conversation_id === host.currentId()) scheduleRedraw();
}

const asked = new Set();
const gone = new Set();
/** A stored board entry whose snapshot this page does not have yet (chat reopened): fetch it once. */
export function requestBoard(id) {
  if (!id || boards[id] || asked.has(id) || gone.has(id)) return;
  asked.add(id);
  host.call(`/v1/app/tasks-bg/${encodeURIComponent(id)}`).then(r => {
    if (r && r.board && remember(id, r.board)) scheduleRedraw();
    else if (r && !r.board) gone.add(id);          // a task with no board: not ours to draw
  }).catch(e => {
    // 404: the task is gone (or not this person's): the stored text stays. Anything else: try again on a later draw.
    if (e && e.status === 404) gone.add(id);
    const timer = setTimeout(() => asked.delete(id), 15000);
    timer?.unref?.();
  });
}

/** A board still running when something else of the chat changed (its answer came in): read it again, in case an event was missed. */
export function refreshLive() {
  for (const [id, b] of Object.entries(boards)) {
    if (!['planning', 'running', 'synthesizing'].includes(b.snap?.state)) continue;
    host.call(`/v1/app/tasks-bg/${encodeURIComponent(id)}`).then(r => { if (r && r.board && remember(id, r.board)) scheduleRedraw(); }).catch(() => {});
  }
}

async function post(path, id) {
  try {
    const r = await host.call(`/v1/app/tasks-bg/${encodeURIComponent(id)}${path}`, { method: 'POST', body: {} });
    if (r && r.board) remember(id, r.board);
  } catch { /* the next event or reload shows the real state */ }
  scheduleRedraw();
}

export const stopBoard = id => post('/cancel', id);
export const startBoard = id => post('/board/start', id);
export const stopCard = (id, cardId) => post(`/board/cards/${encodeURIComponent(cardId)}/stop`, id);

/** Test seam. */
export function resetBoards() { for (const k of Object.keys(boards)) delete boards[k]; asked.clear(); gone.clear(); }
