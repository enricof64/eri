// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail keyboard (SPEC §941.6.5), the read-only subset: `j`/`k` next/previous, `Enter`/`o` open, `Esc` back, `u` back to
 * the list, `/` search, `g i` go to the Inbox, `?` the shortcut sheet. Write shortcuts (reply, archive, star, trash) are
 * slice 3. Pure: `keyAction(ev, seq)` returns `{ action, seq }`; the caller owns the one-key memory for `g`.
 */
export const SHORTCUTS = [
  { keys: 'j / k', action: 'next-prev' }, { keys: 'Enter / o', action: 'open' }, { keys: 'Esc', action: 'back' },
  { keys: 'u', action: 'list' }, { keys: '/', action: 'search' }, { keys: 'g i', action: 'inbox' }, { keys: '?', action: 'help' },
];

/** Is the key meant for a text field? Then it is never a shortcut. */
export function typing(target) {
  const tag = String((target && target.tagName) || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || !!(target && target.isContentEditable);
}

export function keyAction(ev, seq = '') {
  if (!ev || ev.ctrlKey || ev.metaKey || ev.altKey || typing(ev.target)) return { action: null, seq: '' };
  const k = ev.key;
  if (seq === 'g') return { action: k === 'i' ? 'inbox' : null, seq: '' };
  switch (k) {
    case 'j': return { action: 'next', seq: '' };
    case 'k': return { action: 'prev', seq: '' };
    case 'Enter': case 'o': return { action: 'open', seq: '' };
    case 'Escape': return { action: 'back', seq: '' };
    case 'u': return { action: 'list', seq: '' };
    case '/': return { action: 'search', seq: '' };
    case '?': return { action: 'help', seq: '' };
    case 'g': return { action: null, seq: 'g' };
    default: return { action: null, seq: '' };
  }
}
