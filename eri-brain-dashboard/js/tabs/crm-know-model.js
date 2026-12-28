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
export function nameProfile(c, shared = new Set()) {
  const person = !isOrganisation(c);
  const places = placeTokens(c);
  const full = displayName(c);
  const first = norm(c.first_name), last = norm(c.last_name);
  const phrases = new Set();
  if (full && toks(full).length >= 2) phrases.add(full);
  if (first && last) { phrases.add(`${first} ${last}`); phrases.add(`${last} ${first}`); }
  const nick = norm(c.nickname);
  if (nick.length >= 3 && !STOP.has(nick) && !GENERIC.has(nick) && !shared.has(nick)) phrases.add(nick);
  const tokens = [];
  for (const w of new Set([...toks(first), ...toks(last), ...toks(full)])) {
    if (w.length < 3 || isNumeric(w) || STOP.has(w) || GENERIC.has(w) || places.has(w) || shared.has(w)) continue;
    tokens.push(w);
  }
  return { phrases: [...phrases], tokens, person };
}

const textOf = m => String((m && (m.memory || m.text)) || '');
const padded = s => ` ${norm(s)} `;

/**
 * Token → ids of the contacts that carry it (first name, last name, nickname, display name). Build it ONCE per contact list
 * (the dashboard caches it with the list) and pass it as `opts.index`.
 * @param {Array<object>} contacts
 */
export function buildNameIndex(contacts) {
  const idx = new Map();
  (Array.isArray(contacts) ? contacts : []).forEach((k, i) => {
    const id = String(k.id ?? `#${i}`);
    for (const w of new Set([...toks(k.first_name), ...toks(k.last_name), ...toks(k.nickname), ...toks(displayName(k))])) {
      if (!idx.has(w)) idx.set(w, new Set());
      idx.get(w).add(id);
    }
  });
  return idx;
}

/** Tokens of THIS contact that another contact carries too: they identify nobody and never match alone. */
function sharedTokens(c, index) {
  const out = new Set();
  if (!(index instanceof Map)) return out;
  const me = c.id != null ? String(c.id) : null;
  const mine = new Set([...toks(c.first_name), ...toks(c.last_name), ...toks(c.nickname), ...toks(displayName(c))]);
  for (const w of mine) {
    const ids = index.get(w);
    if (ids && [...ids].some(x => x !== me)) out.add(w);
  }
  return out;
}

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
  const shared = sharedTokens(c, opts.index);
  const { phrases, tokens, person } = nameProfile(c, shared);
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

// ── tidy: stubs, label + value, near-duplicates, identity data ───────────────────────────────────────
// Identity-document facts (residence, birth date and place, citizenship, ID expiry, tax and ID numbers) are
// sensitive: they never sit in the generic list. They are grouped in one collapsed row that only the person
// they are about (`is_self`) sees; for any other contact they are dropped from the card.
const IDENTITY = [
  'residenza', 'domicilio', 'data di nascita', 'luogo di nascita', 'nato a', 'nata a', 'nato il', 'nata il', 'cittadinanza',
  'nazionalita', 'carta d identita', 'documento d identita', 'documento di identita', 'scadenza carta', 'scadenza documento',
  'scadenza passaporto', 'scadenza patente', 'codice fiscale', 'partita iva', 'passaporto', 'patente di guida', 'numero documento',
  'residence', 'place of birth', 'date of birth', 'birth date', 'birthdate', 'born on', 'born in', 'citizenship', 'nationality',
  'id card', 'identity card', 'passport', 'tax id', 'tax number', 'social security',
  'date de naissance', 'lieu de naissance', 'nationalite', 'carte d identite', 'numero fiscal'];
const FUNCTION = new Set(['di', 'de', 'of', 'du', 'd', 'del', 'della', 'la', 'il', 'lo', 'l', 'le', 'the', 'a', 'e', 'and', 'et', 'is', 'e', 'est']);

/** Does the text talk about an identity-document attribute? */
export function isIdentityText(text) {
  const h = ` ${norm(text)} `;
  return IDENTITY.some(k => h.includes(` ${k} `));
}

/** A stub: only a label and the name («Residenza di Nova Bianchi»), the value is missing. */
export function isStub(text, c) {
  const nameToks = new Set(toks(displayName(c)));
  const rest = toks(text).filter(w => !nameToks.has(w) && !FUNCTION.has(w));
  if (!rest.length) return true;
  const n = toks(text);
  // «<one to three words> di <name>» and nothing after the name, no digits: a title, not a fact
  const full = displayName(c);
  if (full && n.length <= 6 && !n.some(isNumeric) && norm(text).endsWith(' ' + full)) {
    const head = norm(text).slice(0, -full.length - 1).split(' ');
    if (head.length >= 2 && head.length <= 4 && FUNCTION.has(head[head.length - 1])) return true;
  }
  return false;
}

/** «Residenza di Nova Bianchi: Via Luna 3»  →  «Residenza: Via Luna 3». Other texts come back unchanged. */
export function labelValue(text, c) {
  const names = [displayName(c), norm(c.first_name)].filter(Boolean);
  for (const nm of names) {
    const body = nm.split(' ').map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
    const m = new RegExp(`^(.{2,40}?)\\s+(?:di|de|of|du)\\s+${body}\\s*[:=\\-–—,]\\s*(\\S.*)$`, 'iu').exec(String(text).replace(/\s+/g, ' ').trim());
    if (m) return `${m[1].trim().replace(/^./u, ch => ch.toUpperCase())}: ${m[2].trim()}`;
  }
  return text;
}

const bag = s => new Set(toks(s).filter(w => w.length > 2 && !FUNCTION.has(w)));
/** Near-duplicates: a row whose words are almost all in a better-ranked row (or the reverse) is dropped. */
function dedupe(rows) {
  const kept = [];
  for (const r of rows) {
    const b = bag(r.text);
    const dup = kept.some(k => {
      const kb = bag(k.text);
      const inter = [...b].filter(w => kb.has(w)).length;
      return inter / Math.max(1, Math.min(b.size, kb.size)) >= 0.8 && inter / Math.max(1, Math.max(b.size, kb.size)) >= 0.6;
    });
    if (!dup) kept.push(r);
  }
  return kept;
}

/**
 * What the card shows: `about` (ranked, tidy, value with label), `identity` (only for the person themselves, else empty).
 * @returns {{about: Array, identity: Array, identityHidden: number}}
 */
export function knowledge(c, memories, opts = {}) {
  const all = relevantMemories(c, memories, opts);
  const about = [], identity = [];
  let hidden = 0;
  for (const r of all) {
    if (!r.linked && isStub(r.text, c)) continue;                 // a label with no value says nothing
    const text = labelValue(r.text, c);
    if (isIdentityText(r.text)) {
      if (c.is_self) identity.push({ ...r, text }); else hidden++;
      continue;
    }
    about.push({ ...r, text });
  }
  return { about: dedupe(about), identity: dedupe(identity), identityHidden: hidden };
}
