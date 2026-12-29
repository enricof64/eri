#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
/**
 * ui-lint — guards the dashboard's non-negotiable constraints with regexes.
 *
 *   node scripts/ui-lint.mjs             report, exit 1 on a violated invariant
 *                                        or a count above its baseline
 *   node scripts/ui-lint.mjs --update    rewrite the baseline from what is on
 *                                        disk (review the diff before committing)
 *   node scripts/ui-lint.mjs --json      machine-readable output
 *
 * Why regexes and not a parser. The dashboard is 5.700 lines of dependency-free
 * ES modules and it has zero tests; adding a parser means adding a dependency to
 * a project whose constraint is "no npm at runtime". A regex that catches the
 * next mistake beats an AST that never gets written. Where a regex cannot be
 * exact, the rule is a *ratchet* rather than a gate — see below.
 *
 * INVARIANTS (zero tolerance, no baseline, exit 1)
 *   · no top-level `await` in js/app.js, and no `import` in js/i18n.js. These are
 *     one incident, not two rules: a top-level await in app.js left the module
 *     half-evaluated while an imported tab waited for app.js, `#main` stayed
 *     empty and *nothing* appeared in the console. i18n.js is the module every
 *     other one now imports, so an import there reopens the same cycle. Both are
 *     documented at js/app.js:237 and docs/i18n.md §2.
 *
 * RATCHETS (counted per file against scripts/ui-lint-baseline.json)
 *   · external URLs in js/ — the anti-CDN rule. Vendored libraries live in
 *     vendor/ (see eri-brain-dashboard/vendor/README.md) and the CSP in nginx.conf
 *     already blocks a reintroduced CDN at runtime; this catches it at review
 *     time, with the file name.
 *   · hard-coded colours in js/tabs/ — `#rrggbb` and `rgba()`. 93 of them are
 *     why the light theme cannot exist yet (UI refactor plan §1.4): they
 *     stay dark on a light background. The number must only go down.
 *   · unescaped interpolation inside markup — a `${…}` in a template literal
 *     that contains tags, not wrapped in escHtml()/t(). This is the XSS-shaped
 *     one, and the least exact.
 *
 * A ratchet fails only when a count *grows*. When a count shrinks the run
 * warns: lowering the baseline is a deliberate commit, so that the cleanup is
 * recorded rather than silently absorbed. Introducing these rules as hard gates
 * was not an option — three of them fail on today's code, and a linter that is
 * red on arrival is a linter nobody turns on.
 *
 * No dependencies: node:fs and node:path, nothing else. See
 * UI refactor plan §9.1.
 */

import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { join, dirname, relative, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DASH = join(ROOT, 'eri-brain-dashboard');
const BASELINE_PATH = join(ROOT, 'scripts', 'ui-lint-baseline.json');

const args = new Set(process.argv.slice(2));
const UPDATE = args.has('--update');
const JSON_OUT = args.has('--json');

const errors = [];
const warnings = [];

// ── sources ──────────────────────────────────────────────────────────────────
// vendor/ is excluded on purpose: it is third-party code, it legitimately
// contains both external URLs (in its own comments) and colours, and rewriting
// it would defeat the point of vendoring a verified copy.
function walk(dir, acc = []) {
  for (const name of readdirSync(dir)) {
    if (name === 'vendor') continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, acc);
    else if (extname(p) === '.js') acc.push(p);
  }
  return acc;
}
const sources = walk(join(DASH, 'js')).sort();
const rel = p => relative(DASH, p);

// Comments are stripped before counting: this codebase explains itself at
// length, and the explanations legitimately quote the very URLs and hex codes
// the rules forbid. Counting prose would make every rule unusable — mappa.js
// documents why tile.openstreetmap.org is gone, and would be flagged for saying so.
// The `[^:\w"'`]` guard keeps `https://` in code from being mistaken for a
// comment: the colon before `//` is what tells them apart.
function stripComments(src) {
  // Scanner a caratteri, e non due `replace` in fila. La versione precedente
  // toglieva i blocchi `/* */` PRIMA delle righe `//`, e un `/*` dentro un
  // commento di riga apriva un blocco finto che si chiudeva al primo `*/` più
  // avanti nel file. Sintomo misurato il 30/07 su sistema.js: un innocuo
  // `// vedi connectors/*.py` ha fatto sparire 285 righe di sorgente, e il
  // conteggio degli URL esterni per quel file è passato da 3 a 0 IN SILENZIO.
  //
  // Un linter che smette di guardare senza dirlo è peggio di un linter assente:
  // il numero scende e sembra un miglioramento. Da qui lo scanner, che sa dove
  // si trova — dentro una stringa, dentro un commento, o nel codice.
  //
  // Limite dichiarato: i letterali di espressione regolare non sono riconosciuti.
  // `/\/\*/` verrebbe letto come l'inizio di un blocco. Distinguere una regex da
  // una divisione richiede il contesto sintattico, cioè un parser — e la
  // direzione dell'errore qui è quella giusta: al massimo il linter vede TROPPO
  // codice e segnala un falso positivo, non troppo poco e tace.
  let out = '', i = 0;
  const n = src.length;
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === '/' && d === '/') {                 // commento di riga
      while (i < n && src[i] !== '\n') i++;
    } else if (c === '/' && d === '*') {          // commento a blocco
      i += 2;
      while (i < n && !(src[i] === '*' && src[i + 1] === '/')) {
        if (src[i] === '\n') out += '\n';        // conserva i numeri di riga
        i++;
      }
      i += 2;
    } else if (c === '"' || c === "'" || c === '`') {
      const q = c; out += c; i++;
      while (i < n && src[i] !== q) {
        if (src[i] === '\\') { out += src[i]; i++; }  // sequenza di escape
        if (i < n) { out += src[i]; i++; }
      }
      if (i < n) { out += src[i]; i++; }
    } else {
      out += c; i++;
    }
  }
  return out;
}

const code = new Map();
for (const f of sources) code.set(f, stripComments(readFileSync(f, 'utf8')));

// ── invariants ───────────────────────────────────────────────────────────────
const appJs = sources.find(f => rel(f) === 'js/app.js');
if (appJs) {
  for (const m of (code.get(appJs).match(/^await\s/gm) || []))
    errors.push(`js/app.js: top-level 'await' — it reopens the blank-#main deadlock (js/app.js:237). Keep the promise chain.`);
} else {
  errors.push(`js/app.js not found — ui-lint is scanning the wrong tree`);
}

const i18nJs = sources.find(f => rel(f) === 'js/i18n.js');
if (i18nJs) {
  for (const m of (code.get(i18nJs).match(/^\s*import\s.+from\s/gm) || []))
    errors.push(`js/i18n.js: 'import' — i18n.js must stay a leaf module, or the circular-import deadlock returns (docs/i18n.md §2). Found: ${m.trim()}`);
} else {
  errors.push(`js/i18n.js not found — ui-lint is scanning the wrong tree`);
}

// ── ratchets ─────────────────────────────────────────────────────────────────
// Calls whose return value is already safe to drop into markup: escHtml() and
// t() by contract, the small render helpers because they emit their own markup,
// and the numeric/serialising built-ins because they cannot produce a tag.
// icon() and orb() (js/icons.js, js/orb-ui.js) build their own markup from validated input,
// and so do Lavoro's helpers (js/work/ui.js: card, note, loading, failed, badge,
// chips, tabs, ticketRow; ticket-ui.js: field).
const SAFE_CALL = /^(escHtml|t|n|d|spinner|skeleton|errorState|empty|dot|kpi|copyable|userColor|icon|orb|card|note|loading|failed|badge|chips|tabs|ticketRow|field|renderMarkdown|Math|String|Number|JSON)\s*\(/;
// A name ending in `Html` holds (or a call of it returns, without arguments)
// markup already built from escaped parts: `rowsHtml`, `greetingHtml()`.
const MARKUP_NAME = /^[A-Za-z_$][\w$]*Html(\(\))?$/;
// `${x ? 'a' : 'b'}` and `${a && b}` are class names and attribute flags, not
// user data. Excluded to keep the signal-to-noise ratio worth reading.
const FLAG_EXPR = /^[\w.$?\[\]'"]+\s*(===|!==|==|!=|\?|&&|\|\|)/;

function countExternalUrls(src) {
  return (src.match(/\bhttps?:\/\//g) || []).length;
}

function countColours(src) {
  return (src.match(/#[0-9a-fA-F]{3,8}\b/g) || []).length +
         (src.match(/\brgba?\(/g) || []).length;
}

function countUnescaped(src) {
  let n = 0;
  for (const lit of src.matchAll(/`((?:[^`\\]|\\.)*)`/gs)) {
    // No tag in the literal means it is not markup: a URL, a key, a CSS value.
    if (!/<[a-zA-Z]/.test(lit[1])) continue;
    for (const slot of lit[1].matchAll(/\$\{([\s\S]*?)\}/g)) {
      const expr = slot[1].trim();
      if (SAFE_CALL.test(expr) || FLAG_EXPR.test(expr) || MARKUP_NAME.test(expr)) continue;
      n++;
    }
  }
  return n;
}

const RATCHETS = [
  { id: 'external-url', label: 'external URLs in js/',
    scope: () => sources, count: countExternalUrls,
    hint: 'vendor it under vendor/ and load it from there (vendor/README.md)' },
  { id: 'hardcoded-colour', label: 'hard-coded colours in js/tabs/',
    scope: () => sources.filter(f => rel(f).startsWith('js/tabs/')), count: countColours,
    hint: 'use a token from css/tokens.css, or the light theme will never work' },
  { id: 'unescaped-markup', label: 'unescaped ${…} inside markup',
    scope: () => sources, count: countUnescaped,
    hint: 'wrap it in escHtml() — t() does not escape' },
];

const baseline = existsSync(BASELINE_PATH)
  ? JSON.parse(readFileSync(BASELINE_PATH, 'utf8'))
  : {};

const current = {};
for (const r of RATCHETS) {
  current[r.id] = {};
  for (const f of r.scope()) {
    const n = r.count(code.get(f));
    if (n) current[r.id][rel(f)] = n;
  }
}

if (UPDATE) {
  writeFileSync(BASELINE_PATH, JSON.stringify(current, null, 2) + '\n');
  console.log(`ui-lint: baseline rewritten from disk → ${relative(ROOT, BASELINE_PATH)}`);
  console.log('Read the diff before committing: a number that went UP is a regression being blessed.');
  process.exit(0);
}

const summary = [];
for (const r of RATCHETS) {
  const base = baseline[r.id] || {};
  const files = new Set([...Object.keys(base), ...Object.keys(current[r.id])]);
  let now = 0, was = 0;
  for (const f of [...files].sort()) {
    const a = current[r.id][f] || 0;
    const b = base[f] || 0;
    now += a; was += b;
    if (a > b)
      errors.push(`${f}: ${r.label} went from ${b} to ${a} — ${r.hint}`);
    else if (a < b)
      warnings.push(`${f}: ${r.label} down from ${b} to ${a} — run --update to lock the improvement in`);
  }
  summary.push({ id: r.id, label: r.label, now, was });
}

// ── output ───────────────────────────────────────────────────────────────────
if (JSON_OUT) {
  console.log(JSON.stringify({ summary, errors, warnings, current }, null, 2));
} else {
  console.log(`ui-lint — ${sources.length} source files\n`);
  for (const s of summary) {
    const delta = s.now === s.was ? 'at baseline'
                : s.now > s.was ? `ABOVE baseline (${s.was})`
                : `below baseline (${s.was})`;
    console.log(`  ${String(s.now).padStart(4)}  ${s.label.padEnd(34)} ${delta}`);
  }
  console.log();
  for (const w of warnings) console.log(`  warning  ${w}`);
  for (const e of errors) console.log(`  ERROR    ${e}`);
  console.log(`\n${errors.length} error(s), ${warnings.length} warning(s)`);
}

process.exit(errors.length ? 1 : 0);
