// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Project faces, the pure part (design 2026-12-05-business-projects, SPEC §846): the vocabulary
 * is the server's (`GET /v1/project-faces`); this file only turns what it answers into what the
 * project's Home shows. No imports, no DOM, no network: tested with node.
 */

/** The faces in canonical order, as a fallback when the catalogue cannot be read. */
export const FACES = ['code', 'product', 'business_plan', 'client', 'research', 'launch', 'comms', 'event'];

/** The face set after a tap on `face`: toggled, canonical order, unknown names dropped. */
export function toggle(current, face, order = FACES) {
  const on = new Set((current || []).filter(f => order.includes(f)));
  if (!order.includes(face)) return order.filter(f => on.has(f));
  if (on.has(face)) on.delete(face); else on.add(face);
  return order.filter(f => on.has(f));
}

/** The vocabulary from the catalogue answer, or the fallback. */
export const faceNames = cat => {
  const names = ((cat && cat.faces) || []).map(f => f && f.face).filter(Boolean);
  return names.length ? names : FACES.slice();
};

/** Can this person change the faces? The server says so (`can_write`); an old server says nothing. */
export const canChange = d => !!(d && d.can_write);

/** The counts of what applying templates created, for the confirmation line. */
export function appliedCounts(applied) {
  let docs = 0, goals = 0;
  for (const made of Object.values(applied || {})) {
    docs += ((made && made.docs) || []).length;
    goals += ((made && made.goals) || []).length;
  }
  return { docs, goals };
}

/** Suggestions the server returned (milestones, routines, link kinds) as display rows. */
export function suggestionRows(sug) {
  const s = sug || {};
  return {
    milestones: (s.milestones || []).map(m => ({ key: m.key, title: m.title, date: m.date || '' })),
    routines: (s.routines || []).map(r => ({ key: r.key, title: r.title })),
    links: (s.links || []).slice(),
  };
}

export const hasSuggestions = rows =>
  !!rows && (rows.milestones.length > 0 || rows.routines.length > 0 || rows.links.length > 0);
