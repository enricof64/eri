// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The widgets of «Oggi» (SPEC §835) — no DOM, no imports.
 *
 * The person's list is `today_widgets` in the chat/app prefs (GET/PUT /v1/app/chat/prefs): the enabled
 * widget ids, in order. `null` = never customised = the default set, i.e. exactly what Today showed
 * before the list existed. Unknown ids are ignored (a newer client never breaks an older one).
 * The registry mirrors `TODAY_WIDGETS` in brain-assist/assist/chat_prefs.py.
 *
 * Unit-tested in tests/today-widgets-model.test.mjs.
 */

/** Every widget, in default order (and, for the ones that are off, in the order they are offered). */
export const TODAY_WIDGETS = ['kpi', 'brief', 'agenda', 'task', 'people', 'health', 'ingest', 'journal', 'projects_overview'];
/** What Today shows with no customisation. `projects_overview` is off by default. */
export const TODAY_DEFAULT = ['kpi', 'brief', 'agenda', 'task', 'people', 'health', 'ingest', 'journal'];

/** Known ids only, no repeats, the order given. */
export function cleanWidgets(raw) {
  const out = [];
  for (const id of Array.isArray(raw) ? raw : []) {
    if (typeof id === 'string' && TODAY_WIDGETS.includes(id) && !out.includes(id)) out.push(id);
  }
  return out;
}

/** The prefs' `today_widgets` → the enabled ids in order. Not a list (null, missing, garbage) = the default set. */
export function resolveWidgets(raw) {
  return Array.isArray(raw) ? cleanWidgets(raw) : [...TODAY_DEFAULT];
}

/**
 * The enabled ids → the page's layout: `{kpi, columns}`. The KPI row is its own band above the columns;
 * the other widgets fill two columns in order, the first half on the left (the odd one out on the left).
 * Two neighbours «task» + «people» in one column share a row, as they always did.
 * The default set gives exactly the arrangement Today had: left brief, agenda, task|people; right health,
 * ingest, journal.
 */
export function layoutToday(ids) {
  const list = cleanWidgets(ids);
  const cards = list.filter(id => id !== 'kpi');
  const half = Math.ceil(cards.length / 2);
  const group = col => {
    const out = [];
    for (let i = 0; i < col.length; i++) {
      const pair = (col[i] === 'task' && col[i + 1] === 'people') || (col[i] === 'people' && col[i + 1] === 'task');
      if (pair) { out.push([col[i], col[i + 1]]); i++; } else out.push(col[i]);
    }
    return out;
  };
  return { kpi: list.includes('kpi'), columns: [group(cards.slice(0, half)), group(cards.slice(half))] };
}

/** The settings checklist: the enabled ones in the person's order, then the others in registry order. */
export function checklistRows(enabled) {
  const on = cleanWidgets(enabled);
  return [...on.map(id => ({ id, on: true })), ...TODAY_WIDGETS.filter(id => !on.includes(id)).map(id => ({ id, on: false }))];
}

/** Switch one widget on (at the end) or off. Returns the new enabled list. */
export function toggleWidget(enabled, id) {
  const on = cleanWidgets(enabled);
  if (!TODAY_WIDGETS.includes(id)) return on;
  return on.includes(id) ? on.filter(x => x !== id) : [...on, id];
}

/** Move an enabled widget one place up (dir -1) or down (+1). A widget at the edge or off stays. */
export function moveWidget(enabled, id, dir) {
  const on = cleanWidgets(enabled);
  const i = on.indexOf(id);
  const j = i + (dir < 0 ? -1 : 1);
  if (i < 0 || j < 0 || j >= on.length) return on;
  [on[i], on[j]] = [on[j], on[i]];
  return on;
}

/** True when the list is the default set in the default order (nothing to save, the pref can be reset). */
export function isDefault(enabled) {
  const on = cleanWidgets(enabled);
  return on.length === TODAY_DEFAULT.length && on.every((id, i) => id === TODAY_DEFAULT[i]);
}

/**
 * Projects overview rows: the not-archived projects (active or paused) of the person's work spaces, those with open work of theirs
 * first. `work` = GET /v1/me/work, `projectsBySpace` = {spaceId: [project]} (GET …/projects), `spaces` = [{id, name}].
 * Returns `{rows, truncated}`; a row is `{sid, space, id, name, key, status, assigned, urgent, dueSoon, inReview}`.
 */
export function projectRows(work, projectsBySpace, spaces, max = 6) {
  const mine = {};
  for (const w of (work && work.spaces) || []) {
    const sid = w.space && w.space.id;
    for (const [list, field] of [[w.assigned, 'assigned'], [w.due_soon, 'dueSoon'], [w.in_review, 'inReview']]) {
      for (const tk of list || []) {
        const pid = tk.project && tk.project.id;
        if (!sid || !pid) continue;
        const r = (mine[`${sid}/${pid}`] = mine[`${sid}/${pid}`] || { assigned: 0, urgent: 0, dueSoon: 0, inReview: 0 });
        r[field]++;
        if (field === 'assigned' && tk.priority === 'urgent') r.urgent++;
      }
    }
  }
  const rows = [];
  for (const sp of spaces || []) {
    for (const p of (projectsBySpace && projectsBySpace[sp.id]) || []) {
      if (!p || !p.id || (p.status === 'archived')) continue;
      const m = mine[`${sp.id}/${p.id}`] || { assigned: 0, urgent: 0, dueSoon: 0, inReview: 0 };
      rows.push({ sid: sp.id, space: sp.name || '', id: p.id, name: p.name || p.key || p.id, key: p.key || '',
        status: p.status || 'active', updated: String(p.updated_at || ''), ...m });
    }
  }
  rows.sort((a, b) => (b.assigned + b.inReview > 0) - (a.assigned + a.inReview > 0)
    || b.urgent - a.urgent || b.assigned - a.assigned || b.updated.localeCompare(a.updated) || a.name.localeCompare(b.name));
  return { rows: rows.slice(0, max), truncated: rows.length > max };
}
