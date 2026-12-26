// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the hash router. Pure: `#/inbox/gmail-a1/th~x` <-> `{ name, mailbox, id }`.
 * Only a destination, an opaque mailbox id and an opaque thread id travel in the hash. NEVER a search text, a filter, a
 * sender or a subject: those live in memory (privacy: URLs end up in history, logs and the Referer of a careless click).
 */

/** The destinations of the sidebar, in order. `icon` names are in fonts/material-symbols.txt. */
export const FOLDERS = [
  { id: 'inbox', icon: 'inbox' },
  { id: 'new-senders', icon: 'person_add' },
  { id: 'starred', icon: 'label' },
  { id: 'snoozed', icon: 'schedule' },
  { id: 'attachments', icon: 'attach_file' },
  { id: 'sent', icon: 'send' },
  { id: 'drafts', icon: 'edit_note' },
  { id: 'archive', icon: 'folder' },
  { id: 'spam', icon: 'flag' },
  { id: 'trash', icon: 'delete' },
];
/** Destinations that show a list of conversations (the others are pages of their own). */
export const LIST_FOLDERS = FOLDERS.map(f => f.id).filter(id => id !== 'new-senders');
export const PAGES = ['search', 'settings', 'agents', 'new-senders', 'legacy'];
export const SETTINGS = ['accounts', 'rules', 'attachments', 'labels', 'signatures', 'templates', 'vacation', 'appearance', 'import'];

const SAFE = /^[\w.:~-]{1,120}$/;
const okId = s => SAFE.test(String(s || ''));
const dec = s => { try { return decodeURIComponent(s); } catch { return ''; } };

/** Anything unknown is the inbox (never a blank page). */
export function parseRoute(hash) {
  const parts = String(hash || '').replace(/^#\/?/, '').split('?')[0].split('/').filter(Boolean).map(dec);
  const name = parts[0] || 'inbox';
  if (name === 'settings') return { name, mailbox: '', id: SETTINGS.includes(parts[1]) ? parts[1] : 'accounts' };
  if (PAGES.includes(name)) return { name, mailbox: '', id: '' };
  if (LIST_FOLDERS.includes(name)) {
    const mailbox = okId(parts[1]) ? parts[1] : '';
    const id = mailbox && okId(parts[2]) ? parts[2] : '';
    return { name, mailbox: id ? mailbox : '', id };
  }
  return { name: 'inbox', mailbox: '', id: '' };
}

export function routeHref(name, mailbox = '', id = '') {
  const n = [...LIST_FOLDERS, ...PAGES].includes(name) ? name : 'inbox';
  if (n === 'settings') return '#/settings/' + (SETTINGS.includes(mailbox) ? mailbox : 'accounts');
  let h = '#/' + n;
  if (LIST_FOLDERS.includes(n) && okId(mailbox) && okId(id)) h += '/' + encodeURIComponent(mailbox) + '/' + encodeURIComponent(id);
  return h;
}

/** The sidebar item a route lights up. */
export const navFor = r => (r.name === 'settings' ? 'settings' : r.name);
