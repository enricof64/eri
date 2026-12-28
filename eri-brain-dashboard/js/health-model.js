// SPDX-License-Identifier: MPL-2.0
/**
 * System health, pure part: grouping and tone from GET /v1/health/services. No DOM, no network (unit tested).
 *
 * The list is NOT kept here: the server builds it from the effective configuration (what is enabled shows up by
 * itself, what is switched off is `off`, what is not configured is not sent). The page only groups what arrives.
 */
export const GROUP_ORDER = ['core', 'data', 'assistant', 'communication', 'files', 'finance', 'integrations', 'infrastructure'];
export const STATUSES = ['up', 'degraded', 'down', 'unknown', 'off'];

/** Old backends answer {name, ok, ms} with no status: read them as up/down so a mixed update still renders. */
export function normalize(s) {
  const status = STATUSES.includes(s?.status) ? s.status : (s?.ok ? 'up' : 'down');
  return {
    id: String(s?.id || s?.name || '?'), label: String(s?.label || s?.name || s?.id || '?'),
    group: GROUP_ORDER.includes(s?.group) ? s.group : 'infrastructure', kind: s?.kind || 'native',
    what: String(s?.what || ''), status, code: s?.code || null,
    ms: typeof s?.ms === 'number' ? s.ms : null, critical: !!s?.critical,
    lastOk: s?.last_ok_at || null, checkedAt: s?.checked_at || null,
  };
}

export function groupServices(h) {
  const list = (Array.isArray(h?.services) ? h.services : []).map(normalize);
  return GROUP_ORDER.map(id => {
    const services = list.filter(s => s.group === id);
    const count = st => services.filter(s => s.status === st).length;
    return { id, services, up: count('up'), degraded: count('degraded'), down: count('down'),
             unknown: count('unknown'), off: count('off') };
  }).filter(g => g.services.length);
}

export function summary(h) {
  const list = (Array.isArray(h?.services) ? h.services : []).map(normalize);
  const c = st => list.filter(s => s.status === st).length;
  const live = list.length - c('off');
  const down = c('down'), degraded = c('degraded');
  const critDown = list.some(s => s.critical && s.status === 'down');
  return { total: live, up: c('up'), degraded, down, off: c('off'), unknown: c('unknown'),
           tone: critDown || (live > 0 && down === live) ? 'down' : down || degraded ? 'partial' : 'ok' };
}

/** A group is open by default only when something in it needs a look. */
export const needsLook = g => g.down > 0 || g.degraded > 0;
