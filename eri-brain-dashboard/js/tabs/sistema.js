// SPDX-License-Identifier: MPL-2.0
/**
 * Tab Sistema — the settings panel («Impostazioni»). Thin entry point.
 *
 * Rewritten on 2026-07-28: it used to be a single column of ten heterogeneous
 * blocks, without any CSS (the .settings-* classes existed in no stylesheet) and
 * with every write answering 403, because nginx injected the X-Admin-Token only
 * on /api/v1/mcp-tokens/. Everything the ingest does silently — which sources
 * run, what they indexed, for which user, what is left in the queue — is visible
 * in "Panoramica" and "Servizi", read from GET /v1/ingest/overview.
 *
 * Split by section: this file keeps the section list (SECTIONS), the entry points
 * (init / initManage / refresh), the section router and the click/input
 * delegation. Each section is drawn by js/settings/<section>.js; the state and
 * helpers they share live in js/settings/core.js.
 */
import { escHtml, spinner, toast } from '../ui.js';
import { t } from '../i18n.js';
import { renderCollegaApp } from './collega-app.js';
import { renderInterview } from './interview.js';
import { renderPaidModels } from './paid-models.js';
import { renderUsage } from '../settings/usage.js';
import { renderAggiornamenti } from './aggiornamenti.js';
import { renderFeatures } from './features.js';
import { mountSetupChat } from '../chat/setup-chat.js';
import { renderIstanza } from './istanza.js';
import { renderModuli } from '../settings/moduli.js';
import { renderSpazi } from './spazi.js';
import { renderProattivo } from './proattivo.js';
import { renderAppSettings } from './app-settings.js';
import { renderSafety } from './safety-settings.js';
import { renderTransformations } from './transformations.js';
import { renderApprovals } from './approvals-settings.js';
import { renderUnattendedStop } from './unattended-stop.js';
import { spacesEnabled } from '../space-state.js';
import { V2_KEY, v2Enabled } from './settings-pages-model.js';
import { renderImportAi } from './import-ai.js';
import { renderImportChats } from './import-chats.js';
import { S, copyable, fmtAgo, fmtDt, getCatalog, getMe } from '../settings/core.js';
import { renderPanoramica } from '../settings/panoramica.js';
import { renderServizi, saveSiyuanNotebookOwner } from '../settings/servizi.js';
import { adminRemoveMailbox, clearService, deleteInstance, saveInstance, saveService, testInstance, testService } from '../settings/connector-forms.js';
import { drawManage, enterAs, renderGestisci } from '../settings/gestisci.js';
import { renderModelli } from '../settings/modelli.js';
import { renderCollegamenti } from '../settings/collegamenti.js';
import { createRegistryUser, deactivateUser, openEditGroupsModal, openEditPersonaModal, reactivateUser, renderUtenti, toggleAdmin } from '../settings/utenti.js';
import { addGrant, renderVisibilita, revokeGrant } from '../settings/visibilita.js';
import { createMcpToken, renderAccessi, revokeToken } from '../settings/accessi.js';
import { renderAutomazioni } from '../settings/automazioni.js';
import { renderChatPrefs } from '../settings/chat-prefs.js';
import { markPressed, renderAspetto, setTheme } from '../settings/aspetto.js';

// Old links and stored choices: «Connettori» and «Sorgenti» are now «Servizi».
const SECTION_ALIASES = { connettori: 'servizi', sorgenti: 'servizi' };

const canon = id => (id && Object.hasOwn(SECTION_ALIASES, id) ? SECTION_ALIASES[id] : id);

let shell = null;        // settings-shell.js, loaded only with the new layout
let section = canon(localStorage.getItem('sb-set-section')) || 'panoramica';

// `admin: false` = visible to everyone. Whoever does not administer sees their
// own connections and their own appearance: that is the requested self-service,
// and the rest is not their concern.
//
// The `id` is an identifier, not text: it keys localStorage
// (`sb-set-section`) and the translation key `tab.sistema.section.<id>`.
// It stays in Italian on purpose — renaming it would break the stored state and
// every catalog at once (docs/i18n.md §3).
//
// ── Reconciled sub-nav (UI refactor plan §8.3, risk §7.4) ───────────
// The design proposes six entries and loses three on the way — `collegamenti`,
// `visibilita`, `accessi` — which are recent, deliberate features. Here the two
// lists are merged, not replaced: no existing section has gone away, two were
// born (`servizi`) and one is the new `aspetto`.
//
// `group` draws the separator. It splits the administration of the PLANT (what
// is inside, who may do what, what runs by itself) from the two PERSONAL
// sections, which administer nothing and are the only ones visible to a
// non-administrator. With this order `collegamenti` stays the first entry for
// non-administrators, as today and as §8.3 asks.
const SECTIONS = [
  { id: 'panoramica',   admin: true,  group: 'admin' },
  // The INSTALLATION's settings (assistant name, time zone, models,
  // voice, STT vocabulary): they used to live in the compose file or the source.
  // See js/tabs/istanza.js and packages/brain_core/instance.py.
  { id: 'istanza',      admin: true,  group: 'admin' },
  // Which optional modules the install shows (a saved toggle; env pins win). See js/settings/moduli.js.
  { id: 'moduli',       admin: true,  group: 'admin' },
  // SERVICES: the connector catalog, the add-on server tools, and the state of
  // the ingest. One section for the sources, the shared connectors
  // (Paperless, SiYuan, AFFiNE) and the server integrations.
  { id: 'servizi',      admin: true,  group: 'admin' },
  // The two connectors of category `ai` (generative model and embedding
  // model). They are connectors like the others for the registry, but not for the
  // reader: the others bring DATA into the brain, these decide how the brain
  // thinks. The design wants them apart and is right.
  { id: 'modelli',      admin: true,  group: 'admin' },
  { id: 'utenti',       admin: true,  group: 'admin' },
  // A section of its own, not a block inside "Utenti": there one decides *who
  // exists* and with which credentials, here *who sees whom*. They are two
  // different questions, and "Utenti" is already three long boxes — putting the
  // visibility matrix in it meant that to answer «does Bob see ERI too?» one had
  // to scroll past the registry, other people's connections and the shared
  // services. Here the answer is the first thing seen on opening the section.
  { id: 'visibilita',   admin: true,  group: 'admin' },
  { id: 'accessi',      admin: true,  group: 'admin' },
  { id: 'automazioni',  admin: true,  group: 'admin' },
  // Reusable named prompts the owner applies to a document (eri-brain-api /v1/transformations; js/tabs/transformations.js)
  { id: 'trasformazioni', admin: true, group: 'admin' },
  // Which server containers are behind (host snapshot, see
  // scripts/container_updates.py). Server internals: administrators only, and
  // eri-brain-api answers 403 to anyone else (GET /v1/system/updates).
  { id: 'aggiornamenti', admin: true, group: 'admin' },
  { id: 'collegamenti', admin: false, group: 'personale' },
  // SPEC §245: «From core to full»: what works now, what each feature lacks (js/tabs/features.js)
  { id: 'funzioni',     admin: false, group: 'personale' },
  // SPEC §838: the Settings chat: configure ERI by talking, nothing saved, keys only through a secure card
  { id: 'setup',        admin: false, group: 'personale' },
  // The person's chat preferences (SPEC §37.3), the same ones ERI Chat shows
  // in Impostazioni → Chat.
  { id: 'chat',         admin: false, group: 'personale' },
  // SPEC §164: what ERI does by itself (sources, budget, quiet hours, digest) and its log
  { id: 'proattivo',    admin: false, group: 'personale' },
  // SPEC §182: the apps' settings that are the person's choice (wake phrase,
  // earcons, calls, screen privacy), edited here first; the phones' own
  // switches listed read-only per device.
  { id: 'telefono',     admin: false, group: 'personale' },
  // SPEC §857: what Classic does without asking (ERI Chat, ERI Code, QuERI), per person; the protections no setting lowers, explained
  { id: 'sicurezza',    admin: false, group: 'personale' },
  // Former main-nav sections (DESIGN.md §4: «Utenti and Accessi become
  // sub-sections»): who may read whose memories (js/tabs/accessi.js) and an
  // administrator configuring another person's modules — for everyone else,
  // the log of who touched their own profile.
  { id: 'memaccess',    admin: false, group: 'personale' },
  { id: 'gestisci',     admin: false, group: 'personale' },
  // SPEC §220: fill an empty brain from another assistant's export (js/tabs/import-ai.js)
  { id: 'importai',     admin: false, group: 'personale' },
  // SPEC §233: the short interview (js/tabs/interview.js)
  { id: 'interview',    admin: false, group: 'personale' },
  // SPEC §234: the data export of ChatGPT, Claude or Google (js/tabs/import-chats.js)
  { id: 'importchats',  admin: false, group: 'personale' },
  // SPEC §73: cloud models with the person's OWN API key (and those of the
  // spaces she administers). It used to be a box at the bottom of the connections.
  { id: 'mymodels',     admin: false, group: 'personale' },
  // SPEC §1007: what the assistant used, per day, model and agent (js/settings/usage.js)
  { id: 'usage',        admin: false, group: 'personale' },
  // SPEC §56: one's own spaces (Personal and work), members, projects, space
  // tools, the work preferences and, for whoever administers, «administrators
  // read all spaces». Only with spaces switched on: with the flag off the card is
  // the one from before.
  { id: 'spazi',        admin: false, group: 'personale', spaces: true },
  // QR for the Android app: the user's own sbmcp_ token (js/tabs/collega-app.js).
  { id: 'app',          admin: false, group: 'personale' },
  { id: 'aspetto',      admin: false, group: 'personale' },
];

const sectionLabel = id => t(`tab.sistema.section.${id}`);

const v2On = () => v2Enabled(k => localStorage.getItem(k));

// ── Entry points ─────────────────────────────────────────────────────────────
export async function init(el) {
  S.root = el;
  // A link from another page (the welcome, the GitHub return) names the
  // section in localStorage; the module-level read happens only once.
  try { section = canon(localStorage.getItem('sb-set-section')) || section; } catch { /* private mode */ }
  el.innerHTML = spinner();
  // refresh() re-enters from init() on the *same* element: without removing it
  // first, the handler would pile up and every click would save twice.
  el.removeEventListener('click', handleClick);
  el.addEventListener('click', handleClick);
  // The density slider is the only control of the tab that is not driven by a
  // click: 'input' also fires when it is moved with the arrow keys, which is why
  // 'change' is not enough (it only arrives on release, and from the keyboard it
  // would arrive on every arrow anyway, but without a continuous preview).
  el.removeEventListener('input', handleInput);
  el.addEventListener('input', handleInput);

  // Identity and catalog come before any drawing: who you are decides which
  // sections exist, and the catalog decides every field shown.
  await getMe();
  try { await getCatalog(); } catch { S.catalog = {}; }

  if (v2On()) {
    shell = await import('./settings-shell.js');
    await shell.mountShell(el, { me: S.me, spacesOn: spacesEnabled(), renderLegacyInto, focusService, reload: () => init(el) });
    return;
  }
  const visible = SECTIONS.filter(x => (!x.admin || S.me?.is_admin) && (!x.spaces || spacesEnabled()));
  if (!visible.some(x => x.id === section)) section = visible[0]?.id || 'collegamenti';

  el.innerHTML = `
    <section class="set-page" aria-label="${escHtml(t('tab.sistema.title'))}">
      <nav class="set-nav" id="set-nav" aria-label="${escHtml(t('tab.sistema.aria.sections'))}">
        ${navChips(visible)}
        <button type="button" class="set-try" data-action="set-v2">${escHtml(t('settings2.try_new'))}</button>
      </nav>
      <div id="set-body" class="set-body">${spinner()}</div>
    </section>`;
  await renderSection();
  try {
    const focus = sessionStorage.getItem('sb-set-focus');
    if (focus) {
      sessionStorage.removeItem('sb-set-focus');
      focusService(focus);
    }
  } catch { /* private mode */ }
}

// The sub-navigation column (DESIGN.md §4: «a sub-nav column replaces the
// long scrolling page»): a mono label opens each group that has items — for
// someone who does not administer, only «Personale».
function navChips(visible) {
  let prevGroup = null;
  return visible.map(x => {
    const head = x.group !== prevGroup;
    prevGroup = x.group;
    return `${head ? `<span class="set-nav-group">${escHtml(t(`tab.sistema.group.${x.group}`))}</span>` : ''}<button type="button" data-action="set-section" data-section="${escHtml(x.id)}"
        class="${x.id === section ? 'active' : ''}"
        aria-current="${x.id === section}">${escHtml(sectionLabel(x.id))}</button>`;
  }).join('');
}

export async function refresh() {
  S.overview = null; S.catalog = null; S.me = null;
  await init(S.root);
}

// ── Section router ───────────────────────────────────────────────────────────
// One legacy section drawn into any element: the old layout draws it into #set-body, the new one (settings-shell.js)
// into the expanded body of a card. Nothing here knows which.
async function renderLegacyInto(id, body) {
    if (id === 'collegamenti') await renderCollegamenti(body);
    else if (id === 'funzioni')   await renderFeatures(body, { copyable });
    else if (id === 'setup')      mountSetupChat(body, { t });
    else if (id === 'chat')       await renderChatPrefs(body);
    else if (id === 'proattivo')  await renderProattivo(body);
    else if (id === 'telefono')   await renderAppSettings(body);
    else if (id === 'sicurezza')  {
      // two independent panels: each re-draws only its own element
      body.innerHTML = '<div data-set-unattended></div><div data-set-safety></div><div data-set-approvals></div>';
      await Promise.all([renderUnattendedStop(body.querySelector('[data-set-unattended]')), renderSafety(body.querySelector('[data-set-safety]')),
        renderApprovals(body.querySelector('[data-set-approvals]'))]);
    }
    else if (id === 'panoramica')  await renderPanoramica(body);
    else if (id === 'servizi')     await renderServizi(body);
    else if (id === 'modelli')     await renderModelli(body);
    else if (id === 'mymodels')    await renderPaidModels(body);
    else if (id === 'usage')       await renderUsage(body);
    else if (id === 'utenti')      await renderUtenti(body);
    else if (id === 'visibilita')  await renderVisibilita(body);
    else if (id === 'accessi')     await renderAccessi(body);
    else if (id === 'automazioni') renderAutomazioni(body);
    else if (id === 'trasformazioni') await renderTransformations(body);
    else if (id === 'aggiornamenti') await renderAggiornamenti(body, { fmtDt, fmtAgo, copyable });
    else if (id === 'istanza')     await renderIstanza(body);
    else if (id === 'moduli')      await renderModuli(body);
    else if (id === 'aspetto')     renderAspetto(body);
    else if (id === 'app')         await renderCollegaApp(body, await getMe());
    else if (id === 'spazi')       await renderSpazi(body, await getMe());
    else if (id === 'gestisci')    await renderGestisci(body);
    else if (id === 'importai')    await renderImportAi(body);
    else if (id === 'interview')   await renderInterview(body);
    else if (id === 'importchats') await renderImportChats(body);
    else if (id === 'memaccess') {
      // accessi.js listens on the element it is given: a fresh child, so its
      // listener dies with the sub-section instead of piling up on #set-body.
      body.innerHTML = '<div></div><div data-retention-card></div><div data-mydata-card></div>';
      await (await import('./accessi.js')).init(body.firstElementChild);
      // SPEC §822: how long the raw words are kept (the summaries and facts stay)
      await (await import('../settings/retention.js')).renderRetention(body.querySelector('[data-retention-card]'));
      // GDPR access / portability: the ZIP of the person's own data
      (await import('../settings/export-data.js')).mountExportData(body.querySelector('[data-mydata-card]'));
    }
}

async function renderSection() {
  if (v2On()) return shell?.rerenderOpen();   // new layout: draw the open cards again
  const body = S.root?.querySelector('#set-body');
  if (!body) return;
  body.innerHTML = spinner();
  S.root.querySelectorAll('#set-nav button').forEach(b => {
    const on = b.dataset.section === section;
    b.classList.toggle('active', on);
    b.setAttribute('aria-current', String(on));
  });
  try {
    await renderLegacyInto(section, body);
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">
      ${escHtml(t('tab.sistema.load_error', { message: e.message }))}</div>`;
  }
}

S.renderSection = renderSection;

// Entry point of the «Gestisci utente» tab: the same module (connector forms,
// click handling), drawn as one page without the settings sub-navigation.
export async function initManage(el) {
  S.root = el;
  el.innerHTML = spinner();
  el.removeEventListener('click', handleClick);
  el.addEventListener('click', handleClick);
  S.me = null; S.catalog = null;
  await getMe();
  try { await getCatalog(); } catch { S.catalog = {}; }
  el.innerHTML = '<section><div id="mg-body"></div></section>';
  await renderGestisci(el.querySelector('#mg-body'));
}

// Brings a connector's box into view after a section jump. The box may not be
// there (the catalog also lists the per-user connectors, which in the target
// section show up only after the fetch of the services): in that case nothing
// happens, which is the right behaviour — the section is the requested one anyway.
function focusService(key) {
  if (!key) return;
  const el = S.root?.querySelector(`.svc[data-svc="${CSS.escape(key)}"], [data-int="${CSS.escape(key)}"]`);
  // `block: 'center'` and not 'start': at the top of the column the box would end
  // up under the topbar, which is overlaid and does not scroll.
  if (el) {
    el.scrollIntoView({ block: 'center' });
    // a connection card keeps its form in a dialog: a jump from the catalog opens it
    const dlg = el.matches('.conn-card') ? el.querySelector('dialog.conn-dialog') : null;
    if (dlg && !dlg.open && typeof dlg.showModal === 'function') dlg.showModal();
  }
}

// ── Event delegation ─────────────────────────────────────────────────────────
// The density slider. It applies on every movement — the preview IS the page —
// and rewrites only the number and the metrics line: redrawing the section at
// every step would take the focus away from the slider, and from the keyboard
// it would become impossible to reach 10 (one arrow, focus lost, start over).
function handleInput(e) {
  const el = e.target;
  if (el?.id !== 'asp-density') return;
  const app = window.sbAppearance;
  if (!app) return;
  const pref = app.set({ density: el.value });
  const out = S.root?.querySelector('#asp-density-out');
  if (out) out.textContent = String(pref.density);
  const met = S.root?.querySelector('#asp-metrics');
  const m = app.metrics(pref.density);
  if (met) met.textContent = t('tab.sistema.asp.metrics', { fs: m.fs, pad: m.pad, gap: m.gap });
}

function handleClick(e) {
  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  switch (btn.dataset.action) {
    case 'set-v2': try { localStorage.setItem(V2_KEY, '1'); } catch { /* private window */ } init(S.root); break;
    case 'set-section':
      if (v2On()) { shell?.openLegacy(canon(btn.dataset.section), btn.dataset.focus); break; }
      section = canon(btn.dataset.section);
      localStorage.setItem('sb-set-section', section);
      // `data-focus` comes from the catalog cards: it leads to the right section
      // *and* to the connector's box, which at the bottom of a page of fourteen forms
      // would not be found. Without the focus the jump would leave the user at the top
      // of a different section, wondering what changed.
      renderSection().then(() => focusService(btn.dataset.focus));
      break;
    case 'mg-shared': { const b = S.root?.querySelector('#mg-body'); if (b) drawManage(b, btn.dataset.user); break; }
    case 'mg-enter': enterAs(btn.dataset.user, btn.dataset.admin === '1'); break;
    case 'asp-theme':  setTheme(btn.dataset.value); markPressed('asp-theme', btn.dataset.value); break;
    case 'asp-accent':
      window.sbAppearance?.set({ accent: btn.dataset.value });
      markPressed('asp-accent', btn.dataset.value);
      break;
    case 'asp-font':
      window.sbAppearance?.set({ font: btn.dataset.value });
      markPressed('asp-font', btn.dataset.value);
      break;
    case 'asp-reset':
      window.sbAppearance?.reset();
      // Here we do redraw: three controls change at once and the pressed button is
      // none of them, so there is no focus to preserve.
      renderSection();
      break;
    case 'copy': {
      const txt = btn.dataset.text;
      if (txt) navigator.clipboard?.writeText(txt).then(() => toast(t('common.copied'))).catch(() => {});
      break;
    }
    case 'dismiss-new-token': {
      const newEl = S.root?.querySelector('#mcp-token-new');
      if (newEl) newEl.innerHTML = '';
      break;
    }
    case 'create-user':        createRegistryUser(); break;
    case 'save-siyuan-owner':  saveSiyuanNotebookOwner(btn.dataset.notebookId); break;
    case 'save-service':       saveService(btn.dataset.svc); break;
    case 'clear-service':      clearService(btn.dataset.svc, btn.dataset.label); break;
    case 'test-service':       testService(btn.dataset.svc); break;
    case 'save-instance':      saveInstance(btn.dataset.svc, btn.dataset.inst); break;
    case 'test-instance':      testInstance(btn.dataset.svc, btn.dataset.inst); break;
    case 'delete-instance':    deleteInstance(btn.dataset.svc, btn.dataset.inst); break;
    case 'admin-remove-mailbox': adminRemoveMailbox(btn.dataset.svc, btn.dataset.inst, btn.dataset.name); break;
    case 'create-token':       createMcpToken(); break;
    case 'revoke-token':       revokeToken(btn.dataset.id, btn.dataset.name); break;
    case 'edit-groups':        openEditGroupsModal(btn.dataset.uid, btn.dataset.current, btn.dataset.shared); break;
    case 'edit-persona':       openEditPersonaModal(btn.dataset.uid); break;
    case 'toggle-admin':      toggleAdmin(btn.dataset.uid, btn.dataset.to === '1'); break;
    case 'grant-add':          addGrant(btn.dataset.uid, btn.dataset.mode); break;
    case 'grant-revoke':       revokeGrant(btn.dataset.subject, btn.dataset.object,
                                           btn.dataset.mode, btn.dataset.what); break;
    case 'deactivate-user':    deactivateUser(btn.dataset.uid); break;
    case 'reactivate-user':    reactivateUser(btn.dataset.uid); break;
  }
}
