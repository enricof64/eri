// SPDX-License-Identifier: AGPL-3.0-only
/**
 * News model — pure functions for story grouping, preferences, and time.
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import * as NM from '../js/tabs/news-model.js';

test('groupStories: priority sections first (in priority order), then sections order, then alphabetical', () => {
  const stories = [
    { id: 1, section: 'Tech' },
    { id: 2, section: 'Politics' },
    { id: 3, section: 'Sport' },
    { id: 4, section: 'Business' },
    { id: 5, section: 'Tech' },
  ];

  const result = NM.groupStories(stories, ['Sport', 'Tech'], ['Politics']);
  assert.equal(result.length, 4);
  assert.equal(result[0].section, 'Politics');
  assert.equal(result[0].priority, true);
  assert.equal(result[1].section, 'Sport');
  assert.equal(result[1].priority, false);
  assert.equal(result[2].section, 'Tech');
  assert.equal(result[2].priority, false);
  assert.equal(result[3].section, 'Business');
  assert.equal(result[3].priority, false);
  assert.equal(result[0].stories.length, 1);
  assert.equal(result[2].stories.length, 2);
});

test('groupStories: empty groups omitted, unknown sections appear last alphabetically', () => {
  const stories = [
    { id: 1, section: 'A' },
    { id: 2, section: 'Z' },
  ];

  const result = NM.groupStories(stories, ['B', 'C'], []);
  assert.equal(result.length, 2);
  assert.equal(result[0].section, 'A');
  assert.equal(result[1].section, 'Z');
});

const PREFS = {
  enabled: true, sections: ['World', 'Tech', 'Sport'], priority_sections: ['Tech'],
  filters: 'Football: results only', include_topics: ['chips'], exclude_topics: ['horoscope'],
  min_score: 1, per_source_cap: 5, digest_max: 6,
  editions: [{ key: 'morning', time: '08:30', enabled: true }, { key: 'evening', time: '19:00', enabled: false }],
};

test('formFromPrefs: lists become one entry per line, numbers kept', () => {
  const f = NM.formFromPrefs(PREFS);
  assert.equal(f.sections, 'World\nTech\nSport');
  assert.equal(f.priority_sections, 'Tech');
  assert.equal(f.min_score, 1);
  assert.deepEqual(f.editions[1], { key: 'evening', time: '19:00', enabled: false });
});

test('formFromPrefs: defaults match the server (min score 2, 08:30 / 19:00)', () => {
  const f = NM.formFromPrefs(null);
  assert.equal(f.enabled, false);
  assert.equal(f.min_score, 2);
  assert.equal(f.per_source_cap, 8);
  assert.deepEqual(f.editions.map(e => e.time), ['08:30', '19:00']);
});

test('bodyFromPrefsForm: round trip from prefs', () => {
  const prefsWithSubtopics = { ...PREFS, subtopics: {} };
  const r = NM.bodyFromPrefsForm(NM.formFromPrefs(prefsWithSubtopics));
  assert.deepEqual(r.body, prefsWithSubtopics);
});

test('bodyFromPrefsForm: lists split on commas and lines, trimmed and deduplicated', () => {
  const f = { ...NM.formFromPrefs(PREFS), sections: ' World, tech \n\nTech\nSport ', include_topics: '' };
  const r = NM.bodyFromPrefsForm(f);
  assert.deepEqual(r.body.sections, ['World', 'tech', 'Sport']);
  assert.deepEqual(r.body.include_topics, []);           // cleared, still sent
});

test('bodyFromPrefsForm: an emptied filter is sent as an empty string', () => {
  const r = NM.bodyFromPrefsForm({ ...NM.formFromPrefs(PREFS), filters: '   ' });
  assert.equal(r.body.filters, '');
});

test('bodyFromPrefsForm: every validation names its field', () => {
  const ok = NM.formFromPrefs(PREFS);
  assert.equal(NM.bodyFromPrefsForm({ ...ok, sections: ' \n ' }).error, 'sections');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, filters: 'x'.repeat(2001) }).error, 'filters');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, min_score: 4 }).error, 'min_score');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, min_score: '' }).error, 'min_score');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, per_source_cap: 0 }).error, 'per_source_cap');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, per_source_cap: 51 }).error, 'per_source_cap');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, digest_max: 2 }).error, 'digest_max');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, digest_max: 16 }).error, 'digest_max');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, editions: [{ key: 'morning', time: '24:00', enabled: true }] }).error, 'time');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, editions: [{ key: 'morning', time: '8:30', enabled: true }] }).error, 'time');
  assert.ok(NM.bodyFromPrefsForm({ ...ok, filters: 'x'.repeat(2000) }).body);
});

test('currentEdition: morning before 14:00, evening after', () => {
  assert.equal(NM.currentEdition(new Date(2026, 0, 1, 13, 59)), 'morning');
  assert.equal(NM.currentEdition(new Date(2026, 0, 1, 14, 0)), 'evening');
});

test('sourcesLabel: first feed and count of more', () => {
  const sources = [
    { feed: 'BBC News', url: 'bbc.com/1', item_id: '1' },
    { feed: 'Reuters', url: 'reuters.com/1', item_id: '2' },
    { feed: 'AP', url: 'ap.com/1', item_id: '3' },
  ];

  const label = NM.sourcesLabel(sources);
  assert.equal(label.first, 'BBC News');
  assert.equal(label.more, 2);
});

test('sourcesLabel: single source', () => {
  const label = NM.sourcesLabel([{ feed: 'Solo Feed', url: 'solo.com', item_id: '1' }]);
  assert.equal(label.first, 'Solo Feed');
  assert.equal(label.more, 0);
});

test('sourcesLabel: no sources', () => {
  const label = NM.sourcesLabel([]);
  assert.equal(label.first, '');
  assert.equal(label.more, 0);
});

test('relTime: returns the right time bucket', () => {
  const now = 1000000; // current time in ms

  // 30 seconds ago
  const t1 = NM.relTime(now / 1000 - 30, now);
  assert.equal(t1.key, 'now');

  // 5 minutes ago
  const t2 = NM.relTime(now / 1000 - 5 * 60, now);
  assert.equal(t2.key, 'minutes');
  assert.equal(t2.n, 5);

  // 3 hours ago
  const t3 = NM.relTime(now / 1000 - 3 * 3600, now);
  assert.equal(t3.key, 'hours');
  assert.equal(t3.n, 3);

  // 2 days ago
  const t4 = NM.relTime(now / 1000 - 2 * 86400, now);
  assert.equal(t4.key, 'days');
  assert.equal(t4.n, 2);
});

test('relTime: default nowMs to Date.now()', () => {
  const epochS = Math.floor(Date.now() / 1000) - 5 * 60; // 5 min ago
  const result = NM.relTime(epochS);
  assert.equal(result.key, 'minutes');
  assert.equal(result.n, 5);
});

test('pageOf: filter by section returns featured + matching rest', () => {
  const stories = [
    { id: 1, section: 'Tech', title: 'A' },
    { id: 2, section: 'Tech', title: 'B' },
    { id: 3, section: 'Politics', title: 'C' },
  ];
  const result = NM.pageOf(stories, ['Tech', 'Politics'], [], 'Tech');
  assert.equal(result.featured.id, 1);
  assert.equal(result.rest.length, 1);
  assert.equal(result.rest[0].id, 2);
});

test('pageOf: no filter returns featured + all rest in group order', () => {
  const stories = [
    { id: 1, section: 'Politics' },
    { id: 2, section: 'Tech' },
    { id: 3, section: 'Tech' },
  ];
  const result = NM.pageOf(stories, ['Tech', 'Politics'], [], '');
  assert.equal(result.featured.id, 2); // First story overall? No, first in group order (Tech is first)
  // Wait, let me reread the spec: "featured = first, rest = the others" means first story from groupStories
  // groupStories returns groups in priority/section order. Let me check the behavior again.
  // Actually, the function should return the featured as the first story from all matching groups
  // when no filter, and the groups come from groupStories which orders them.
  // So for groups [Tech, Politics], the first story would be from Tech group (id 2).
  assert.equal(result.rest[0].id, 3); // Next Tech story
  assert.equal(result.rest[1].id, 1); // Politics story
});

test('pageOf: case-insensitive filter', () => {
  const stories = [
    { id: 1, section: 'Tech', title: 'A' },
    { id: 2, section: 'Tech', title: 'B' },
  ];
  const result = NM.pageOf(stories, ['Tech'], [], 'TECH');
  assert.equal(result.featured.id, 1);
  assert.equal(result.rest[0].id, 2);
});

test('sectionLabels: shows label when section changes, null when same', () => {
  const featured = { section: 'Tech' };
  const rest = [
    { section: 'Tech' },
    { section: 'Politics' },
    { section: 'Politics' },
    { section: 'Sport' },
  ];
  const labels = NM.sectionLabels(featured, rest, '');
  assert.deepEqual(labels, [null, 'POLITICS', null, 'SPORT']);
});

test('sectionLabels: all nulls when filter is set', () => {
  const featured = { section: 'Tech' };
  const rest = [
    { section: 'Tech' },
    { section: 'Politics' },
  ];
  const labels = NM.sectionLabels(featured, rest, 'Tech');
  assert.deepEqual(labels, [null, null]);
});

test('sectionLabels: handles empty section name', () => {
  const featured = { section: '' };
  const rest = [
    { section: '' },
    { section: 'Tech' },
  ];
  const labels = NM.sectionLabels(featured, rest, '');
  assert.deepEqual(labels, [null, 'TECH']);
});

test('sourceCount: counts distinct feeds', () => {
  const story = {
    sources: [
      { feed: 'BBC' },
      { feed: 'Reuters' },
      { feed: 'BBC' },
      { feed: '' },
    ]
  };
  assert.equal(NM.sourceCount(story), 2);
});

test('sourceCount: handles missing sources', () => {
  assert.equal(NM.sourceCount({ sources: [] }), 0);
  assert.equal(NM.sourceCount({}), 0);
});

test('badge: two words gives first letters', () => {
  assert.equal(NM.badge('Financial Times'), 'FT');
  assert.equal(NM.badge('BBC News'), 'BN');
});

test('badge: single word gives first two letters', () => {
  assert.equal(NM.badge('ANSA'), 'AN');
  assert.equal(NM.badge('Reuters'), 'RE');
});

test('badge: empty or whitespace returns empty string', () => {
  assert.equal(NM.badge(''), '');
  assert.equal(NM.badge('   '), '');
});

test('badge: ignores non-alphanumeric characters', () => {
  assert.equal(NM.badge('The New York Times'), 'TN');
  assert.equal(NM.badge('C++'), 'C');
});

test('sectionTone: stable hash in range 0-3', () => {
  const tone1 = NM.sectionTone('Tech');
  const tone2 = NM.sectionTone('Tech');
  assert.equal(tone1, tone2);
  assert.ok(tone1 >= 0 && tone1 <= 3);
});

test('sectionTone: different sections usually give different tones', () => {
  const tones = new Set([
    NM.sectionTone('Tech'),
    NM.sectionTone('Politics'),
    NM.sectionTone('Sport'),
    NM.sectionTone('Business'),
  ]);
  // Not guaranteed to be all different, but should be reasonably distributed
  assert.ok(tones.size >= 2);
});

test('footerCount: clamps digestMax and min(count, clamped)', () => {
  const stories = Array(10).fill({ id: 1 });
  assert.equal(NM.footerCount(stories, 8), 8);
  assert.equal(NM.footerCount(stories, 3), 3);
  assert.equal(NM.footerCount(stories, 2), 3); // clamped to min 3
  assert.equal(NM.footerCount(stories, 20), 10); // clamped to max 15, but limited by count
  assert.equal(NM.footerCount(Array(5).fill({ id: 1 }), 8), 5);
});

test('parseSubtopics: valid format "Section: topic1, topic2"', () => {
  const sections = ['Sport', 'Tech'];
  const r = NM.parseSubtopics('Sport: Team A, Team B', sections);
  assert.deepEqual(r.value, { Sport: ['Team A', 'Team B'] });
});

test('parseSubtopics: case-insensitive section matching', () => {
  const sections = ['Sport', 'Tech'];
  const r = NM.parseSubtopics('SPORT: Team A, Team B', sections);
  assert.deepEqual(r.value, { Sport: ['Team A', 'Team B'] });
});

test('parseSubtopics: skips empty lines', () => {
  const sections = ['Sport', 'Tech'];
  const r = NM.parseSubtopics('Sport: Team A\n\n\nTech: Python, Go', sections);
  assert.deepEqual(r.value, { Sport: ['Team A'], Tech: ['Python', 'Go'] });
});

test('parseSubtopics: error on unknown section', () => {
  const sections = ['Sport'];
  const r = NM.parseSubtopics('Unknown: topic', sections);
  assert.equal(r.error, 'subtopics');
});

test('parseSubtopics: error on missing colon', () => {
  const sections = ['Sport'];
  const r = NM.parseSubtopics('Sport topic', sections);
  assert.equal(r.error, 'subtopics');
});

test('parseSubtopics: error on empty section name', () => {
  const sections = ['Sport'];
  const r = NM.parseSubtopics(': topic', sections);
  assert.equal(r.error, 'subtopics');
});

test('parseSubtopics: error on >10 topics', () => {
  const sections = ['Sport'];
  const topics = Array.from({ length: 11 }, (_, i) => `Topic${i + 1}`).join(', ');
  const text = `Sport: ${topics}`;
  const r = NM.parseSubtopics(text, sections);
  assert.equal(r.error, 'subtopics');
});

test('parseSubtopics: merges duplicate sections (deduped)', () => {
  const sections = ['Sport'];
  const r = NM.parseSubtopics('Sport: Team A, Team B\nSport: Team C, Team A', sections);
  assert.deepEqual(r.value, { Sport: ['Team A', 'Team B', 'Team C'] });
});

test('topicsFor: case-insensitive section lookup', () => {
  const subtopics = { Sport: ['Team A', 'Team B'] };
  assert.deepEqual(NM.topicsFor(subtopics, 'Sport'), ['Team A', 'Team B']);
  assert.deepEqual(NM.topicsFor(subtopics, 'SPORT'), ['Team A', 'Team B']);
  assert.deepEqual(NM.topicsFor(subtopics, 'sport'), ['Team A', 'Team B']);
});

test('topicsFor: returns empty array for unknown section', () => {
  const subtopics = { Sport: ['Team A'] };
  assert.deepEqual(NM.topicsFor(subtopics, 'Tech'), []);
});

test('topicsFor: handles null/undefined subtopics', () => {
  assert.deepEqual(NM.topicsFor(null, 'Sport'), []);
  assert.deepEqual(NM.topicsFor(undefined, 'Sport'), []);
});

test('topicGroups: groups stories by configured topics in order', () => {
  const stories = [
    { id: 1, topic: 'Team A', title: 'Story 1' },
    { id: 2, topic: 'Team B', title: 'Story 2' },
    { id: 3, topic: 'Team A', title: 'Story 3' },
  ];
  const topics = ['Team A', 'Team B'];
  const groups = NM.topicGroups(stories, topics);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].topic, 'Team A');
  assert.equal(groups[0].stories.length, 2);
  assert.equal(groups[1].topic, 'Team B');
  assert.equal(groups[1].stories.length, 1);
});

test('topicGroups: case-insensitive topic matching', () => {
  const stories = [
    { id: 1, topic: 'TEAM A', title: 'Story 1' },
    { id: 2, topic: 'team b', title: 'Story 2' },
  ];
  const topics = ['Team A', 'Team B'];
  const groups = NM.topicGroups(stories, topics);
  assert.equal(groups[0].topic, 'Team A');
  assert.equal(groups[1].topic, 'Team B');
});

test('topicGroups: rest group with topic: null when unmatched stories exist', () => {
  const stories = [
    { id: 1, topic: 'Team A', title: 'Story 1' },
    { id: 2, topic: 'Other', title: 'Story 2' },
    { id: 3, topic: null, title: 'Story 3' },
  ];
  const topics = ['Team A'];
  const groups = NM.topicGroups(stories, topics);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].topic, 'Team A');
  assert.equal(groups[1].topic, null);
  assert.equal(groups[1].stories.length, 2);
});

test('topicGroups: no topics provided returns single group with topic: null', () => {
  const stories = [
    { id: 1, topic: 'Team A' },
    { id: 2, topic: 'Team B' },
  ];
  const groups = NM.topicGroups(stories, []);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].topic, null);
  assert.equal(groups[0].stories.length, 2);
});

test('topicGroups: empty stories returns empty array', () => {
  const groups = NM.topicGroups([], ['Team A']);
  assert.deepEqual(groups, []);
});

test('chipSections: priority first, then sections, distinct case-insensitive', () => {
  const prefs = {
    priority_sections: ['Tech', 'Politics'],
    sections: ['Sport', 'tech', 'Business']
  };
  const result = NM.chipSections(prefs);
  assert.deepEqual(result, ['Tech', 'Politics', 'Sport', 'Business']);
});

test('chipSections: drops blanks', () => {
  const prefs = {
    priority_sections: ['Tech', ''],
    sections: ['', 'Sport']
  };
  const result = NM.chipSections(prefs);
  assert.deepEqual(result, ['Tech', 'Sport']);
});

test('chipSections: handles missing prefs', () => {
  assert.deepEqual(NM.chipSections(null), []);
  assert.deepEqual(NM.chipSections({}), []);
});

test('bodyFromPrefsForm: includes subtopics and validates', () => {
  const form = {
    enabled: true,
    sections: 'Sport',
    priority_sections: '',
    filters: '',
    include_topics: '',
    exclude_topics: '',
    subtopics: 'Sport: Team A, Team B',
    min_score: 2,
    per_source_cap: 8,
    digest_max: 8,
    editions: []
  };
  const r = NM.bodyFromPrefsForm(form);
  assert.ok(r.body);
  assert.deepEqual(r.body.subtopics, { Sport: ['Team A', 'Team B'] });
});

test('bodyFromPrefsForm: propagates subtopics error', () => {
  const form = {
    enabled: true,
    sections: 'Sport',
    priority_sections: '',
    filters: '',
    include_topics: '',
    exclude_topics: '',
    subtopics: 'Unknown: topic',
    min_score: 2,
    per_source_cap: 8,
    digest_max: 8,
    editions: []
  };
  const r = NM.bodyFromPrefsForm(form);
  assert.equal(r.error, 'subtopics');
});

test('formFromPrefs: round trip with subtopics', () => {
  const prefs = {
    enabled: true,
    sections: ['Sport', 'Tech'],
    priority_sections: [],
    filters: '',
    include_topics: [],
    exclude_topics: [],
    subtopics: { Sport: ['Team A', 'Team B'], Tech: ['Python', 'JavaScript'] },
    min_score: 2,
    per_source_cap: 8,
    digest_max: 8,
    editions: []
  };
  const form = NM.formFromPrefs(prefs);
  assert.equal(form.subtopics, 'Sport: Team A, Team B\nTech: Python, JavaScript');
  const body = NM.bodyFromPrefsForm(form);
  assert.deepEqual(body.body.subtopics, prefs.subtopics);
});

test('imageSrc: valid image URL returns full URL with base prefix', () => {
  const story = { image_url: '/v1/news/image/12' };
  const result = NM.imageSrc(story);
  assert.equal(result, '/assist/v1/news/image/12');
});

test('imageSrc: null or absent image_url returns empty string', () => {
  assert.equal(NM.imageSrc({ image_url: null }), '');
  assert.equal(NM.imageSrc({}), '');
  assert.equal(NM.imageSrc(null), '');
});

test('imageSrc: invalid format (third-party URL) returns empty string', () => {
  const story = { image_url: 'https://evil.example.com/a.jpg' };
  assert.equal(NM.imageSrc(story), '');
});

test('imageSrc: invalid format (query params) returns empty string', () => {
  const story = { image_url: '/v1/news/image/12?x=1' };
  assert.equal(NM.imageSrc(story), '');
});

test('imageSrc: invalid format (path traversal) returns empty string', () => {
  const story = { image_url: '/v1/news/image/../x' };
  assert.equal(NM.imageSrc(story), '');
});

test('imageSrc: custom base prefix is applied', () => {
  const story = { image_url: '/v1/news/image/456' };
  const result = NM.imageSrc(story, '/custom');
  assert.equal(result, '/custom/v1/news/image/456');
});
