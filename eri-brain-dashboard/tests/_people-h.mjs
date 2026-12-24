// SPDX-License-Identifier: MPL-2.0
// Test helper: the `h` ({t, d, n, err}) of js/people/* built on the REAL catalogs, so a missing key throws.
import { makeH } from './_mail-app-h.mjs';

export function peopleH(lang = 'en') {
  const base = makeH(lang);
  const fmt = (v, o) => new Intl.DateTimeFormat(lang, o).format(v);
  return { t: (k, v, fb) => { try { return base.t(k, v); } catch (e) { if (fb !== undefined) return fb; throw e; } }, d: fmt, n: (v) => String(v), err: (e) => e.message, lang };
}
