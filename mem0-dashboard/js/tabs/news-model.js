/**
 * News — pure functions for story organization, preferences, and time formatting.
 * No imports, no DOM. Tested in tests/news.test.mjs.
 *
 * Stories are ranked by brain-assist and grouped by section. Preferences control
 * which sections are shown, priority order, filters, min score, and digest editions.
 */

/**
 * Group stories by section, with priority sections first in priority order,
 * then other sections in the order they appear in the `sections` list,
 * then any remaining sections alphabetically.
 *
 * @param {Array} stories - Story array with {section, ...} fields
 * @param {Array} sections - Section names in preferred order
 * @param {Array} prioritySections - Section names that come first (in this order)
 * @returns {Array} [{section, priority: bool, stories}] with empty groups omitted
 */
export function groupStories(stories, sections = [], prioritySections = []) {
  const groups = {};
  for (const story of stories || []) {
    const sec = story.section || '';
    if (!groups[sec]) groups[sec] = [];
    groups[sec].push(story);
  }

  const result = [];
  const used = new Set();
  const add = (section, isPriority) => {
    if (groups[section] && groups[section].length > 0) {
      result.push({ section, priority: isPriority, stories: groups[section] });
      used.add(section);
    }
  };

  // Priority sections first, in priority order
  for (const sec of prioritySections) add(sec, true);

  // Then sections in the preferred order
  for (const sec of sections) if (!used.has(sec)) add(sec, false);

  // Finally, any remaining sections alphabetically
  for (const sec of Object.keys(groups).sort()) if (!used.has(sec)) add(sec, false);

  return result;
}

/**
 * API prefs -> form values: lists become one entry per line.
 * @param {Object} prefs - GET /v1/news/prefs
 */
export function formFromPrefs(prefs) {
  const p = prefs || {};
  const lines = v => (Array.isArray(v) ? v : []).join('\n');
  const num = (v, d) => (Number.isInteger(v) ? v : d);
  return {
    enabled: p.enabled === true,
    sections: lines(p.sections),
    priority_sections: lines(p.priority_sections),
    filters: typeof p.filters === 'string' ? p.filters : '',
    include_topics: lines(p.include_topics),
    exclude_topics: lines(p.exclude_topics),
    min_score: num(p.min_score, 2),
    per_source_cap: num(p.per_source_cap, 8),
    digest_max: num(p.digest_max, 8),
    editions: (Array.isArray(p.editions) && p.editions.length ? p.editions
      : [{ key: 'morning', time: '08:30', enabled: true }, { key: 'evening', time: '19:00', enabled: true }])
      .map(e => ({ key: e.key, time: e.time || '', enabled: e.enabled !== false })),
  };
}

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** One entry per line (or comma), trimmed, without empties or case-insensitive repeats. */
export function parseList(s) {
  const out = [];
  for (const x of String(s || '').split(/[,\n]/)) {
    const v = x.trim();
    if (v && !out.some(o => o.toLowerCase() === v.toLowerCase())) out.push(v);
  }
  return out;
}

/**
 * Form values -> `{ body }` for PUT /v1/news/prefs, or `{ error }` naming the
 * faulty field: sections, filters, min_score, per_source_cap, digest_max, time.
 * Every field is always sent, so clearing one really clears it.
 */
export function bodyFromPrefsForm(form) {
  const f = form || {};
  const sections = parseList(f.sections);
  if (!sections.length) return { error: 'sections' };
  const filters = String(f.filters || '').trim();
  if (filters.length > 2000) return { error: 'filters' };
  const int = v => (String(v ?? '').trim() === '' ? NaN : Number(v));
  const min_score = int(f.min_score);
  if (!Number.isInteger(min_score) || min_score < 0 || min_score > 3) return { error: 'min_score' };
  const per_source_cap = int(f.per_source_cap);
  if (!Number.isInteger(per_source_cap) || per_source_cap < 1 || per_source_cap > 50) return { error: 'per_source_cap' };
  const digest_max = int(f.digest_max);
  if (!Number.isInteger(digest_max) || digest_max < 3 || digest_max > 15) return { error: 'digest_max' };
  const editions = [];
  for (const e of f.editions || []) {
    const time = String(e.time || '').trim();
    if (!HHMM.test(time)) return { error: 'time' };
    editions.push({ key: e.key, time, enabled: !!e.enabled });
  }
  return { body: { enabled: !!f.enabled, sections, priority_sections: parseList(f.priority_sections), filters,
    include_topics: parseList(f.include_topics), exclude_topics: parseList(f.exclude_topics),
    min_score, per_source_cap, digest_max, editions } };
}

/** The edition a preview should show at this hour: morning before 14:00. */
export function currentEdition(date = new Date()) {
  return date.getHours() < 14 ? 'morning' : 'evening';
}

/**
 * Create a label for a story's sources: "Feed A" or "Feed A + 2" style.
 * @param {Array} sources - [{feed, ...}] array
 * @returns {Object} {first: string, more: int} for i18n rendering
 */
export function sourcesLabel(sources) {
  const feeds = (sources || []).map(s => s.feed).filter(Boolean);
  if (!feeds.length) return { first: '', more: 0 };
  return { first: feeds[0], more: Math.max(0, feeds.length - 1) };
}

/**
 * Relative time for display: "now", "5 minutes", "2 hours", "3 days".
 * @param {number} epochS - Epoch seconds of the published date
 * @param {number} nowMs - Current time in milliseconds (default: Date.now())
 * @returns {Object} {key: 'minutes'|'hours'|'days'|'now', n: number} for i18n
 */
export function relTime(epochS, nowMs = Date.now()) {
  const diffMs = nowMs - (epochS * 1000);
  const minutes = Math.floor(diffMs / 60000);
  const hours = Math.floor(diffMs / 3600000);
  const days = Math.floor(diffMs / 86400000);

  if (minutes < 1) return { key: 'now', n: 0 };
  if (minutes < 60) return { key: 'minutes', n: minutes };
  if (hours < 24) return { key: 'hours', n: hours };
  return { key: 'days', n: days };
}

/**
 * Check if a URL should be opened as a link (starts with http or https).
 * @param {string} url - URL to check
 * @returns {boolean} True if it's a clickable URL
 */
export function isClickableUrl(url) {
  const s = String(url || '');
  const proto = s.split(':')[0];
  return proto === 'http' || proto === 'https';
}
