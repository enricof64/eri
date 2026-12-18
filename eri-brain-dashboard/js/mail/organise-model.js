// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, organising a message and writing (SPEC §941.7): which actions the toolbar offers for a mailbox and a selection, the
 * ops the server takes, the undo toast, the assistant's tasks. Pure. Permanent delete does not exist here: «trash» is the most.
 */
/** Can this mailbox be organised from the client (all three conditions are the server's: this only reads what it said)? */
export function canOrganise(box) {
  const w = (box && box.write) || {};
  return !!(w.available && w.enabled);
}

/** Why the toolbar is not shown, as an i18n suffix, or '' when it is. */
export function organiseWhy(box) {
  const w = (box && box.write) || {};
  if (!box || box.owner_kind === 'agent' || !w.supported) return 'unsupported';
  if (!w.operator) return 'operator';
  return w.enabled ? '' : 'off';
}

export const ACTIONS = [
  { id: 'archive', icon: 'inbox', key: 'e' }, { id: 'trash', icon: 'delete', key: '#' }, { id: 'spam', icon: 'flag', key: '!' },
  { id: 'star', icon: 'label', key: 's' }, { id: 'read', icon: 'mail', key: 'I' },
];

/** The op for the toolbar button on `item`: read/star toggle by the item's own state. */
export function opFor(action, item) {
  const flags = (item && item.flags) || [];
  if (action === 'read') return flags.includes('seen') ? 'unread' : 'read';
  if (action === 'star') return flags.includes('flagged') ? 'unstar' : 'star';
  return action;
}

/** The body of `POST …/actions` for one message. */
export const opsFor = (action, item) => [{ op: opFor(action, item), message_ids: [item.id] }];

/** Does this action take the message out of the list being looked at (so the page moves to the next row)? */
export const leavesList = action => ['archive', 'trash', 'spam'].includes(action);

/** What the toast after an action says: the op, how many, how many failed, and whether Undo exists. */
export function toastFacts(op, answer) {
  const a = answer || {};
  return { op, applied: (a.applied || []).length, failed: (a.failed || []).length, undo: a.undo_id || '' };
}

export const ASSIST_TASKS = ['draft', 'options', 'summary', 'polish', 'shorten', 'lengthen', 'translate', 'owed'];
/** Tasks that work on a message or thread (no draft needed) versus on the person's own text. */
export const needsDraft = task => ['polish', 'shorten', 'lengthen', 'translate'].includes(task);
export const needsInstruction = task => task === 'translate';

/** The proposals of the assistant, cleaned for the screen: text only, in order, with where the model runs. */
export function proposalFacts(answer) {
  const a = answer || {};
  return { model: a.model ? { name: String(a.model.name || ''), local: a.model.local !== false } : null,
    items: (a.proposals || []).map(p => ({ kind: p.kind, label: p.label || '', subject: p.subject || '', text: String(p.text || ''), id: p.id || '', threadId: p.thread_id || '', from: p.from || null, date: p.date || '' })) };
}
