// SPDX-License-Identifier: MPL-2.0
// ISO date helpers (UTC arithmetic on YYYY-MM-DD strings, so a time zone never moves a day). No DOM.
import { parseIso, isoOf } from '../tabs/crm-heat-model.js';

export function addDays(iso, n) {
  const d = parseIso(iso);
  if (!d) return iso;
  d.setUTCDate(d.getUTCDate() + n);
  return isoOf(d);
}
/** Today as an ISO date in the person's local calendar (not UTC: at 00:30 it is already tomorrow). */
export function localToday(now = new Date()) {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}
