// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for Sistema → Aggiornamenti (no DOM: unit-tested under node).
 *
 * Data: mem0-api `GET /v1/system/updates` (admin only), i.e. the snapshot that
 * scripts/container_updates.py writes on the host every 6 hours. Statuses are
 * the collector's, see `assess()` there.
 */

// Order = display order inside a project: what needs attention first.
export const STATUSES = [
  'aggiornamento_disponibile', 'fissata_nuova_versione', 'sconosciuto',
  'nightly', 'locale', 'fissata_aggiornata', 'aggiornato',
];
// What «solo da aggiornare» keeps and what the «da aggiornare» count means.
// `nightly` is deliberately NOT here: a nightly has a new digest every night,
// that is the channel working, not an update to do.
export const NEEDS_UPDATE = new Set(['aggiornamento_disponibile', 'fissata_nuova_versione']);

/** Chip tone (set-chip--<tone>) and whether it gets the dashed «pinned» border. */
export function statusMeta(status) {
  switch (status) {
    case 'aggiornamento_disponibile': return { tone: 'warn', pinned: false };
    case 'fissata_nuova_versione':    return { tone: 'warn', pinned: true };
    case 'aggiornato':                return { tone: 'ok',   pinned: false };
    case 'fissata_aggiornata':        return { tone: 'ok',   pinned: true };
    default:                          return { tone: '',     pinned: false };  // nightly, locale, sconosciuto
  }
}

const rank = s => { const i = STATUSES.indexOf(s); return i < 0 ? STATUSES.length : i; };

/** Rows kept by the «solo da aggiornare» switch and the search box. */
export function filterRows(rows, { onlyUpdates = false, q = '' } = {}) {
  const needle = String(q || '').trim().toLowerCase();
  return (rows || []).filter(r => {
    if (onlyUpdates && !NEEDS_UPDATE.has(r.status)) return false;
    if (!needle) return true;
    return [r.name, r.project, r.image, r.service]
      .some(v => v && String(v).toLowerCase().includes(needle));
  });
}

/** Rows grouped by compose project; projects with updates first, then by name;
 *  containers outside any compose project last. */
export function groupByProject(rows) {
  const m = new Map();
  for (const r of rows || []) {
    const k = r.project || '';
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(r);
  }
  const groups = [...m.entries()].map(([project, items]) => ({
    project: project || null,
    items: items.slice().sort((a, b) => rank(a.status) - rank(b.status) || String(a.name).localeCompare(String(b.name))),
    updates: items.filter(r => NEEDS_UPDATE.has(r.status)).length,
  }));
  return groups.sort((a, b) =>
    (a.project === null) - (b.project === null) ||
    (b.updates > 0) - (a.updates > 0) ||
    String(a.project).localeCompare(String(b.project)));
}

/** Counts for the KPI strip, recomputed from rows (the snapshot's summary is
 *  only a fallback: an older collector may not have every key). */
export function counts(rows) {
  const c = { total: 0, updates: 0, current: 0, pinned: 0, pinnedUpdates: 0, nightly: 0, local: 0, unknown: 0 };
  for (const r of rows || []) {
    c.total++;
    if (NEEDS_UPDATE.has(r.status)) c.updates++;
    if (r.status === 'aggiornato') c.current++;
    if (r.status === 'fissata_aggiornata' || r.status === 'fissata_nuova_versione') c.pinned++;
    if (r.status === 'fissata_nuova_versione') c.pinnedUpdates++;
    if (r.status === 'nightly') c.nightly++;
    if (r.status === 'locale') c.local++;
    if (r.status === 'sconosciuto') c.unknown++;
  }
  return c;
}

/**
 * What to say about a row beyond its badge, as [i18n key suffix, vars] pairs;
 * the view translates them under `tab.sistema.updates.detail.`. Pure so the
 * choice of words is testable without i18n.
 */
export function details(r) {
  const out = [];
  const v = r.versions || {};
  if (r.status === 'fissata_nuova_versione' || r.status === 'aggiornamento_disponibile') {
    if (r.reason === 'nuova_versione' && v.line_latest) {
      out.push(v.latest && v.latest !== v.line_latest
        ? ['version_line_and_latest', { from: r.tag, to: v.line_latest, latest: v.latest }]
        : ['version', { from: r.tag, to: v.line_latest }]);
    } else if (r.reason === 'nuova_major' && v.latest) {
      out.push(['version_major', { from: r.tag, to: v.latest }]);
    } else if (r.reason === 'nuova_build') {
      out.push(typeof r.commits_behind === 'number' && r.commits_behind > 0
        ? ['build_commits', { count: r.commits_behind }]
        : ['build', {}]);
    } else if (r.reason === 'nuova_build_stesso_tag') {
      out.push(['same_tag_rebuilt', { tag: r.tag }]);
    } else if (r.reason === 'digest_cambiato') {
      out.push(['new_digest', { tag: r.tag }]);
    }
    if (r.local_newer) out.push(['pulled', {}]);
  } else if (r.status === 'nightly' && r.stable_latest) {
    out.push(['stable_latest', { tag: r.stable_latest }]);
  } else if (r.status === 'sconosciuto') {
    out.push(['unknown', {}]);
  } else if (r.status === 'locale') {
    out.push(['local', {}]);
  }
  return out;
}

/** Whole days between an ISO date and `now` (null when unknown or future). */
export function ageDays(iso, now = Date.now()) {
  if (!iso) return null;
  const ms = now - new Date(iso).getTime();
  if (!Number.isFinite(ms) || ms < 0) return null;
  return Math.floor(ms / 86400000);
}
