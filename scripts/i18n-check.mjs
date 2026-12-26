#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
/**
 * Validate i18n/src: ICU syntax, placeholders consistent with `en`, plural
 * categories complete, missing / extra keys, key order.
 *
 *   node scripts/i18n-check.mjs                    exit 1 on NEW problems only
 *   node scripts/i18n-check.mjs --update-baseline  accept the current state
 *   node scripts/i18n-check.mjs --strict           ignore the baseline
 *
 * Legacy strings (imported from the web catalogs) are grandfathered by
 * i18n/baseline.json: hard problems are listed by key and may only disappear;
 * soft ones (missing, extra, order) are counted and may only go down.
 */
import { writeFileSync, existsSync } from 'node:fs';
import { BASELINE_FILE, ASSISTANT_PLACEHOLDER, loadAssistantNameManifest, bareEriCount, loadConfig, loadSrc, entryText, parseIcu, pluralCategories, readJson, serialize } from './i18n-lib.mjs';

const strict = process.argv.includes('--strict');
const update = process.argv.includes('--update-baseline');
const config = loadConfig();
const src = loadSrc();
const base = config.sourceLanguage;
if (!src[base]) { console.error(`i18n/src/${base} is missing`); process.exit(2); }

var problems = { hard: [], soft: { missing: 0, extra: 0, order: 0 } };
const flat = {};
for (const [lang, doms] of Object.entries(src)) {
  flat[lang] = new Map();
  for (const [dom, entries] of Object.entries(doms)) {
    for (const [k, e] of entries) {
      if (flat[lang].has(k)) problems.hard.push(`duplicate:${lang}:${k}`);
      flat[lang].set(k, { text: typeof e === 'string' || (e && typeof e.text === 'string') ? entryText(e) : null, dom });
    }
  }
}

const detail = [];
const hard = (kind, lang, key, msg) => { problems.hard.push(`${kind}:${lang}:${key}`); detail.push(`${kind} ${lang} ${key}: ${msg}`); };

const parsed = {};
for (const [lang, m] of Object.entries(flat)) {
  parsed[lang] = new Map();
  for (const [k, { text }] of m) {
    if (text === null) { hard('schema', lang, k, 'value must be a string or {text, context}'); continue; }
    const p = parseIcu(text);
    parsed[lang].set(k, p);
    if (p.errors.length) hard('icu', lang, k, p.errors[0]);
    const need = new Set(pluralCategories(lang));
    for (const pl of p.plurals) {
      if (pl.type !== 'plural') continue;
      const required = [...need].filter((c) => !pl.options.includes(c));
      if (required.length) hard('plural', lang, k, `'${pl.name}' lacks ${required.join(', ')}`);
    }
  }
}

const baseKeys = flat[base];
for (const lang of Object.keys(flat)) {
  if (lang === base) continue;
  let lastIdx = -1;
  const baseOrder = new Map([...baseKeys.keys()].map((k, i) => [k, i]));
  for (const [k] of flat[lang]) {
    if (!baseKeys.has(k)) {
      // A plural category the base language does not have (Italian `_many`, for
      // very large counts) is not an orphan: the base has its `_other`.
      const m = /^(.*)_(zero|one|two|few|many|other)$/.exec(k);
      const plural = m && baseKeys.has(`${m[1]}_other`) && !pluralCategories(base).includes(m[2]);
      if (!plural) problems.soft.extra++;
      continue;
    }
    const bi = baseOrder.get(k);
    if (bi < lastIdx) problems.soft.order++; else lastIdx = bi;
    const a = parsed[base].get(k), b = parsed[lang].get(k);
    if (!a || !b) continue;
    const sig = (p) => Object.entries(p.args).map(([n, t]) => `${n}:${t === 'string' ? 'any' : t}`).sort();
    const na = Object.keys(a.args).sort().join(','), nb = Object.keys(b.args).sort().join(',');
    if (na !== nb) hard('placeholder', lang, k, `en has {${na}}, ${lang} has {${nb}}`);
  }
  for (const k of baseKeys.keys()) if (!flat[lang].has(k)) problems.soft.missing++;
}
// Assistant name (speaker voice, see docs/dev/i18n-assistant-name.md).
//  - a key tagged in i18n/assistant-name.json `speakerKeys` must carry {assistantName}
//    in every language and no bare `ERI` (product / module names are masked);
//  - a key that carries {assistantName} must be tagged (keeps the manifest honest);
//  - any other key with a bare `ERI` must be declared `platformKeys` (ERI is the
//    software: OAuth app name, `this ERI`, ...) or it is a new problem. Unconverted
//    legacy keys are grandfathered by the baseline like every other hard problem.
const an = loadAssistantNameManifest();
for (const k of an.speakerKeys) if (!baseKeys.has(k)) hard('speaker-unknown', base, k, 'tagged speaker-voice but not in the base language');
for (const [lang, m] of Object.entries(parsed)) {
  for (const [k, p] of m) {
    const text = flat[lang].get(k).text;
    const bare = bareEriCount(text, an);
    const has = Object.hasOwn(p.args, ASSISTANT_PLACEHOLDER);
    if (an.speakerKeys.has(k)) {
      if (!has) hard('speaker-voice', lang, k, `speaker-voice key lacks {${ASSISTANT_PLACEHOLDER}}`);
      if (bare) hard('speaker-voice', lang, k, 'speaker-voice key still contains a bare ERI');
    } else if (has) {
      hard('speaker-untagged', lang, k, `uses {${ASSISTANT_PLACEHOLDER}} but is not in speakerKeys of i18n/assistant-name.json`);
    } else if (bare && !an.platformKeys.has(k)) {
      hard('bare-eri', lang, k, 'bare ERI: use {assistantName} if the assistant speaks, or list the key in platformKeys if it means the software');
    }
  }
}
// Safety domains must be fully translated for every published language.
for (const [lang, cfg] of Object.entries(config.languages)) {
  if (lang === base || cfg.status !== 'published') continue;
  for (const [name, d] of Object.entries(config.domains)) {
    if (!d.safety) continue;
    for (const [k, v] of baseKeys) if (v.dom === name && !flat[lang]?.has(k)) hard('safety-missing', lang, k, `published language lacks a safety string`);
  }
}
problems.hard = [...new Set(problems.hard)].sort();

if (update) {
  // speaker-voice problems are never grandfathered: only `bare-eri` (not yet converted) is.
  const keep = problems.hard.filter((p) => !p.startsWith('speaker-'));
  writeFileSync(BASELINE_FILE, serialize({ hard: keep, soft: problems.soft }));
  console.log(`baseline written: ${keep.length} hard, soft ${JSON.stringify(problems.soft)}`);
  process.exit(0);
}

const baseline = existsSync(BASELINE_FILE) && !strict ? readJson(BASELINE_FILE) : { hard: [], soft: { missing: 0, extra: 0, order: 0 } };
const known = new Set(baseline.hard.filter((p) => !p.startsWith('speaker-')));
const fresh = problems.hard.filter((p) => !known.has(p));
const fixed = baseline.hard.filter((p) => !problems.hard.includes(p));
const errs = [];
for (const f of fresh) errs.push(detail.find((d) => d.startsWith(f.replace(':', ' ').replace(':', ' ') + ':')) || f);
for (const s of ['missing', 'extra', 'order']) {
  if (problems.soft[s] > (baseline.soft[s] ?? 0)) errs.push(`${s} keys rose from ${baseline.soft[s] ?? 0} to ${problems.soft[s]}`);
}
console.log(`i18n-check: ${Object.keys(src).length} languages, ${baseKeys.size} base keys; hard ${problems.hard.length} (baseline ${baseline.hard.length}), soft ${JSON.stringify(problems.soft)}`);
if (fixed.length) console.log(`${fixed.length} baseline problem(s) fixed: run node scripts/i18n-check.mjs --update-baseline to shrink the baseline`);
if (errs.length) { for (const e of errs) console.error(`error: ${e}`); process.exit(1); }
