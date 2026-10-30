/**
 * Tab Journal — diario datato: voci scritte a mano, digest automatici notturni,
 * riassunti delle conversazioni con gli agenti e diario vocale.
 * Endpoint: GET/POST /v1/journal/, DELETE /v1/memories/{id} (le voci sono
 * memorie con metadata.type = 'journal', da cui la cancellazione "altrove").
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3): sono
 * la stessa `innerHTML`, e riscriverla due volte vorrebbe dire ri-verificare due
 * volte la disciplina di escaping.
 */
import { api } from '../api.js';
import { escHtml, toast, modal, spinner, empty, icon } from '../ui.js';
import { recorderHtml, bindRecorder } from './voce.js';
import { state } from '../app.js';
import { t, d } from '../i18n.js';

let root;

/* Filtro attivo. Due assi indipendenti perché lo sono anche nella specifica:
 * "Ultimi 7 giorni / 30 giorni" restringe il *periodo* (e va al server come
 * date_from), "Solo digest / Solo vocali" restringe il *tipo* (e si applica sui
 * tag, che l'API già manda: nessun parametro server esiste per il tipo, e
 * inventarne uno qui vorrebbe dire chiedere all'API una cosa che non ha).
 * Dentro ogni asse i pulsanti si escludono a vicenda: "ultimi 7 e ultimi 30
 * giorni" insieme non significa niente. */
let days = null;      // 7 | 30 | null (tutto, entro il limite di 100 voci)
let onlyKind = null;  // 'digest' | 'voice' | null

/* Il tipo di una voce si legge dai suoi tag: è l'unico segnale che l'API dà, e
 * ogni produttore ne mette uno stabile (il cron dei digest, la pipeline vocale,
 * l'ingest di Hermes). L'ordine conta: una voce vocale ripresa dal digest ha
 * entrambi i tag, e "vocale" è l'informazione più specifica.
 *
 * Il colore è quello della specifica (README §Journal): vocale --cyan,
 * digest --amber, chat agente --violet. Una voce scritta a mano non è nessuno
 * dei tre e prende --border-2, il bordo neutro: non è un tipo mancante, è
 * l'assenza di automazione.
 *
 * Il quarto tipo NON è nella specifica e c'è per una ragione misurata: sulle 81
 * voci di `alice`, 57 sono `supersession` e altre 10 fra `consolidation`,
 * `hygiene` e `cleanup`. Sono note di manutenzione della memoria, scritte dai job
 * notturni, e con i soli tre tipi del design finivano tutte nel bordo neutro
 * insieme alle voci scritte a mano — cioè il 70% del diario indistinguibile dal
 * 5% che l'utente ha scritto davvero. --text-dim, che è il token dei metadati:
 * si vedono, contano meno. */
const KINDS = [
  { id: 'voice',       tags: ['audio-diary'],              tone: 'aqua' },
  { id: 'digest',      tags: ['digest', 'journal-digest'], tone: 'amber' },
  { id: 'agent',       tags: ['hermes-chat'],              tone: 'lilac' },
  { id: 'maintenance', tags: ['supersession', 'consolidation', 'full-consolidation',
                             'hygiene', 'cleanup'],        tone: '' },
];
// The filter chips of the redesign: Tutto · Digest · Vocali · Sistema (the
// nightly maintenance notes).
const FILTERS = [['', 'all'], ['digest', 'digest'], ['voice', 'voice'], ['maintenance', 'system']];

function kindOf(tags) {
  const set = new Set(tags || []);
  return KINDS.find(k => k.tags.some(x => set.has(x))) || null;
}

/* Tags that say where an entry comes from get a tone; the rest stay neutral:
 * colouring every tag is colouring none. */
const TAG_TONES = { 'supersession': 'rose', 'hermes-chat': 'lilac', 'journal-digest': 'amber',
  'digest': 'amber', 'audio-diary': 'aqua' };

function tagBadge(tag) {
  const tone = TAG_TONES[tag] || '';
  return `<span class="jr-tag"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>#${escHtml(tag)}</span>`;
}

/** ISO 'YYYY-MM-DD' di oggi meno `n` giorni, che è ciò che l'API accetta. */
function isoDaysAgo(n) {
  const dt = new Date();
  dt.setDate(dt.getDate() - n);
  return dt.toISOString().slice(0, 10);
}

/* Intestazione di giornata: il "kicker" della specifica, mono e maiuscolo.
 * `T12:00:00` non è superfluo — 'YYYY-MM-DD' da solo lo `Date` lo interpreta a
 * mezzanotte UTC, e a ovest di Greenwich la data mostrata scala di un giorno.
 * Mezzogiorno locale è a prova di qualunque fuso. Il maiuscolo lo fa il CSS:
 * `toUpperCase()` in JS sbaglia su alcune lingue e non si può disattivare. */
function dayLabel(iso) {
  if (!iso) return '—';
  return d(`${iso}T12:00:00`, { weekday: 'long', day: 'numeric', month: 'long' });
}

export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="jr-page" aria-label="${escHtml(t('tab.journal.region'))}">
      <div id="jr-recorder"></div>
      <div class="jr-bar">
        <div class="jr-filters" role="group" aria-label="${escHtml(t('tab.journal.filters_label'))}">
          ${FILTERS.map(([k, label]) => `<button type="button" class="jr-filter" data-kind="${escHtml(k)}">${escHtml(t(`tab.journal.kind.${label}`))}</button>`).join('')}
          <span class="jr-sep" aria-hidden="true"></span>
          <button type="button" class="jr-filter" data-days="7">${escHtml(t('tab.journal.filter_7d'))}</button>
          <button type="button" class="jr-filter" data-days="30">${escHtml(t('tab.journal.filter_30d'))}</button>
        </div>
        <button type="button" class="jr-add" id="journal-add">${icon('edit_note', { size: 18 })}${escHtml(t('tab.journal.add'))}</button>
      </div>
      <!-- An explicit range is not in the design: it stays because the presets
           only cover the last month (UI refactor plan §7.4). -->
      <details class="jr-range">
        <summary>${escHtml(t('tab.journal.range'))}</summary>
        <label class="jr-range-field">${escHtml(t('tab.journal.from'))} <input type="date" id="journal-from"></label>
        <label class="jr-range-field">${escHtml(t('tab.journal.to'))} <input type="date" id="journal-to"></label>
        <button type="button" class="jr-apply" id="journal-filter">${escHtml(t('tab.journal.apply'))}</button>
      </details>
      <div id="journal-list">${spinner()}</div>
    </section>`;
  const recBox = el.querySelector('#jr-recorder');
  recBox.innerHTML = recorderHtml();
  bindRecorder(recBox, () => load());
  el.addEventListener('click', handleClick);
  await load();
}

export async function refresh() { if (root) await load(); }

/** Marca i pulsanti attivi. Una classe e non uno `style` inline: lo stato attivo
 *  cambia bordo e fondo, due valori che dipendono dal tema. */
function syncFilters() {
  for (const b of root.querySelectorAll('.jr-filter')) {
    const active = b.dataset.days ? Number(b.dataset.days) === days
                                  : (b.dataset.kind || null) === onlyKind;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
  }
}

async function load() {
  const list = root.querySelector('#journal-list');
  list.innerHTML = spinner();
  syncFilters();

  const from = days ? isoDaysAgo(days) : root.querySelector('#journal-from').value;
  const to = days ? '' : root.querySelector('#journal-to').value;
  let path = `/v1/journal/?user_id=${encodeURIComponent(state.user)}&limit=100`;
  if (from) path += `&date_from=${encodeURIComponent(from)}`;
  if (to) path += `&date_to=${encodeURIComponent(to)}`;

  try {
    const data = await api(path);
    let entries = data.results || [];
    if (onlyKind) entries = entries.filter(e => kindOf(e.metadata?.tags)?.id === onlyKind);

    if (!entries.length) {
      // Stato vuoto in due livelli: cosa manca, e da dove arriverebbe. Con un
      // filtro attivo il messaggio è diverso, perché "nessuna voce" mentre si
      // guarda una settimana sola è un'informazione sul filtro, non sul diario.
      const filtered = days || onlyKind;
      list.innerHTML = `<div class="empty">
        <div class="jr-empty-glyph" aria-hidden="true">${icon('menu_book', { size: 28 })}</div>
        <div>${escHtml(t(filtered ? 'tab.journal.empty_filtered' : 'tab.journal.empty'))}</div>
        <div class="jr-empty-hint">${escHtml(t('tab.journal.empty_hint'))}</div>
      </div>`;
      return;
    }

    // Entries grouped by day: a mono day header, then one card of rows, each
    // with its kind's dot and badge.
    let html = '', lastDate = '', open = false;
    for (const e of entries) {
      const meta = e.metadata || {};
      const iso = meta.date || '';
      if (iso !== lastDate || !open) {
        if (open) html += '</div></section>';
        html += `<section class="jr-day-group"><h2 class="jr-day">${escHtml(dayLabel(iso))}</h2><div class="jr-card">`;
        lastDate = iso; open = true;
      }
      const kind = kindOf(meta.tags);
      const tagsHtml = (meta.tags || []).map(tagBadge).join('');
      // The [YYYY-MM-DD] prefix is the day header already.
      const text = (e.memory || '').replace(/^\[\d{4}-\d{2}-\d{2}\]\s*/, '');
      const kindId = kind ? kind.id : 'manual';
      html += `<article class="jr-row">
        <span class="tdot"${kind && kind.tone ? ` data-tone="${escHtml(kind.tone)}"` : ''} aria-hidden="true"></span>
        <div class="jr-row-main">
          <div class="jr-row-head"><span class="sbadge"${kind && kind.tone ? ` data-tone="${escHtml(kind.tone)}"` : ''}>${escHtml(t(`tab.journal.kind_badge.${kindId}`))}</span></div>
          <p class="jr-text">${escHtml(text)}</p>
          ${tagsHtml ? `<div class="jr-foot">${tagsHtml}</div>` : ''}
        </div>
        <button type="button" class="jr-del" data-action="del-journal" data-id="${escHtml(e.id)}"
          title="${escHtml(t('tab.journal.delete'))}" aria-label="${escHtml(t('tab.journal.delete'))}">${icon('delete', { size: 17 })}</button>
      </article>`;
    }
    if (open) html += '</div></section>';
    list.innerHTML = html;
  } catch (e) {
    list.innerHTML = empty(t('tab.journal.error', { message: e.message }));
  }
}

function handleClick(e) {
  const filter = e.target.closest('.jr-filter');
  if (filter) {
    // Ri-cliccare il filtro attivo lo spegne: è l'unico modo di tornare a "tutto"
    // senza un quinto pulsante che la specifica non prevede.
    if (filter.dataset.days) {
      const v = Number(filter.dataset.days);
      days = days === v ? null : v;
    } else {
      onlyKind = filter.dataset.kind || null;
    }
    load();
    return;
  }
  if (e.target.closest('#journal-filter')) {
    // Una data esplicita vince sul preset, altrimenti i due controlli si
    // contraddicono e non si sa quale dei due si sta guardando.
    days = null;
    load();
    return;
  }
  if (e.target.closest('#journal-add')) { openAddModal(); return; }
  const btn = e.target.closest('[data-action="del-journal"]');
  if (btn) { doDelete(btn.dataset.id); return; }
}

function openAddModal() {
  const today = new Date().toISOString().slice(0, 10);
  const bk = modal(`
    <h2 id="add-journal-title" class="jr-modal-title">${escHtml(t('tab.journal.new_title'))}</h2>
    <textarea id="j-text" rows="5" class="jr-modal-text"
              placeholder="${escHtml(t('tab.journal.text_placeholder'))}"
              aria-label="${escHtml(t('tab.journal.text_label'))}"></textarea>
    <div class="jr-modal-row">
      <input type="date" id="j-date" value="${escHtml(today)}"
             aria-label="${escHtml(t('tab.journal.date_label'))}">
      <input id="j-tags" placeholder="${escHtml(t('tab.journal.tags_placeholder'))}"
             aria-label="${escHtml(t('tab.journal.tags_label'))}">
    </div>
    <div class="jr-modal-actions">
      <button class="btn" data-action="j-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="j-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'add-journal-title');
  setTimeout(() => bk.querySelector('#j-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'j-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'j-save') {
      const text = bk.querySelector('#j-text').value.trim();
      if (!text) return;
      const date = bk.querySelector('#j-date').value || null;
      const tags = bk.querySelector('#j-tags').value.split(',').map(x => x.trim()).filter(Boolean);
      try {
        await api('/v1/journal/', {
          body: { text, date, tags, user_id: state.user, source_ui: 'dashboard' }
        });
        bk.remove();
        toast(t('tab.journal.saved'));
        await load();
      } catch (err) { toast(t('tab.journal.error', { message: err.message })); }
    }
  });
}

async function doDelete(id) {
  if (!confirm(t('tab.journal.delete_confirm'))) return;
  try {
    // Le voci di journal sono memorie con metadata.type='journal': non esiste
    // DELETE /v1/journal/{id}, si cancella dal layer sottostante.
    await api(`/v1/memories/${id}`, { method: 'DELETE', archive: state.user });
    toast(t('tab.journal.deleted'));
    await load();
  } catch (e) { toast(t('tab.journal.error', { message: e.message })); }
}
