// SPDX-License-Identifier: AGPL-3.0-only
// Agent scratchpad notes (SPEC §422): the pure part of the Studio «Notes» panel, no DOM and no i18n import
// (the caller passes `t`), so `node --test mem0-dashboard/tests/` can run it.

/** The textarea text of a note: one fact per line. */
export function linesToText(lines) {
  return (Array.isArray(lines) ? lines : []).map(l => String(l)).join('\n');
}

/** The lines of the textarea: trimmed, empty ones dropped. The server redacts and budgets them again. */
export function textToLines(text) {
  return String(text || '').split('\n').map(l => l.trim()).filter(Boolean);
}

/** What the panel shows for a GET /v1/agents/{id}/notes answer (or null: notes are off on this server). */
export function panelState(view) {
  if (!view || typeof view !== 'object') return { available: false };
  const g = view.gauge || {};
  return {
    available: true,
    enabled: !!view.enabled,
    version: Number.isFinite(view.version) ? view.version : 0,
    lines: Array.isArray(view.lines) ? view.lines : [],
    tampered: !!view.tampered,
    notLoaded: Math.max(0, Number(g.not_loaded) || 0),
    loaded: Number(g.loaded) || 0,
    total: Number(g.total) || 0,
    max: Number(g.max) || 0,
    bytes: Number(g.bytes) || 0,
    maxBytes: Number(g.max_bytes) || 0,
    journal: (Array.isArray(view.journal) ? view.journal : []).slice().reverse(),
    canUndo: Array.isArray(view.journal) && view.journal.length > 1,
  };
}

/** «N lines not loaded» when some lines are over the budget, else «loaded/total lines». */
export function gaugeText(st, t) {
  if (st.notLoaded > 0) return t('tab.chat.studio.notes.gauge_over', { n: st.notLoaded });
  return t('tab.chat.studio.notes.gauge', { loaded: st.loaded, total: st.total, max: st.max });
}

/** True when the textarea differs from what the server holds (the Save button). */
export function isDirty(st, text) {
  return linesToText(st.lines) !== textToLines(text).join('\n');
}

/** The body of a PUT: the whole list and the version it was read at (a stale one is a 409). */
export function saveBody(st, text) {
  return { lines: textToLines(text), expected_version: st.version };
}

/** A journal row as the panel prints it. `fmt(at)` formats the time. */
export function journalRow(j, fmt) {
  const who = j && j.actor ? j.actor : 'agent';
  const at = j && j.at ? fmt(j.at * 1000) : '';
  return { who, at, summary: (j && j.summary) || '' };
}

/** The agents whose notes the person may open: editable and not archived. */
export function editableAgents(rows) {
  return (Array.isArray(rows) ? rows : []).filter(a => a && a.editable && !a.archived).map(a => ({ id: a.id, name: a.name || '', emoji: a.emoji || '' }));
}
