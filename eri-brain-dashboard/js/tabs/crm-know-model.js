// SPDX-License-Identifier: MPL-2.0
// Contacts tab, «What the brain knows»: which memories are really ABOUT a contact. Pure: no DOM, no fetch.
//
// The old rule was «any name token appears as a word». A business named after a trade and a town
// («Acme plumber Springfield») then matched every memory that mentions the town. The rule now is:
//   1. linked first: a memory that carries the contact id (metadata or tag) is about them, no text test;
//   2. otherwise the whole name must appear as a PHRASE with word boundaries (case and accent blind),
//      or every distinctive token of a multi-word name must appear;
//   3. a token never counts alone when it is a stop word, a number, a generic business/place word,
//      one of the contact's own address cities, or it shows up in more than `commonLimit` of the candidates.

export const CAP = 5;
export const COMMON_LIMIT = 20;

/** Lower case, no accents, everything that is not a letter or digit becomes one space. */
export function norm(s) {
  return String(s || '').normalize('NFD').replace(/\p{M}+/gu, '').toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

const STOP = new Set(('the and for with from des les the del della dei delle degli dello un una uno une aux chez sur pour dans '
  + 'von der die das und mit bei zur zum los las del por con the dr mr mrs ms mme mlle sig sigra dott ing avv').split(/\s+/));
// street / place / trade words that describe a thing, not a person (small multilingual list; the rest is caught by `commonLimit`)
const GENERIC = new Set(('rue via viale corso piazza avenue av boulevard bd street st road rd strasse str calle plaza place '
  + 'ville city town paris london roma rome milano milan torino turin lyon marseille berlin madrid '
  + 'artisan plombier plombiere electricien serrurier garage societe company compagnie ltd sarl sas srl spa gmbh inc llc '
  + 'idraulico elettricista fabbro ristorante restaurant pizzeria hotel pharmacie farmacia cabinet studio agence agency '
  + 'service services assistance depannage urgence plumber electrician locksmith').split(/\s+/));
const BUSINESS_HINT = new Set(['artisan', 'plombier', 'plombiere', 'electricien', 'serrurier', 'garage', 'societe', 'company',
  'sarl', 'sas', 'srl', 'spa', 'gmbh', 'ltd', 'inc', 'llc', 'idraulico', 'elettricista', 'fabbro', 'ristorante', 'restaurant',
  'pizzeria', 'hotel', 'pharmacie', 'farmacia', 'cabinet', 'agence', 'agency', 'service', 'services', 'assistance', 'depannage',
  'urgence', 'plumber', 'electrician', 'locksmith']);

const toks = s => norm(s).split(' ').filter(Boolean);
const isNumeric = w => /^\d+$/.test(w);

function displayName(c) {
  return norm(String(c.complete_name || c.name || [c.first_name, c.last_name].filter(Boolean).join(' ')).replace(/\(.*?\)/g, ' '));
}

/** A business or service, not a person: digits in the name, a trade word, a company on file and no last name. */
export function isOrganisation(c) {
  const all = toks(displayName(c));
  if (all.some(w => isNumeric(w) || BUSINESS_HINT.has(w))) return true;
  if (!String(c.last_name || '').trim() && all.length >= 3) return true;
  return false;
}

/** Cities and places of the contact's own addresses, as tokens. */
function placeTokens(c) {
  const out = new Set();
  for (const a of c.addresses || []) for (const k of [a.city, a.province, a.street]) for (const w of toks(k)) out.add(w);
  return out;
}

/**
 * The name phrases and distinctive tokens to look for.
 * @param {object} c contact: first_name, last_name, nickname, complete_name, addresses?
 * @returns {{phrases: string[], tokens: string[], person: boolean}}
 */
export function nameProfile(c) {
  const person = !isOrganisation(c);
  const places = placeTokens(c);
  const full = displayName(c);
  const first = norm(c.first_name), last = norm(c.last_name);
  const phrases = new Set();
  if (full && toks(full).length >= 2) phrases.add(full);
  if (first && last) { phrases.add(`${first} ${last}`); phrases.add(`${last} ${first}`); }
  const nick = norm(c.nickname);
  if (nick.length >= 3 && !STOP.has(nick) && !GENERIC.has(nick)) phrases.add(nick);
  const tokens = [];
  for (const w of new Set([...toks(first), ...toks(last), ...toks(full)])) {
    if (w.length < 3 || isNumeric(w) || STOP.has(w) || GENERIC.has(w) || places.has(w)) continue;
    tokens.push(w);
  }
  return { phrases: [...phrases], tokens, person };
}

const textOf = m => String((m && (m.memory || m.text)) || '');
const padded = s => ` ${norm(s)} `;

/** Is this memory explicitly tied to the contact (metadata id or a `contact:<id>` tag)? */
export function isLinked(m, id) {
  const want = String(id);
  const md = (m && m.metadata) || {};
  for (const k of ['contact_id', 'person_id', 'crm_contact_id']) if (md[k] != null && String(md[k]) === want) return true;
  const tags = [...(Array.isArray(m && m.tags) ? m.tags : []), ...(Array.isArray(md.tags) ? md.tags : [])];
  return tags.some(x => ['contact:' + want, 'person:' + want, 'contact-' + want].includes(String(x).toLowerCase()));
}

/**
 * The memories that are really about the contact, best first, uncapped.
 * @param {object} c contact
 * @param {Array} memories candidates from the memory search
 * @param {{id?: string|number, commonLimit?: number}} [opts]
 * @returns {Array<{memory: object, text: string, rank: number, linked: boolean}>}
 */
export function relevantMemories(c, memories, opts = {}) {
  const commonLimit = opts.commonLimit ?? COMMON_LIMIT;
  const list = (Array.isArray(memories) ? memories : []).filter(m => textOf(m).trim());
  const { phrases, tokens, person } = nameProfile(c);
  const hay = list.map(m => padded(textOf(m)));
  // a token that sits in many of the person's memories says nothing about this contact
  const df = w => hay.reduce((n, h) => n + (h.includes(` ${w} `) ? 1 : 0), 0);
  const rare = tokens.filter(w => df(w) <= commonLimit);
  const out = [];
  list.forEach((m, i) => {
    const text = textOf(m);
    if (opts.id != null && isLinked(m, opts.id)) { out.push({ memory: m, text, rank: 1000 - i, linked: true }); return; }
    const h = hay[i];
    let score = 0;
    const phrase = phrases.filter(p => h.includes(` ${p} `));
    if (phrase.length) score = 100 + Math.max(...phrase.map(p => toks(p).length)) * 10;
    else if (rare.length >= 2 && rare.every(w => h.includes(` ${w} `))) score = 60 + rare.length;
    else if (person && tokens.length === 1 && rare.length === 1 && toks(displayName(c)).length === 1 && h.includes(` ${rare[0]} `)) score = 40;
    if (score) out.push({ memory: m, text, rank: score - i / 1000, linked: false });
  });
  return out.sort((a, b) => b.rank - a.rank);
}

/** `{shown, more}`: the first `cap` rows and how many are left behind «Show more». */
export function capList(rows, cap = CAP, expanded = false) {
  return expanded ? { shown: rows, more: 0 } : { shown: rows.slice(0, cap), more: Math.max(0, rows.length - cap) };
}

/** Role and organisation of a contact, for the first line of the card. */
export function roleLine(c) {
  const career = (c.information && c.information.career) || {};
  const job = String(c.job || career.job || '').trim(), co = String(c.company || career.company || '').trim();
  return job && co ? `${job} @ ${co}` : job || co;
}
