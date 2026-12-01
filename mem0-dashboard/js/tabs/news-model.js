// SPDX-License-Identifier: AGPL-3.0-only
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
  const subtopicsStr = p.subtopics ? Object.entries(p.subtopics)
    .map(([sec, topics]) => `${sec}: ${topics.join(', ')}`)
    .join('\n') : '';
  return {
    enabled: p.enabled === true,
    sections: lines(p.sections),
    priority_sections: lines(p.priority_sections),
    filters: typeof p.filters === 'string' ? p.filters : '',
    include_topics: lines(p.include_topics),
    exclude_topics: lines(p.exclude_topics),
    subtopics: subtopicsStr,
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
 * Parse subtopics text "Section: topic1, topic2\n..." into a map.
 * Each non-empty line must be "<section>: <topic>, <topic>".
 * Section names are matched case-insensitively against `sections` and rewritten to their spelling.
 * @param {string} text - Subtopics text (one section per line)
 * @param {Array} sections - Known section names for case-insensitive matching
 * @returns {Object} {value: {Section: [topics]}} on success, or {error: 'subtopics'} on failure
 */
export function parseSubtopics(text, sections = []) {
  const result = {};
  const sectionMap = new Map();
  // Build case-insensitive map of sections
  for (const sec of sections) {
    sectionMap.set(sec.toLowerCase(), sec);
  }

  const lines = String(text || '').split('\n');
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue; // Skip empty lines

    const colonIdx = trimmed.indexOf(':');
    if (colonIdx === -1) return { error: 'subtopics' }; // No colon

    const sectionName = trimmed.slice(0, colonIdx).trim();
    const topicsStr = trimmed.slice(colonIdx + 1).trim();

    if (!sectionName) return { error: 'subtopics' }; // Empty section name

    // Match section case-insensitively
    const normalizedSection = sectionMap.get(sectionName.toLowerCase());
    if (!normalizedSection) return { error: 'subtopics' }; // Unknown section

    // Parse topics
    const topics = parseList(topicsStr);
    if (!topics.length) continue; // Skip if no topics

    if (topics.length > 10) return { error: 'subtopics' }; // Too many topics

    // Merge with existing topics if section already present (dedupe)
    if (normalizedSection in result) {
      for (const topic of topics) {
        if (!result[normalizedSection].some(t => t.toLowerCase() === topic.toLowerCase())) {
          result[normalizedSection].push(topic);
        }
      }
    } else {
      result[normalizedSection] = topics;
    }
  }

  return { value: result };
}

/**
 * Get the configured topics for a section (case-insensitive lookup).
 * @param {Object} subtopics - Map {section: [topics]}
 * @param {string} section - Section name to look up
 * @returns {Array} Topics for that section, or empty array if none
 */
export function topicsFor(subtopics, section) {
  const sectionLower = String(section).toLowerCase();
  for (const [sec, topics] of Object.entries(subtopics || {})) {
    if (sec.toLowerCase() === sectionLower) {
      return Array.isArray(topics) ? topics : [];
    }
  }
  return [];
}

/**
 * Group stories by topic and return groups in configured order.
 * @param {Array} stories - Stories with optional {topic} field
 * @param {Array} topics - Configured topic names in priority order
 * @returns {Array} [{topic: string|null, stories: [...]}]
 *   - One group per configured topic that has ≥1 matching story (case-insensitive match)
 *   - Then a {topic: null, stories: rest} group if rest non-empty
 *   - If no topics or no matching stories: single {topic: null, stories}
 */
export function topicGroups(stories, topics = []) {
  if (!Array.isArray(stories)) stories = [];
  if (!Array.isArray(topics) || topics.length === 0) {
    return stories.length ? [{ topic: null, stories }] : [];
  }

  const byTopic = {};
  const rest = [];

  for (const story of stories) {
    const storyTopic = String(story.topic || '').trim();
    if (!storyTopic) {
      rest.push(story);
      continue;
    }

    // Case-insensitive match against configured topics
    let matched = false;
    for (const configTopic of topics) {
      if (configTopic.toLowerCase() === storyTopic.toLowerCase()) {
        if (!byTopic[configTopic]) byTopic[configTopic] = [];
        byTopic[configTopic].push(story);
        matched = true;
        break;
      }
    }
    if (!matched) rest.push(story);
  }

  const result = [];
  for (const topic of topics) {
    if (byTopic[topic] && byTopic[topic].length > 0) {
      result.push({ topic, stories: byTopic[topic] });
    }
  }
  if (rest.length > 0) {
    result.push({ topic: null, stories: rest });
  }

  return result;
}

/**
 * Distinct section names for the chips row: priority_sections first, then sections.
 * Case-insensitive deduplication, blanks dropped.
 * @param {Object} prefs - Preferences object with priority_sections and sections
 * @returns {Array} Section names in display order
 */
export function chipSections(prefs) {
  const seen = new Set();
  const result = [];
  const add = (sec) => {
    const key = String(sec).toLowerCase();
    if (!key || seen.has(key)) return;
    seen.add(key);
    result.push(sec);
  };

  for (const sec of prefs?.priority_sections || []) add(sec);
  for (const sec of prefs?.sections || []) add(sec);
  return result;
}

/**
 * Form values -> `{ body }` for PUT /v1/news/prefs, or `{ error }` naming the
 * faulty field: sections, filters, subtopics, min_score, per_source_cap, digest_max, time.
 * Every field is always sent, so clearing one really clears it.
 */
export function bodyFromPrefsForm(form) {
  const f = form || {};
  const sections = parseList(f.sections);
  if (!sections.length) return { error: 'sections' };
  const filters = String(f.filters || '').trim();
  if (filters.length > 2000) return { error: 'filters' };

  // Parse subtopics against the known sections
  const subtopicsResult = parseSubtopics(f.subtopics || '', sections);
  if (subtopicsResult.error) return { error: 'subtopics' };
  const subtopics = subtopicsResult.value;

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
    subtopics, min_score, per_source_cap, digest_max, editions } };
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

/**
 * Page stories grouped by section and optionally filtered by section name.
 * @param {Array} stories - Story array
 * @param {Array} sections - Section names in preferred order
 * @param {Array} prioritySections - Priority section names
 * @param {string} filter - Optional section name to filter (case-insensitive); empty string means no filter
 * @returns {Object} {featured: story or null, rest: [stories]} — featured is the first story if no filter, rest are remaining ones
 */
export function pageOf(stories, sections = [], prioritySections = [], filter = '') {
  const groups = groupStories(stories, sections, prioritySections);
  const filterLower = String(filter).toLowerCase();

  let featured = null;
  const rest = [];

  for (const group of groups) {
    const sectionLower = (group.section || '').toLowerCase();
    const matches = !filterLower || sectionLower === filterLower;

    if (matches) {
      for (const story of group.stories) {
        if (!featured) featured = story;
        else rest.push(story);
      }
    }
  }

  return { featured, rest };
}

/**
 * Section labels for each story in the rest array, showing when the section changes.
 * @param {Object} featured - Featured story (from pageOf)
 * @param {Array} rest - Rest stories (from pageOf)
 * @param {string} filter - Filter (if set, no labels are shown)
 * @returns {Array} Array of section names (uppercase) or null when no label should show
 */
export function sectionLabels(featured, rest, filter = '') {
  if (filter) return rest.map(() => null);

  const labels = [];
  let prevSection = featured ? (featured.section || '') : null;

  for (const story of rest) {
    const section = story.section || '';
    if (section !== prevSection) {
      labels.push(section.toUpperCase() || null);
      prevSection = section;
    } else {
      labels.push(null);
    }
  }

  return labels;
}

/**
 * Count distinct feed names in a story's sources.
 * @param {Object} story - Story with sources array
 * @returns {number} Count of distinct non-empty feed names
 */
export function sourceCount(story) {
  const feeds = new Set((story.sources || []).map(s => s.feed).filter(Boolean));
  return feeds.size;
}

/**
 * Badge initials: first two words' first letters (letters/digits only) or first two letters of a single word.
 * @param {string} feed - Feed name
 * @returns {string} Uppercase initials (max 2 letters), or empty string
 */
export function badge(feed) {
  const name = String(feed || '').trim();
  if (!name) return '';

  const words = name.split(/\s+/).filter(Boolean);
  if (words.length >= 2) {
    // Two words: first letter of each
    const letters = [words[0][0], words[1][0]]
      .filter(c => /[a-zA-Z0-9]/.test(c))
      .join('')
      .toUpperCase();
    return letters.slice(0, 2);
  } else if (words.length === 1) {
    // One word: first two letters
    const letters = words[0]
      .split('')
      .filter(c => /[a-zA-Z0-9]/.test(c))
      .slice(0, 2)
      .join('')
      .toUpperCase();
    return letters;
  }

  return '';
}

/**
 * Stable tone index (0-3) from section name.
 * Hash: h = h*31 + charCode, kept in 32-bit with | 0, then ((h % 4) + 4) % 4.
 * @param {string} section - Section name
 * @returns {number} 0, 1, 2, or 3
 */
export function sectionTone(section) {
  const name = String(section || '').toLowerCase();
  let h = 0;
  for (const c of name) {
    h = (h * 31 + c.charCodeAt(0)) | 0;
  }
  return ((h % 4) + 4) % 4;
}

/**
 * Footer story count: min(visible stories, clamp(digestMax, 3, 15)).
 * @param {Array} stories - Full story array (with filter applied)
 * @param {number} digestMax - Preference digest_max (from prefs or settings)
 * @returns {number} Footer count to show
 */
export function footerCount(stories, digestMax) {
  const count = (stories || []).length;
  const max = Number.isInteger(digestMax) ? digestMax : 8;
  const clamped = Math.max(3, Math.min(15, max));
  return Math.min(count, clamped);
}

/**
 * The story's image through brain-assist (SPEC §100), or '' when it has none.
 * Only the server's own route is accepted: never a third-party URL.
 * @param {Object} story - Story object with optional image_url field
 * @param {string} base - Base URL prefix (default: '/assist')
 * @returns {string} Full image URL or empty string
 */
export function imageSrc(story, base = '/assist') {
  const u = story && story.image_url;
  return typeof u === 'string' && /^\/v1\/news\/image\/\d+$/.test(u) ? base + u : '';
}
