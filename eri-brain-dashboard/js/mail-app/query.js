// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the search operators. Pure. Same syntax as the server and the classic page (`from: to: subject:
 * in: label: has:attachment has:invite before: after: is:`; `in:all` = every folder): the filter chips WRITE this text and the text is parsed back into chips,
 * so there is one source of truth. A leading `-` negates an operator. Quotes group words: `subject:"quarterly plan"`.
 * The text lives in memory only: it is never put in the URL, the history or the storage.
 */
export const OPERATORS = ['from', 'to', 'subject', 'in', 'label', 'has', 'is', 'before', 'after'];
const VALUES = { has: ['attachment', 'invite'], is: ['unread', 'read', 'starred'], in: ['inbox', 'sent', 'drafts', 'archive', 'spam', 'trash', 'all'] };
export const operatorValues = op => VALUES[op] || [];

const DATE = /^\d{4}-\d{2}-\d{2}$/;
export const validDate = v => {
  if (!DATE.test(v)) return false;
  const d = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === v;     // 2026-02-30 is not a date
};

/** Split on spaces, keeping quoted groups together (`subject:"a b"` stays one token). */
function tokens(q) {
  const out = [];
  let cur = '', quote = false;
  for (const ch of String(q || '')) {
    if (ch === '"') { quote = !quote; cur += ch; }
    else if (/\s/.test(ch) && !quote) { if (cur) out.push(cur); cur = ''; }
    else cur += ch;
  }
  if (cur) out.push(cur);
  return out;
}
const unq = v => String(v).replace(/^"(.*)"$/, '$1');

/** `parse('from:bob has:attachment "big plan"')` → `{ terms: ['big plan'], ops: [{ key:'from', value:'bob', neg:false }, …], errors: [] }`. */
export function parse(q) {
  const terms = [], ops = [], errors = [];
  for (const tok of tokens(q)) {
    const m = /^(-?)([a-z]+):(.*)$/i.exec(tok);
    const key = m && m[2].toLowerCase();
    if (m && OPERATORS.includes(key) && m[3] !== '') {
      const value = unq(m[3]);
      if ((key === 'before' || key === 'after') && !validDate(value)) { errors.push({ key, value, why: 'date' }); continue; }
      if (key === 'has' && !VALUES.has.includes(value.toLowerCase())) { errors.push({ key, value, why: 'value' }); continue; }
      if (key === 'is' && !VALUES.is.includes(value.toLowerCase())) { errors.push({ key, value, why: 'value' }); continue; }
      ops.push({ key, value: ['has', 'is', 'in'].includes(key) ? value.toLowerCase() : value, neg: m[1] === '-' });
    } else terms.push(unq(tok));
  }
  return { terms, ops, errors };
}

const q = v => (/[\s"]/.test(v) ? `"${v.replace(/"/g, '')}"` : v);
/** The text of a parsed query (operators first, then the words). */
export function serialize(p) {
  return [...p.ops.map(o => `${o.neg ? '-' : ''}${o.key}:${q(o.value)}`), ...p.terms.map(t => (/\s/.test(t) ? `"${t}"` : t))].join(' ');
}

/** Set an operator (replacing the same key unless it can repeat), or remove it with an empty value. */
export function setOp(text, key, value, { neg = false, repeat = false } = {}) {
  const p = parse(text);
  if (!repeat) p.ops = p.ops.filter(o => o.key !== key);
  if (value !== '' && value !== null && value !== undefined) p.ops.push({ key, value: String(value), neg });
  return serialize(p);
}
export function removeOp(text, key, value) {
  const p = parse(text);
  p.ops = p.ops.filter(o => !(o.key === key && (value === undefined || o.value === value)));
  return serialize(p);
}

/** Words to highlight in the results: plain terms and the values of from/subject/to (never of dates or flags). */
export function highlightTerms(p) {
  return [...p.terms, ...p.ops.filter(o => !o.neg && ['from', 'to', 'subject'].includes(o.key)).map(o => o.value)]
    .map(s => s.trim()).filter(s => s.length >= 2).slice(0, 8);
}

/** Does a conversation row match? (the demo source and the tests; the live source sends the text to the server). */
export function matches(row, p) {
  const hay = s => String(s || '').toLowerCase();
  const from = hay(`${(row.from && row.from.name) || ''} ${(row.from && row.from.addr) || ''}`);
  const base = hay(`${row.subject} ${row.snippet} ${from}`);
  if (!p.terms.every(t => base.includes(t.toLowerCase()))) return false;
  const day = String(row.date || '').slice(0, 10);
  for (const o of p.ops) {
    const v = o.value.toLowerCase();
    let hit;
    if (o.key === 'from') hit = from.includes(v);
    else if (o.key === 'to') hit = hay((row.to || []).join(' ')).includes(v);
    else if (o.key === 'subject') hit = hay(row.subject).includes(v);
    else if (o.key === 'has') hit = v === 'invite' ? (row.attachments || []).some(a => /\.ics$/i.test(String((a && a.name) || ''))) : !!(row.has_att || row.attachments);
    else if (o.key === 'is') hit = v === 'unread' ? !(row.flags || []).includes('seen') : v === 'read' ? (row.flags || []).includes('seen') : (row.flags || []).includes('flagged');
    else if (o.key === 'before') hit = day < v;
    else if (o.key === 'after') hit = day > v;
    else if (o.key === 'label') hit = (row.labels || []).map(hay).includes(v);
    else hit = true;                       // `in:` is the folder: handled by the caller
    if (o.neg ? hit : !hit) return false;
  }
  return true;
}
