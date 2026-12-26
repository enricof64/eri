// SPDX-License-Identifier: MPL-2.0
// Test helper: the `h` ({t, d}) of js/calendar/* built on the REAL catalogs.
import { makeH } from './_mail-app-h.mjs';

export function calH(lang = 'en') {
  const base = makeH(lang);
  return { t: (k, v, fb) => { try { return base.t(k, v); } catch (e) { if (fb !== undefined) return fb; throw e; } }, d: (v, o) => new Intl.DateTimeFormat(lang, o).format(v), lang };
}
