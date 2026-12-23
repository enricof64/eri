// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the page preferences. Storage is injected (tests pass a Map-like object), every access is
 * wrapped: a blocked or full storage never breaks the page.
 *
 *   hidden  · "hide amounts": sessionStorage (it must not outlive the tab: a shared screen the next day shows amounts again)
 *   person  · `me` | `family`: sessionStorage
 *   range   · the chart range: localStorage (a plain look preference)
 *
 * No value, account name or amount is ever stored: only these three words.
 */

export const RANGES = ['1M', '6M', '1Y', 'ALL'];
/** The contract's `period` of each range. 6M is `6M`, the whole history is `ALL`. */
export const RANGE_PERIOD = { '1M': '1M', '6M': '6M', '1Y': '1Y', ALL: 'ALL' };

function get(store, key) { try { return store ? store.getItem(key) : null; } catch { return null; } }
function put(store, key, v) { try { if (store) store.setItem(key, v); } catch { /* the preference simply is not kept */ } }

export function loadPrefs({ session, local } = {}) {
  const person = get(session, 'eri.fin.person');
  const range = get(local, 'eri.fin.range');
  return {
    hidden: get(session, 'eri.fin.hidden') === '1',
    person: person === 'family' ? 'family' : 'me',
    range: RANGES.includes(range) ? range : '1Y',
  };
}

export function savePref({ session, local } = {}, key, value) {
  if (key === 'hidden') put(session, 'eri.fin.hidden', value ? '1' : '0');
  else if (key === 'person') put(session, 'eri.fin.person', value === 'family' ? 'family' : 'me');
  else if (key === 'range' && RANGES.includes(value)) put(local, 'eri.fin.range', value);
}

/** The theme choice cycles auto → light → dark → auto. `sb-theme` is the dashboard's own key (js/theme-boot.js reads it). */
export function nextTheme(current) { return current === 'light' ? 'dark' : current === 'dark' ? 'auto' : 'light'; }
