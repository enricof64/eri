// SPDX-License-Identifier: MPL-2.0
/**
 * How a person is NAMED on the contacts page: the nickname ("Auntie", "Boss") with the real name, or the other way round.
 *
 * The nickname is the vCard `NICKNAME` of the card (the same property the phone's address book and DAVx5 use), so it is on
 * every list row and on the detail (`nickname`, next to `first_name` and `last_name`). Both words find the person.
 * Which one is the main label is a per-device display preference (default: the nickname first, the real name below).
 * Pure functions: no DOM, no storage, no clock.
 */

export const PREF_KEY = 'eri.people.nicknameFirst';

const fold = (s) => String(s == null ? '' : s).normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** `First Last` from the separate fields, else the composed name without the «(Nickname)» the service appends. */
export function realName(c) {
  const x = c || {};
  const parts = `${x.first_name || ''} ${x.last_name || ''}`.replace(/\s+/g, ' ').trim();
  if (parts) return parts;
  return String(x.complete_name || x.name || '').replace(/\s*\([^)]*\)\s*$/u, '').trim();
}

/** `{main, sub}`: what to print as the name and, under it, the other name (empty when there is no nickname). */
export function labels(c, nicknameFirst = true) {
  const nick = String((c || {}).nickname || '').trim();
  const real = realName(c);
  if (!nick || fold(nick) === fold(real)) return { main: real || nick || '', sub: '' };
  // a nickname that only repeats the first name («Nova» on «Nova Example») would print the same word twice: the real name alone says it
  if (fold(nick) === fold(((c || {}).first_name || '').trim()) && real) return { main: real, sub: '' };
  return nicknameFirst ? { main: nick, sub: real } : { main: real, sub: nick };
}

/** Does `query` (any case, any accents) name this person by the nickname or the real name? An empty query matches. */
export function matches(c, query) {
  const q = fold(query).trim();
  if (!q) return true;
  const x = c || {};
  return fold([x.nickname, x.first_name, x.last_name, x.name, x.complete_name].join(' ')).includes(q);
}

/** The stored preference: true (nickname first) unless the person flipped it. */
export function readPref(storage) {
  try { return storage.getItem(PREF_KEY) !== '0'; } catch { return true; }
}

export function writePref(storage, nicknameFirst) {
  try { storage.setItem(PREF_KEY, nicknameFirst ? '1' : '0'); } catch { /* no storage: the choice lasts until the page closes */ }
}
