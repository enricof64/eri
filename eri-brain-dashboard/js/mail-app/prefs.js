// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the page preferences. Storage is injected and every access is wrapped: a blocked storage
 * never breaks the page. Only LOOK and BEHAVIOUR words are stored: density, split, keys on/off, the sidebar group
 * state. Never an address, a search, a saved search, a sender list or any text of a message.
 */
export const DENSITIES = ['comfortable', 'compact'];
export const SPLITS = ['right', 'below', 'none'];
const K = { density: 'eri.mail.density', split: 'eri.mail.split', keys: 'eri.mail.keys', hide: 'eri.mail.hide' };

const get = (s, k) => { try { return s ? s.getItem(k) : null; } catch { return null; } };
const put = (s, k, v) => { try { if (s) s.setItem(k, v); } catch { /* the preference is simply not kept */ } };

export function loadPrefs({ local, session } = {}) {
  const d = get(local, K.density), sp = get(local, K.split);
  return {
    density: DENSITIES.includes(d) ? d : 'comfortable',
    split: SPLITS.includes(sp) ? sp : 'right',
    keys: get(local, K.keys) !== '0',          // single-key shortcuts: ON by default, with an off switch (WCAG 2.1.4)
    hidden: get(session, K.hide) === '1',      // «hide senders and subjects» on a shared screen: this tab only
  };
}

export function savePref({ local, session } = {}, key, value) {
  if (key === 'density' && DENSITIES.includes(value)) put(local, K.density, value);
  else if (key === 'split' && SPLITS.includes(value)) put(local, K.split, value);
  else if (key === 'keys') put(local, K.keys, value ? '1' : '0');
  else if (key === 'hidden') put(session, K.hide, value ? '1' : '0');
}

export const nextTheme = c => (c === 'light' ? 'dark' : c === 'dark' ? 'auto' : 'light');
