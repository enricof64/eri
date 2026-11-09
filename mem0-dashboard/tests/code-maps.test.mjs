// «Mappe» on the project page (SPEC §181 P1): the pure rules of the tab in
// js/work/model.js, the tab's wiring in progetti.js, and the strings in both
// languages. No DOM, no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/work/model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const it = JSON.parse(read('../locales/it.json'));
const en = JSON.parse(read('../locales/en.json'));

test('the map page URL: the space and project from the path, encoded', () => {
  assert.equal(M.mapsViewUrl('ws_1', 'pr_2'), '/assist/v1/app/spaces/ws_1/projects/pr_2/maps/floorplan/view');
  assert.equal(M.mapsViewUrl('a/b', 'c d'), '/assist/v1/app/spaces/a%2Fb/projects/c%20d/maps/floorplan/view');
});

test('mapsState: none, active, ready with staleness, failed, unavailable; the action', () => {
  assert.deepEqual(M.mapsState({ available: true, can_generate: true }).phase, 'none');
  assert.equal(M.mapsState({ available: true, can_generate: true }).action, 'generate');
  assert.equal(M.mapsState({ available: true, can_generate: false }).action, null);
  const q = M.mapsState({ can_generate: true, status: { state: 'queued', position: 2 } });
  assert.equal(q.phase, 'active'); assert.equal(q.position, 2); assert.equal(q.action, null);
  const r = M.mapsState({ can_generate: true, status: { state: 'running', progress: { llm_calls: 3 } } });
  assert.deepEqual(r.progress, { llm_calls: 3 });
  const ok = M.mapsState({ can_generate: true, status: { state: 'done' }, meta: { commit: 'abcdef1234567' }, behind: 4 });
  assert.equal(ok.phase, 'ready'); assert.equal(ok.commit, 'abcdef1'); assert.equal(ok.stale, true);
  assert.equal(ok.action, 'update');
  const cur = M.mapsState({ meta: { commit: 'a' }, behind: 0 });
  assert.equal(cur.stale, false); assert.equal(cur.behind, 0);
  assert.equal(M.mapsState({ meta: { commit: 'a' } }).behind, null);
  // a failed refresh keeps the previous map, and says why
  const f = M.mapsState({ status: { state: 'failed', error: 'token_cap' }, meta: { commit: 'a' } });
  assert.equal(f.phase, 'ready'); assert.equal(f.error, 'token_cap');
  assert.equal(M.mapsState({ status: { state: 'failed', error: 'no_map' } }).phase, 'failed');
  assert.equal(M.mapsState({ available: false, reason: 'no_repo' }).phase, 'unavailable');
  assert.equal(M.mapsState(null).phase, 'none');
});

test('durations and token counts, short', () => {
  assert.equal(M.mapsDuration(0), ''); assert.equal(M.mapsDuration(30), '1 min');
  assert.equal(M.mapsDuration(720), '12 min'); assert.equal(M.mapsDuration(3900), '1 h 5 min');
  assert.equal(M.mapsDuration(7200), '2 h');
  assert.equal(M.mapsTokens(0), ''); assert.equal(M.mapsTokens(900), '900');
  assert.equal(M.mapsTokens(850_000), '850 k'); assert.equal(M.mapsTokens(1_234_567, 'it'), '1,2 M');
});

test('the tab is on the project page, next to Codice, with a sandboxed frame', () => {
  const src = read('../js/tabs/progetti.js');
  assert.match(src, /const TABS = \['panoramica', 'ticket', 'codice', 'mappe', 'file'/);
  assert.match(src, /mappe: tabMaps/);
  const tab = src.slice(src.indexOf('async function tabMaps'), src.indexOf('async function mapsGenerate'));
  assert.match(tab, /sandbox="allow-scripts"/);
  assert.doesNotMatch(tab, /allow-same-origin/);
  assert.match(tab, /M\.mapsViewUrl\(/);
  assert.match(src, /a === 'maps-generate'/);
  assert.match(src, /\[data-maps-local\]/);
});

test('every Mappe string exists in Italian and English', () => {
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? keys(v, `${p}${k}.`) : [`${p}${k}`]));
  // Italian adds the `_many` plural form (i18n-lint requires it), English has none
  const a = keys(it.tab.progetti.maps).filter(k => !k.endsWith('_many')).sort();
  const b = keys(en.tab.progetti.maps).sort();
  assert.deepEqual(a, b);
  assert.equal(it.tab.progetti.tab.mappe, 'Mappe');
  assert.equal(en.tab.progetti.tab.mappe, 'Maps');
  // the cloud first map says where the code goes
  assert.match(it.tab.progetti.maps.next_cloud, /cloud/);
  assert.match(it.tab.progetti.maps.next_cloud, /\{model\}/);
  // every error the runner can write has its sentence
  for (const e of ['timeout', 'token_cap', 'outside_changes', 'head_moved', 'no_map', 'engine_failed', 'interrupted'])
    assert.ok(it.tab.progetti.maps.error[e], e);
});

// ── the person's choice per run (SPEC §181 decision 9) ──────────────────────
const CH = {
  models: [{ id: 'local', available: true }, { id: 'cloud', available: true, label: 'Claude Haiku', vendor: 'anthropic' }],
  default_model: 'cloud', languages: ['it', 'en', 'fr', 'es', 'de'], language: '',
};

test('mapsChoice: the default model, the UI language, the picks, an unavailable Haiku', () => {
  assert.deepEqual(M.mapsChoice(CH, 'it'), { model: 'cloud', language: 'it', languages: CH.languages,
    cloud: { available: true, reason: '', label: 'Claude Haiku' } });
  assert.equal(M.mapsChoice(CH, 'en-GB').language, 'en');
  assert.equal(M.mapsChoice({ ...CH, language: 'fr' }, 'it').language, 'fr');          // the project's last choice
  assert.equal(M.mapsChoice({ ...CH, language: 'fr' }, 'it', { language: 'de' }).language, 'de');
  assert.equal(M.mapsChoice(CH, 'pt').language, 'it');                                 // not offered: the first
  assert.equal(M.mapsChoice(CH, 'it', { model: 'local' }).model, 'local');
  const off = { ...CH, default_model: 'local', models: [CH.models[0], { id: 'cloud', available: false, reason: 'no_key' }] };
  const c = M.mapsChoice(off, 'it', { model: 'cloud' });
  assert.equal(c.model, 'local'); assert.equal(c.cloud.available, false); assert.equal(c.cloud.reason, 'no_key');
  assert.equal(M.mapsChoice(null, 'it').model, 'local');
  assert.equal(M.mapsChoice(null, 'it').cloud.reason, 'no_key');
});

test('mapsGenerateBody: the tool, local or cloud, a known language only', () => {
  assert.deepEqual(M.mapsGenerateBody({ model: 'cloud', language: 'es' }), { tool: 'floorplan', model: 'cloud', language: 'es' });
  assert.deepEqual(M.mapsGenerateBody({ model: 'x', language: 'xx' }), { tool: 'floorplan', model: 'local' });
});

test('the tab shows the choice and sends it; translating has its line', () => {
  const src = read('../js/tabs/progetti.js');
  assert.match(src, /data-maps-model/);
  assert.match(src, /data-maps-lang/);
  assert.match(src, /M\.mapsGenerateBody\(M\.mapsChoice\(/);
  assert.equal(M.mapsState({ status: { state: 'running', translating: { done: 1, total: 4 } } }).translating.total, 4);
  for (const l of M.MAPS_LANGUAGES) { assert.ok(it.tab.progetti.maps.lang[l], l); assert.ok(en.tab.progetti.maps.lang[l], l); }
  assert.match(it.tab.progetti.maps.choice.cloud_no_key, /aggiungi una chiave Claude in Impostazioni/);
  assert.match(it.tab.progetti.maps.next_cloud, /Anthropic/);
  assert.equal(it.tab.progetti.maps.choice.local, 'Tutto in locale');
});

// ── P2: the automatic refresh (SPEC §181.15) ────────────────────────────────
test('mapsAutoView: off, on with the local model, a scheduled run, the cloud option', () => {
  assert.deepEqual(M.mapsAutoView(null), { show: false, enabled: false, model: 'local', cloudAvailable: false,
    by: '', due: null, last: '', error: '' });
  const d = { can_auto: true, auto: { enabled: true, model: 'local', by: 'alice',
    state: { due_at: 1700000000.5, last_reason: 'auto:merge', error: 'maps.bad_repo' } },
  choices: { models: [{ id: 'local', available: true }, { id: 'cloud', available: true }] } };
  const a = M.mapsAutoView(d);
  assert.equal(a.show, true); assert.equal(a.enabled, true); assert.equal(a.by, 'alice');
  assert.equal(a.due, 1700000000500); assert.equal(a.last, 'merge'); assert.equal(a.error, 'maps.bad_repo');
  assert.equal(a.cloudAvailable, true);
  assert.equal(M.mapsAutoView({ auto: { enabled: true, model: 'cloud' } }).model, 'cloud');
  assert.equal(M.mapsAutoView({ auto: { state: { last_reason: 'auto:whatever' } } }).last, '');
});

test('mapsAutoBody: off, on local, on cloud', () => {
  assert.deepEqual(M.mapsAutoBody(false, true), { auto: false });
  assert.deepEqual(M.mapsAutoBody(true), { auto: true, model: 'local' });
  assert.deepEqual(M.mapsAutoBody(true, true), { auto: true, model: 'cloud' });
});

test('the tab wires the automatic refresh and nginx lets its route through', () => {
  const src = read('../js/tabs/progetti.js');
  assert.match(src, /data-maps-auto\b/);
  assert.match(src, /data-maps-auto-cloud/);
  assert.match(src, /W\.mapsAuto\(S\.sid, S\.pid, M\.mapsAutoBody\(/);
  assert.match(read('../js/work/api.js'), /\/maps\/auto`, \{ method: 'PUT'/);
  assert.match(read('../nginx.conf'), /\|maps\/settings\|maps\/auto\|maps\/floorplan\/view\|/);
  for (const k of ['title', 'toggle', 'hint', 'cloud', 'on_local', 'on_cloud', 'due', 'due_first', 'first_night', 'error']) {
    assert.ok(it.tab.progetti.maps.auto[k], k); assert.ok(en.tab.progetti.maps.auto[k], k);
  }
  assert.match(it.tab.progetti.maps.auto.cloud, /Anthropic/);
  assert.match(it.tab.progetti.maps.auto.due, /\{when\}/);
});

// ── SPEC §181.16: the project's budget ──────────────────────────────────────
test('mapsBudgetView: nothing yet, this month\'s runs, a paid amount, over budget', () => {
  assert.equal(M.mapsBudgetView(null).show, false);
  assert.equal(M.mapsBudgetView({ budget: { runs: 0, tokens: 0, cloud_blocked: null } }).show, false);
  const b = M.mapsBudgetView({ budget: { runs: 2, tokens: 221100, seconds: 630, amount: 0, currency: null } });
  assert.deepEqual(b, { show: true, tokens: 221100, runs: 2, seconds: 630, amount: null, currency: '', blocked: '', paused: false });
  const paid = M.mapsBudgetView({ budget: { runs: 1, tokens: 10, amount: 0.5, currency: 'USD' } });
  assert.equal(paid.amount, 0.5); assert.equal(paid.currency, 'USD');
  const over = M.mapsBudgetView({ budget: { runs: 0, cloud_blocked: 'budget.project_over' } });
  assert.equal(over.show, true); assert.equal(over.blocked, 'budget.project_over');
  assert.equal(M.mapsBudgetView({ budget: { runs: 1, cloud_blocked: 'x' } }).blocked, '');
});

test('mapsFallback: known reasons, unknown ones, none', () => {
  assert.equal(M.mapsFallback('budget.project_over'), 'budget.project_over');
  assert.equal(M.mapsFallback('weird'), 'other');
  assert.equal(M.mapsFallback(undefined), '');
  for (const k of [...M.MAPS_FALLBACKS, 'other']) {
    assert.ok(it.tab.progetti.maps.fallback[k], k); assert.ok(en.tab.progetti.maps.fallback[k], k);
  }
});

test('the tab shows the maps\' spend and why a run went local', () => {
  const src = read('../js/tabs/progetti.js');
  assert.match(src, /M\.mapsBudgetView\(d\)/);
  assert.match(src, /M\.mapsFallback\(meta\.cloud_fallback\)/);
  assert.match(src, /queued_local_toast/);
  for (const k of ['month', 'runs_one', 'runs_other', 'over', 'paused']) {
    assert.ok(it.tab.progetti.maps.budget[k], k); assert.ok(en.tab.progetti.maps.budget[k], k);
  }
  assert.match(it.tab.progetti.maps.budget.month, /\{used\}/);
});
