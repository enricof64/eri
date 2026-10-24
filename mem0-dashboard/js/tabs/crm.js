/**
 * Tab Contatti — le persone, da Monica CRM, e ciò che il brain sa su di loro.
 * Endpoint: GET /v1/crm/contacts, GET /v1/crm/contacts/{id},
 *           POST /v1/crm/contacts, PATCH /v1/crm/contacts/{id},
 *           POST /v1/crm/notes, POST /v1/crm/reminders,
 *           POST /v1/crm/contacts/{id}/birthday-notify,
 *           POST /v1/memories/search/ (il blocco «Cosa sa il brain»).
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3).
 *
 * ══ DUE COLONNE INVECE DI UN MODAL ══════════════════════════════════════════
 * La specifica chiede «lista 280px + dettaglio», e il dettaglio è un pannello,
 * non una finestra. Non è un vezzo: sfogliare centinaia di contatti aprendo e chiudendo
 * un modal a ogni riga è il gesto sbagliato per l'unico compito della sezione.
 * La lista è il proprio contenitore di scorrimento, che è anche ciò che fa
 * funzionare le lettere `sticky` — in #main scorrevano via con tutto il resto.
 *
 * ══ «COSA SA IL BRAIN»: PERCHÉ NON È LA RICERCA SEMANTICA NUDA ══════════════
 * La fase 9 del piano lo definisce come «POST /v1/memories/search/ filtrata sul
 * nome del contatto — nuovo, ma solo client». La prima metà è giusta: non esiste
 * nessun endpoint che leghi un contatto alle memorie, e cercarne uno è stato il
 * primo controllo fatto. La seconda metà, «filtrata sul nome», è esattamente il
 * punto in cui l'implementazione ingenua produce un dato falso.
 *
 * Provando con la query = nome completo del contatto, per alcuni contatti
 * la maggior parte dei risultati li riguarda davvero, per altri NESSUNO: la
 * ricerca vettoriale restituisce comunque righe con score simili, su tutt'altro
 * argomento. Mostrarle sotto il nome di quel contatto significherebbe scrivere sotto la sua scheda cose che non la
 * riguardano: il peggior modo di rompersi, perché sembra un dato.
 *
 * Quindi il filtro non è opzionale ed è LETTERALE: si tiene una memoria solo se
 * il nome (o il cognome) del contatto compare nel testo. Non è un ranking, è un
 * predicato verificabile — e l'etichetta a schermo dice qual è il criterio,
 * perché un blocco intitolato «cosa sa il brain» che in realtà mostra «memorie
 * in cui compare questo nome» sarebbe una promessa più grande del dato.
 * Quando non resta nulla, lo stato vuoto lo dice.
 */
import { api } from '../api.js';
import { escHtml, toast, spinner, empty, modal, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';

let root;
let crmAll = null;          // lista completa in cache
let crmTotal = 0;
let crmUser = null;         // utente a cui appartiene la cache
let crmQuery = '';
let selectedId = null;
/* L'ultimo dettaglio caricato, per intero. Serve al form di modifica: il
 * pannello mostra il nome composto e non i campi separati, e ricostruirli dal
 * DOM perderebbe soprannome e data di nascita — che PATCH invece scrive. */
let currentDetail = null;
/* Contatore di richieste del dettaglio. Su centinaia di righe si clicca più veloce di
 * quanto Monica risponda, e senza questo la risposta lenta del contatto
 * precedente sovrascriverebbe quella del contatto appena scelto. */
let detailToken = 0;

// ── helpers ───────────────────────────────────────────────────────────────────
function crmInitials(c) {
  const a = (c.first_name || '').trim().charAt(0);
  const b = (c.last_name || '').trim().charAt(0);
  return ((a + b) || (c.name || c.complete_name || '?').trim().charAt(0) || '?').toUpperCase();
}

/** Il sottotitolo di riga. La specifica lo chiama «relazione», ma il grafo delle
 *  relazioni di Monica è vuoto (love/family/friend/work: 0 contatti su tutti i
 *  contatti controllati) e la lista non lo trasporta comunque: l'unica cosa che
 *  l'API dà per ogni riga è lavoro e azienda. */
function crmSubtitle(c) {
  if (c.job && c.company) return `${c.job} @ ${c.company}`;
  return c.job || c.company || '';
}

/* Solo la data: nessun compleanno e nessuna attività ha un'ora, e `T12:00:00`
 * non è superfluo — 'YYYY-MM-DD' lo `Date` lo legge a mezzanotte UTC, e a ovest
 * di Greenwich la data mostrata scala di un giorno. */
function crmDate(v) {
  if (!v) return '';
  return d(`${String(v).slice(0, 10)}T12:00:00`, { dateStyle: 'medium' });
}

/** I token di nome usabili come predicato: ≥3 caratteri, senza il soprannome fra
 *  parentesi che Monica accoda al nome completo («Anna Bianchi (Anna)»). */
function nameTokens(c) {
  const raw = [c.first_name, c.last_name, (c.complete_name || '').replace(/\(.*?\)/g, '')];
  const out = new Set();
  for (const part of raw)
    for (const w of String(part || '').toLowerCase().split(/[^\p{L}\p{N}]+/u))
      if (w.length >= 3) out.add(w);
  return [...out];
}

// ── module entry points ───────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="cr-grid" aria-label="${escHtml(t('tab.crm.region'))}">
      <div class="cr-side">
        <div class="cr-bar">
          <label class="cr-search">
            <span class="cr-search-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
            <input id="crm-search" type="search" autocomplete="off"
                   placeholder="${escHtml(t('tab.crm.search_placeholder'))}"
                   aria-label="${escHtml(t('tab.crm.search_label'))}">
          </label>
          <button type="button" class="icon-btn cr-icon-btn" id="crm-refresh"
            title="${escHtml(t('tab.crm.refresh'))}"
            aria-label="${escHtml(t('tab.crm.refresh'))}">${icon('refresh', { size: 18 })}</button>
          <button type="button" class="cr-new" id="crm-new">${icon('person_add', { size: 18 })}${escHtml(t('tab.crm.new_short'))}</button>
        </div>
        <div id="crm-list" class="cr-list">${spinner()}</div>
      </div>
      <div id="crm-detail" class="cr-detail"></div>
    </section>`;

  root.addEventListener('click', handleClick);
  // Nessun debounce: il filtro è in memoria sui nomi già caricati, quindi
  // non c'è nessuna richiesta da risparmiare e un ritardo si sentirebbe solo.
  root.querySelector('#crm-search').addEventListener('input', e => {
    crmQuery = e.target.value;
    renderList();
  });

  await loadContacts();
}

export async function refresh() {
  crmAll = null;
  selectedId = null;
  await loadContacts();
}

// ── caricamento della lista ───────────────────────────────────────────────────
async function loadContacts() {
  const list = root.querySelector('#crm-list');
  if (!list) return;

  // Monica è personale: cambiare profilo cambia archivio, non filtro.
  if (crmUser !== state.user) { crmAll = null; crmUser = state.user; selectedId = null; }

  if (!crmAll) {
    list.innerHTML = spinner();
    try {
      const r = await fetch(`/api/v1/crm/contacts?user_id=${encodeURIComponent(state.user)}`);
      if (r.status === 503) {
        // 503 non è un errore da mostrare come tale: significa «questo profilo
        // non ha un account Monica», che è una configurazione, non un guasto.
        list.innerHTML = `<div class="empty">
          <div class="cr-empty-glyph" aria-hidden="true">${icon('group', { size: 28 })}</div>
          <div>${escHtml(t('tab.crm.no_crm', { user: state.user }))}</div>
          <div class="cr-empty-hint">${escHtml(t('tab.crm.no_crm_hint'))}</div>
        </div>`;
        renderDetail();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      // Ordinamento con `sensitivity:'base'` sulla lingua attiva e non su 'it'
      // cablato: è la stessa ragione per cui le date passano da d().
      crmAll = (j.contacts || []).slice().sort((a, b) =>
        String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' }));
      crmTotal = j.total || crmAll.length;
    } catch (e) {
      list.innerHTML = empty(t('tab.crm.error', { message: e.message }));
      return;
    }
  }

  renderList();
  renderDetail();
}

function renderList() {
  const list = root.querySelector('#crm-list');
  if (!list || !crmAll) return;
  const needle = crmQuery.trim().toLowerCase();
  const shown = needle
    ? crmAll.filter(c =>
        String(c.name || '').toLowerCase().includes(needle) ||
        crmSubtitle(c).toLowerCase().includes(needle))
    : crmAll;

  if (!shown.length) {
    list.innerHTML = `<div class="empty">${escHtml(t('tab.crm.empty'))}</div>`;
    return;
  }

  // Etichetta di conteggio: mono maiuscola come tutte le label del design.
  let html = `<div class="cr-count">${escHtml(needle
    ? t('tab.crm.count_filtered', { count: shown.length, total: n(crmTotal) })
    : t('tab.crm.count', { count: crmTotal }))}</div>`;

  let letter = '';
  for (const c of shown) {
    const L = (String(c.name || '#').trim().charAt(0) || '#').toUpperCase();
    const cur = /[\p{L}]/u.test(L) ? L : '#';
    if (cur !== letter) {
      letter = cur;
      html += `<div class="cr-letter">${escHtml(letter)}</div>`;
    }
    const sub = crmSubtitle(c);
    const active = String(c.id) === String(selectedId);
    html += `<button type="button" class="cr-row${active ? ' active' : ''}"
        data-action="open-contact" data-id="${escHtml(String(c.id))}"
        aria-current="${active ? 'true' : 'false'}">
      <span class="cr-av cr-av--s" aria-hidden="true">${escHtml(crmInitials(c))}</span>
      <span class="cr-row-main">
        <span class="cr-row-name">${escHtml(c.name || '—')}</span>
        ${sub ? `<span class="cr-row-sub">${escHtml(sub)}</span>` : ''}
      </span>
    </button>`;
  }
  list.innerHTML = html;
}

// ── pannello di dettaglio ─────────────────────────────────────────────────────
/** Stato «niente scelto»: uno slot tratteggiato, che nel design è la forma di
 *  «qui ci va qualcosa e non c'è ancora», non un errore. */
function renderDetail() {
  const el = root.querySelector('#crm-detail');
  if (!el) return;
  root.querySelector('.cr-grid')?.classList.remove('has-detail');
  el.innerHTML = `<div class="cr-placeholder">
    <div class="cr-empty-glyph" aria-hidden="true">${orb(64, { nohalo: true })}</div>
    <div>${escHtml(t('tab.crm.pick'))}</div>
    <div class="cr-empty-hint">${escHtml(t('tab.crm.pick_hint'))}</div>
  </div>`;
}

async function openContact(id) {
  const el = root.querySelector('#crm-detail');
  if (!el) return;
  selectedId = id;
  renderList();                       // marca la riga attiva subito
  const token = ++detailToken;
  el.innerHTML = spinner();
  // On a phone the list gives way to the detail (list → detail, DESIGN.md
  // mobile rules); «‹ Contatti» brings the list back.
  root.querySelector('.cr-grid')?.classList.add('has-detail');
  if (window.matchMedia('(max-width: 899.98px)').matches) window.scrollTo(0, 0);

  try {
    const r = await fetch(`/api/v1/crm/contacts/${encodeURIComponent(id)}?user_id=${encodeURIComponent(state.user)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (token !== detailToken) return;         // un clic più recente ha vinto
    renderContact(id, data);
    // Le memorie arrivano dopo: sono una seconda chiamata e il resto della
    // scheda non deve aspettarla.
    loadBrainFacts(id, data.contact || {}, token);
  } catch (e) {
    if (token !== detailToken) return;
    el.innerHTML = empty(t('tab.crm.error', { message: e.message }));
  }
}

/** Un blocco con etichetta mono maiuscola. Restituisce '' se è vuoto: una
 *  sezione intitolata «INDIRIZZI» senza indirizzi è rumore, e su una scheda che
 *  ne ha sette diventa una pagina di titoli. */
function section(label, inner) {
  if (!inner) return '';
  return `<section class="cr-block">
    <h3 class="cr-label">${escHtml(label)}</h3>
    ${inner}</section>`;
}

/** Material icon per contact field type (they were mono glyphs). */
const FIELD_ICON = { email: 'mail', phone: 'call', other: 'open_in_new' };
function fieldIconName(type) { return FIELD_ICON[type] || FIELD_ICON.other; }

/** A fact of the grid: mono label, value. '' when there is no value. */
function fact(label, value) {
  if (!value) return '';
  return `<div class="cr-fact-cell"><span class="cr-fact-l">${escHtml(label)}</span><span class="cr-fact-v">${escHtml(value)}</span></div>`;
}

function renderContact(id, data) {
  const el = root.querySelector('#crm-detail');
  currentDetail = data;
  const c = data.contact || {};
  const info = c.information || {};
  const career = info.career || {};
  const sub = crmSubtitle({ job: career.job, company: career.company });
  const bday = crmDate(info.dates?.birthdate?.date);
  const initials = crmInitials(c);
  const tags = data.tags || [];
  const bdayOn = tags.includes('notifica-compleanno');

  const fields = (data.fields || []).map(f => {
    const value = String(f.value || '');
    let val = escHtml(value);
    if (f.type === 'email') val = `<a href="mailto:${escHtml(value)}">${escHtml(value)}</a>`;
    else if (f.type === 'phone') val = `<a href="tel:${escHtml(value.replace(/\s+/g, ''))}">${escHtml(value)}</a>`;
    return `<div class="cr-field"><span class="cr-glyph" aria-hidden="true">${icon(fieldIconName(f.type), { size: 17 })}</span>${val}</div>`;
  }).join('');

  const addresses = (data.addresses || []).map(a => {
    const parts = [a.street, a.city, a.postal_code, a.province,
      (a.country && a.country.name) || a.country].filter(x => x && typeof x === 'string');
    if (!parts.length) return '';
    return `<div class="cr-field"><span class="cr-glyph" aria-hidden="true">${icon('home', { size: 17 })}</span>${escHtml(parts.join(', '))}</div>`;
  }).join('');

  // ATTIVITÀ RECENTE: data mono in colonna fissa + testo, righe divise da un
  // bordo inferiore. La colonna fissa è ciò che incolonna le date fra le righe.
  const activities = (data.activities || []).map(a => `
    <div class="cr-act">
      <span class="cr-act-when">${escHtml(crmDate(a.happened_at))}</span>
      <span class="cr-act-body">${escHtml(a.summary || '')}${
        a.description ? `<span class="cr-act-desc">${escHtml(a.description)}</span>` : ''}</span>
    </div>`).join('');

  const notes = (data.notes || []).map(x => `
    <div class="cr-note">
      <p class="cr-note-body">${escHtml(x.body || '')}</p>
      ${x.created_at ? `<span class="cr-note-when">${escHtml(crmDate(x.created_at))}</span>` : ''}
    </div>`).join('');

  const reminders = (data.reminders || []).map(rm => `
    <div class="cr-field">
      <span class="cr-glyph" aria-hidden="true">${icon('schedule', { size: 17 })}</span>
      ${escHtml(rm.title || '')} — ${escHtml(crmDate(rm.next_expected_date || rm.initial_date))}
      ${rm.frequency_type && rm.frequency_type !== 'one_time'
        ? `<span class="cr-freq">${escHtml(t(`tab.crm.freq_${rm.frequency_type}`, null, rm.frequency_type))}</span>` : ''}
    </div>`).join('');

  const tagChips = tags.map(x => `<span class="cr-tag">${escHtml(x)}</span>`).join('');

  // The facts grid (DESIGN.md §4): the short facts as cells, then the longer
  // blocks as cards in the same auto-fit grid.
  const factsHtml = fact(t('tab.crm.fact_role'), sub)
    + fact(t('tab.crm.fact_birthday'), bday)
    + fact(t('tab.crm.fact_nickname'), c.nickname || '');

  const cardsHtml = section(t('tab.crm.sec_contacts'), fields)
    + section(t('tab.crm.sec_addresses'), addresses)
    + section(t('tab.crm.sec_reminders'), reminders)
    + section(t('tab.crm.sec_activity'), activities || '<p class="cr-none">' + escHtml(t('tab.crm.no_activity')) + '</p>')
    + section(t('tab.crm.sec_notes'), notes);

  el.innerHTML = `
    <button type="button" class="cr-back" data-action="back">${icon('arrow_back', { size: 18 })}${escHtml(t('tab.crm.back'))}</button>
    <div class="cr-head">
      <span class="cr-av cr-av--l" aria-hidden="true">${escHtml(initials)}</span>
      <div class="cr-head-main">
        <h2 class="cr-name">${escHtml(c.complete_name || c.first_name || '—')}</h2>
        ${sub ? `<div class="cr-meta">${escHtml(sub)}</div>` : ''}
        ${tagChips ? `<div class="cr-tags">${tagChips}</div>` : ''}
      </div>
      <div class="cr-head-acts">
        <button type="button" class="cr-btn" data-action="add-note">${icon('sticky_note_2', { size: 16 })}${escHtml(t('tab.crm.add_note_short'))}</button>
        <button type="button" class="cr-btn" data-action="add-reminder">${icon('notifications', { size: 16 })}${escHtml(t('tab.crm.add_reminder_short'))}</button>
        <button type="button" class="icon-btn" data-action="edit-contact"
          title="${escHtml(t('tab.crm.edit'))}" aria-label="${escHtml(t('tab.crm.edit'))}">${icon('edit', { size: 17 })}</button>
      </div>
    </div>
    ${c.description ? `<p class="cr-desc">${escHtml(c.description)}</p>` : ''}
    <!-- Il promemoria del compleanno è un interruttore, non un comando: prende
         aria-pressed e la classe .active, così lo stato è leggibile anche da chi
         non vede il colore. -->
    <button type="button" class="cr-toggle${bdayOn ? ' active' : ''}" data-action="bday-toggle"
        data-id="${escHtml(String(id))}" aria-pressed="${bdayOn ? 'true' : 'false'}">
      <span class="cr-toggle-dot" aria-hidden="true"></span>${escHtml(t('tab.crm.birthday_notify'))}
    </button>

    <section class="cr-brain" aria-labelledby="cr-brain-h">
      <div class="cr-brain-head">
        <span class="cr-brain-orb" aria-hidden="true">${orb(22, { nohalo: true })}</span>
        <h3 class="cr-label" id="cr-brain-h">${escHtml(t('tab.crm.sec_brain'))}</h3>
      </div>
      <p class="cr-hint">${escHtml(t('tab.crm.brain_hint'))}</p>
      <div id="crm-brain">${spinner()}</div>
    </section>

    ${factsHtml ? `<div class="cr-facts">${factsHtml}</div>` : ''}
    <div class="cr-cards">${cardsHtml}</div>`;
}

// ── «Cosa sa il brain» ────────────────────────────────────────────────────────
async function loadBrainFacts(id, c, token) {
  const slot = () => root.querySelector('#crm-brain');
  const name = (c.complete_name || c.first_name || '').replace(/\(.*?\)/g, '').trim();
  const tokens = nameTokens(c);
  if (!name || !tokens.length) {
    if (slot() && token === detailToken) slot().innerHTML = `<p class="cr-none">${escHtml(t('tab.crm.brain_empty'))}</p>`;
    return;
  }
  try {
    const data = await api('/v1/memories/search/', {
      body: { query: name, user_id: state.user, limit: 25 }, abortKey: 'crmbrain'
    });
    if (token !== detailToken || !slot()) return;
    // Whole words, not substrings: «Rossi» must not match «prossima».
    const words = m => new Set(String(m.memory || m.text || '').toLowerCase().split(/[^\p{L}\p{N}]+/u));
    const hits = (data.results || data || []).filter(m => {
      const ws = words(m);
      return tokens.some(w => ws.has(w));
    });
    if (!hits.length) {
      slot().innerHTML = `<p class="cr-none">${escHtml(t('tab.crm.brain_empty'))}</p>`;
      return;
    }
    // Otto righe: il blocco vive accanto ad ATTIVITÀ in una colonna da 250px, e
    // oltre quella soglia diventa la sezione più lunga della scheda.
    slot().innerHTML = hits.slice(0, 8).map(m => `
      <div class="cr-fact">
        <span class="cr-glyph cr-glyph--fact tdot" data-tone="lilac" aria-hidden="true"></span>
        <span class="cr-fact-text">${escHtml(m.memory || m.text || '')}</span>
      </div>`).join('');
  } catch (e) {
    if (e.name === 'AbortError' || token !== detailToken || !slot()) return;
    slot().innerHTML = `<p class="cr-none">${escHtml(t('tab.crm.error', { message: e.message }))}</p>`;
  }
}

// ── delega degli eventi ───────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('#crm-refresh')) { crmAll = null; selectedId = null; loadContacts(); return; }
  if (e.target.closest('#crm-new')) { openContactForm(); return; }

  const row = e.target.closest('[data-action="open-contact"]');
  if (row) { openContact(row.dataset.id); return; }

  if (!selectedId) return;
  if (e.target.closest('[data-action="back"]')) { selectedId = null; renderList(); renderDetail(); return; }
  if (e.target.closest('[data-action="add-note"]')) { openNoteForm(selectedId); return; }
  if (e.target.closest('[data-action="add-reminder"]')) { openReminderForm(selectedId); return; }
  if (e.target.closest('[data-action="edit-contact"]')) { openEditFromCurrent(); return; }
  const bday = e.target.closest('[data-action="bday-toggle"]');
  if (bday) { toggleBirthday(bday); return; }
}

/* La modifica riparte dalla risposta già in memoria e non da una seconda GET:
 * `currentDetail` è la stessa che il pannello sta mostrando, campi separati
 * compresi. Ricavarli dal DOM avrebbe perso soprannome e data di nascita, che
 * il pannello non stampa ma il PATCH sovrascrive. */
function openEditFromCurrent() {
  const c = currentDetail?.contact;
  if (!c) return;
  openContactForm({
    id: selectedId,
    first_name: c.first_name,
    last_name: c.last_name,
    nickname: c.nickname,
    description: c.description,
    birthdate: String(c.information?.dates?.birthdate?.date || '').slice(0, 10),
  });
}

async function toggleBirthday(btn) {
  const on = btn.getAttribute('aria-pressed') === 'true';
  btn.disabled = true;
  try {
    await api(`/v1/crm/contacts/${btn.dataset.id}/birthday-notify`, {
      method: 'POST', body: { enabled: !on, user_id: state.user }
    });
    toast(t(on ? 'tab.crm.bday_off' : 'tab.crm.bday_on'));
    openContact(btn.dataset.id);        // il tag arriva da Monica: si rilegge
  } catch (err) {
    btn.disabled = false;
    toast(t('tab.crm.error', { message: err.message }));
  }
}

// ── form ──────────────────────────────────────────────────────────────────────
function openNoteForm(id) {
  const bk = modal(`
    <h2 id="cr-note-title" class="cr-modal-title">${escHtml(t('tab.crm.note_title'))}</h2>
    <textarea id="cr-note-body" rows="4" class="cr-modal-text"
              placeholder="${escHtml(t('tab.crm.note_placeholder'))}"
              aria-label="${escHtml(t('tab.crm.note_label'))}"></textarea>
    <div class="cr-modal-actions">
      <button class="btn" data-action="n-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="n-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-note-title');
  setTimeout(() => bk.querySelector('#cr-note-body').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'n-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'n-save') return;
    const body = bk.querySelector('#cr-note-body').value.trim();
    if (!body) return;
    try {
      await api('/v1/crm/notes', { body: { contact_id: parseInt(id, 10), body, user_id: state.user } });
      bk.remove();
      toast(t('tab.crm.note_saved'));
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

function openReminderForm(id) {
  const bk = modal(`
    <h2 id="cr-rem-title" class="cr-modal-title">${escHtml(t('tab.crm.rem_title'))}</h2>
    <div class="cr-modal-col">
      <input id="cr-rem-what" type="text" placeholder="${escHtml(t('tab.crm.rem_what'))}"
             aria-label="${escHtml(t('tab.crm.rem_what'))}">
      <div class="cr-modal-row">
        <input id="cr-rem-date" type="date" aria-label="${escHtml(t('tab.crm.rem_date'))}">
        <select id="cr-rem-freq" aria-label="${escHtml(t('tab.crm.rem_freq'))}">
          <option value="one_time">${escHtml(t('tab.crm.freq_one_time'))}</option>
          <option value="week">${escHtml(t('tab.crm.freq_week'))}</option>
          <option value="month">${escHtml(t('tab.crm.freq_month'))}</option>
          <option value="year">${escHtml(t('tab.crm.freq_year'))}</option>
        </select>
      </div>
      <div class="cr-modal-actions">
        <button class="btn" data-action="r-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="r-save">${escHtml(t('tab.crm.rem_create'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-rem-title');
  setTimeout(() => bk.querySelector('#cr-rem-what').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'r-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'r-save') return;
    const title = bk.querySelector('#cr-rem-what').value.trim();
    const date = bk.querySelector('#cr-rem-date').value;
    if (!title || !date) { toast(t('tab.crm.rem_required')); return; }
    try {
      await api('/v1/crm/reminders', { body: {
        contact_id: parseInt(id, 10), title, initial_date: date,
        frequency_type: bk.querySelector('#cr-rem-freq').value, user_id: state.user } });
      bk.remove();
      toast(t('tab.crm.rem_created'));
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

/* Creazione e modifica sono lo stesso form con due differenze reali: in modifica
 * il nome arriva già spezzato da Monica, e email/telefono non ci sono perché
 * PATCH non li tocca — mostrarli vuoti farebbe credere di poterli cancellare. */
function openContactForm(c = null) {
  const isEdit = !!c?.id;
  const bk = modal(`
    <h2 id="cr-form-title" class="cr-modal-title">${escHtml(t(isEdit ? 'tab.crm.form_edit' : 'tab.crm.form_new'))}</h2>
    <div class="cr-modal-col">
      <div class="cr-modal-row">
        <input id="cr-first" type="text" value="${escHtml(first0 || '')}"
               placeholder="${escHtml(t('tab.crm.first_name'))}" aria-label="${escHtml(t('tab.crm.first_name'))}">
        <input id="cr-last" type="text" value="${escHtml(rest.join(' '))}"
               placeholder="${escHtml(t('tab.crm.last_name'))}" aria-label="${escHtml(t('tab.crm.last_name'))}">
      </div>
      <input id="cr-nick" type="text" placeholder="${escHtml(t('tab.crm.nickname'))}"
             aria-label="${escHtml(t('tab.crm.nickname'))}">
      <label class="cr-modal-field">${escHtml(t('tab.crm.birthday'))}
        <input id="cr-bday" type="date"></label>
      ${isEdit ? '' : `
      <input id="cr-email" type="email" placeholder="${escHtml(t('tab.crm.email'))}"
             aria-label="${escHtml(t('tab.crm.email'))}">
      <input id="cr-phone" type="tel" placeholder="${escHtml(t('tab.crm.phone'))}"
             aria-label="${escHtml(t('tab.crm.phone'))}">`}
      <textarea id="cr-desc" rows="2" placeholder="${escHtml(t('tab.crm.description'))}"
                aria-label="${escHtml(t('tab.crm.description'))}">${escHtml(c?.description || '')}</textarea>
      <div class="cr-modal-actions">
        <button class="btn" data-action="c-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="c-save">${escHtml(t('common.save'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-form-title');
  setTimeout(() => bk.querySelector('#cr-first').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'c-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'c-save') return;
    const first = bk.querySelector('#cr-first').value.trim();
    if (!first) { toast(t('tab.crm.name_required')); return; }
    const body = {
      first_name: first,
      last_name: bk.querySelector('#cr-last').value.trim(),
      nickname: bk.querySelector('#cr-nick').value.trim(),
      description: bk.querySelector('#cr-desc').value.trim(),
      birthdate: bk.querySelector('#cr-bday').value || null,
      user_id: state.user,
    };
    try {
      if (isEdit) {
        await api(`/v1/crm/contacts/${c.id}`, { method: 'PATCH', body });
        toast(t('tab.crm.updated'));
      } else {
        body.email = bk.querySelector('#cr-email').value.trim() || null;
        body.phone = bk.querySelector('#cr-phone').value.trim() || null;
        await api('/v1/crm/contacts', { body });
        toast(t('tab.crm.created'));
      }
      bk.remove();
      crmAll = null;
      await loadContacts();
      if (isEdit) openContact(c.id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}
