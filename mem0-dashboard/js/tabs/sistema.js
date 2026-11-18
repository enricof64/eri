/**
 * Tab Sistema — pannello impostazioni.
 *
 * Riscritto il 2026-07-28. Prima era una singola colonna di dieci blocchi
 * eterogenei, per giunta senza CSS (le classi .settings-* non esistevano in
 * nessun foglio) e con ogni scrittura che rispondeva 403, perché nginx
 * iniettava l'X-Admin-Token solo su /api/v1/mcp-tokens/.
 *
 * Ora: cinque sotto-sezioni, e tutto ciò che l'ingest fa in silenzio —
 * quali sorgenti girano, cosa hanno indicizzato, per quale utente, cosa è
 * rimasto in coda — è visibile in "Panoramica" e "Sorgenti", letto da
 * GET /v1/ingest/overview.
 */
import { assist } from '../chat/client.js';
import { api, RAG, errMessage } from '../api.js';
import { escHtml, toast, modal, spinner, icon } from '../ui.js';
import { menuHtml } from '../chat/model-menu.js';
import { state, loadUsers } from '../app.js';
import { t, lang, n, d, mountLanguagePicker } from '../i18n.js';
import { renderCollegaApp } from './collega-app.js';
import { renderCodeForges } from './code-forges.js';
import { renderGithubApp } from './github-app.js';
import { renderGithubConnect } from './github-connect.js';
import { renderGoogleConnect } from './google-connect.js';
import { renderMailConnect } from './mail-connect.js';
import { renderInterview } from './interview.js';
import { adminMailboxRows } from './mail-connect-model.js';
import { startSession, sessionStatus } from '../impersonation.js';
import { HARD_LIMIT_KEYS } from '../impersonation-model.js';
import { defaultTarget, enterableUsers, needsConfirm, sharedSpaces } from './gestisci-model.js';
import { renderPaidModels } from './paid-models.js';
import { renderAggiornamenti } from './aggiornamenti.js';
import { renderFeatures } from './features.js';
import { renderIstanza } from './istanza.js';
import { renderSpazi } from './spazi.js';
import { renderProattivo } from './proattivo.js';
import { renderAppSettings } from './app-settings.js';
import { sharedConfigured, integrationsById, integrationChipClass, integrationStateKey, integrationReason } from './connectors-model.js';
import { spacesEnabled, hasWorkSpaces } from '../space-state.js';
import { v2Enabled, V2_KEY } from './settings-pages-model.js';
import { normalizePrefs, modelChoices, levelChoices, prefsPatch, projectsSpaceChoices, samplingChoices } from './chat-prefs-model.js';
import { feedbackProjectChoices } from '../chat/feedback.js';
import { renderSelfReview } from './self-review.js';
import { renderImportAi } from './import-ai.js';
import { renderImportChats } from './import-chats.js';
import { projects as workProjects } from '../work/api.js';

// ── Catalogo connettori: testo che nasce in Python e si vede qui ─────────────
// L'API serve `label`/`summary`/`fields[].label`/`fields[].help` in inglese
// (packages/brain_core/connectors/). Non li traduciamo lato server: qui
// deriviamo una chiave dalla chiave stabile del connettore e chiediamo a t()
// la traduzione, passando la stringa dell'API come ripiego. Effetto: una lingua
// senza `connector.*` mostra l'inglese, e un connettore di terze parti — che nel
// nostro catalogo di traduzioni non c'è e non può esserci — funziona comunque.
//
// Ripiego '' e non undefined: un campo vuoto nel catalogo deve restare vuoto,
// non diventare la chiave grezza a schermo.
//
// Dal 2026-07-29 tutta la scheda passa da t(): era la tab più grande rimasta in
// italiano cablato (~80 stringhe su 1.300 righe).
const cText = (key, kind, fallback) => t(`connector.${key}.${kind}`, null, fallback ?? '');
const cField = (key, f, attr) =>
  t(`connector.${key}.field.${f.key}.${attr}`, null, f[attr] ?? '');

let root;
let overview = null;          // cache di /v1/ingest/overview per la sessione di tab
// Old links and stored choices: «Connettori» and «Sorgenti» are now «Servizi».
const SECTION_ALIASES = { connettori: 'servizi', sorgenti: 'servizi' };
const canon = id => (id && Object.hasOwn(SECTION_ALIASES, id) ? SECTION_ALIASES[id] : id);
let section = canon(localStorage.getItem('sb-set-section')) || 'panoramica';

// `admin: false` = visibile a chiunque. Chi non amministra vede i propri
// collegamenti e il proprio aspetto: è il self-service richiesto, e il resto non
// gli riguarda.
//
// L'`id` è un identificatore, non testo: indicizza localStorage
// (`sb-set-section`) e la chiave di traduzione `tab.sistema.section.<id>`.
// Resta in italiano di proposito — rinominarlo romperebbe lo stato salvato e
// ogni catalogo in un colpo solo (docs/i18n.md §3).
//
// ── Sub-nav riconciliata (UI refactor plan §8.3, rischio §7.4) ───────
// Il design propone sei voci e ne perde tre per strada — `collegamenti`,
// `visibilita`, `accessi` — che sono funzionalità recenti e deliberate. Qui le
// due liste sono unite, non sostituite: nessuna sezione esistente è sparita,
// due sono nate (`servizi`) e una è la nuova `aspetto`.
//
// `group` disegna il separatore. Divide l'amministrazione dell'IMPIANTO (cosa
// c'è dentro, chi può cosa, cosa gira da solo) dalle due sezioni PERSONALI, che
// non amministrano niente e sono le uniche visibili a chi non è amministratore.
// Con questo ordine `collegamenti` resta la prima voce per i non-amministratori,
// come oggi e come chiede §8.3.
const SECTIONS = [
  { id: 'panoramica',   admin: true,  group: 'admin' },
  // Le impostazioni dell'INSTALLAZIONE (nome dell'assistente, fuso, modelli,
  // voce, vocabolario STT): prima stavano nel compose o nel sorgente. Vedi
  // js/tabs/istanza.js e packages/brain_core/instance.py.
  { id: 'istanza',      admin: true,  group: 'admin' },
  // SERVIZI: il catalogo dei connettori, gli strumenti server add-on, e lo stato
  // dell'ingest. Una sola sezione per le sorgenti, i connettori condivisi
  // (Paperless, SiYuan, AFFiNE) e le integrazioni server.
  { id: 'servizi',      admin: true,  group: 'admin' },
  // I due connettori di categoria `ai` (modello generativo e modello di
  // embedding). Sono connettori come gli altri per il registro, ma non per chi
  // legge: gli altri portano DATI dentro il brain, questi decidono come il brain
  // pensa. Il design li vuole separati e ha ragione.
  { id: 'modelli',      admin: true,  group: 'admin' },
  { id: 'utenti',       admin: true,  group: 'admin' },
  // Sezione a sé, non un blocco dentro "Utenti": lì si decide *chi esiste* e con
  // quali credenziali, qui *chi vede chi*. Sono due domande diverse, e "Utenti"
  // è già tre riquadri lunghi — infilarci la matrice di visibilità significava
  // che per rispondere a «ERI lo vede anche Bob?» bisognava scorrere oltre
  // il registro, i collegamenti altrui e i servizi condivisi. Qui la risposta è
  // la prima cosa che si vede aprendo la sezione.
  { id: 'visibilita',   admin: true,  group: 'admin' },
  { id: 'accessi',      admin: true,  group: 'admin' },
  { id: 'automazioni',  admin: true,  group: 'admin' },
  // Quali container del server sono indietro (snapshot dell'host, vedi
  // scripts/container_updates.py). Interni del server: solo amministratori, e
  // mem0-api risponde 403 a chiunque altro (GET /v1/system/updates).
  { id: 'aggiornamenti', admin: true, group: 'admin' },
  { id: 'collegamenti', admin: false, group: 'personale' },
  // SPEC §245: «From core to full»: what works now, what each feature lacks (js/tabs/features.js)
  { id: 'funzioni',     admin: false, group: 'personale' },
  // The person's chat preferences (SPEC §37.3), the same ones ERI Chat shows
  // in Impostazioni → Chat.
  { id: 'chat',         admin: false, group: 'personale' },
  // SPEC §164: what ERI does by itself (sources, budget, quiet hours, digest) and its log
  { id: 'proattivo',    admin: false, group: 'personale' },
  // SPEC §182: the apps' settings that are the person's choice (wake phrase,
  // earcons, calls, screen privacy), edited here first; the phones' own
  // switches listed read-only per device.
  { id: 'telefono',     admin: false, group: 'personale' },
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
  // SPEC §73: i modelli cloud con la PROPRIA chiave API (e quelle degli spazi
  // che la persona amministra). Prima era un riquadro in fondo ai collegamenti.
  { id: 'mymodels',     admin: false, group: 'personale' },
  // SPEC §56: i propri spazi (Personale e lavoro), membri, progetti, strumenti
  // dello spazio, le preferenze sul lavoro e, per chi amministra, «gli
  // amministratori leggono tutti gli spazi». Solo con gli spazi accesi: con il
  // flag spento la scheda è quella di prima.
  { id: 'spazi',        admin: false, group: 'personale', spaces: true },
  // QR per l'app Android: token sbmcp_ dell'utente stesso (js/tabs/collega-app.js).
  { id: 'app',          admin: false, group: 'personale' },
  { id: 'aspetto',      admin: false, group: 'personale' },
];
const sectionLabel = id => t(`tab.sistema.section.${id}`);

let catalog = null;      // GET /v1/connectors — la UI si disegna da qui
let me = null;           // GET /v1/me — identità e privilegi dell'utente corrente
let shell = null;        // settings-shell.js, caricato solo con il nuovo layout
const v2On = () => v2Enabled(k => localStorage.getItem(k));

async function getCatalog() {
  if (!catalog) {
    const d = await api('/v1/connectors');
    catalog = d.connectors || {};
    me = d.actor || me;
  }
  return catalog;
}

async function getMe() {
  if (!me) { try { me = await api('/v1/me'); } catch { me = { user_id: '', is_admin: false }; } }
  return me;
}

function connectorsByScope(scope) {
  return Object.entries(catalog || {})
    .filter(([, c]) => c.scope === scope)
    // Ordinato sul testo *tradotto* e con il collatore della lingua attiva:
    // ordinare sull'inglese darebbe un elenco che in italiano sembra casuale.
    .sort((a, b) => cText(a[0], 'label', a[1].label)
      .localeCompare(cText(b[0], 'label', b[1].label), lang));
}

// ── Entry points ─────────────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  // A link from another page (the welcome, the GitHub return) names the
  // section in localStorage; the module-level read happens only once.
  try { section = canon(localStorage.getItem('sb-set-section')) || section; } catch { /* private mode */ }
  el.innerHTML = spinner();
  // refresh() rientra da init() sullo *stesso* elemento: senza rimuoverlo prima,
  // il gestore si accumulerebbe e ogni clic salverebbe due volte.
  el.removeEventListener('click', handleClick);
  el.addEventListener('click', handleClick);
  // Lo slider di densità è l'unico controllo della scheda che non si comanda
  // con un clic: 'input' scatta anche quando lo si muove con le frecce, ed è la
  // ragione per cui non basta 'change' (che arriva solo al rilascio, e da
  // tastiera arriverebbe a ogni freccia comunque, ma senza anteprima continua).
  el.removeEventListener('input', handleInput);
  el.addEventListener('input', handleInput);

  // Identità e catalogo vengono prima di qualunque disegno: da chi sei dipende
  // quali sezioni esistono, e dal catalogo dipende ogni campo mostrato.
  await getMe();
  try { await getCatalog(); } catch { catalog = {}; }

  if (v2On()) {
    shell = await import('./settings-shell.js');
    await shell.mountShell(el, { me, spacesOn: spacesEnabled(), renderLegacyInto, focusService, reload: () => init(el) });
    return;
  }
  const visible = SECTIONS.filter(x => (!x.admin || me?.is_admin) && (!x.spaces || spacesEnabled()));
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
  overview = null; catalog = null; me = null;
  await init(root);
}

// ── Helpers ──────────────────────────────────────────────────────────────────
const row = (k, v) =>
  `<div class="settings-row"><span class="settings-key">${k}</span><span class="settings-val">${v}</span></div>`;

const sect = (title, body) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>${body}</div>`;

// Gli URL dei server MCP erano cablati sull'installazione dell'autore. Ora si
// derivano dalla pagina: l'host da cui stai leggendo la dashboard è per
// definizione l'host su cui gira il progetto. Sono valori da copiare e
// incollare, quindi un'ipotesi ragionevole è più utile di un segnaposto vuoto.
function mcpPublicUrl(kind) {
  const parts = location.hostname.split('.');
  const base = parts.length > 2 ? parts.slice(1).join('.') : null;
  return (location.protocol === 'https:' && base)
    ? `https://${kind}-mcp.${base}/mcp`
    : `https://${kind}-mcp.<tuo-dominio>/mcp`;
}
function mcpLanUrl(port) { return `http://${location.hostname}:${port}/mcp`; }

function copyable(txt) {
  return `<code class="copyable" data-action="copy" data-text="${escHtml(txt)}"
              title="${escHtml(t('tab.sistema.copy_hint'))}" style="cursor:pointer">${escHtml(txt)}</code>`;
}

// Live liveness probe: mai fidarsi della cache, mollare dopo 4s.
async function probe(url, opts = {}) {
  try {
    const ctl = new AbortController();
    // `timer`, non `t`: `t` è la funzione di traduzione importata in cima, e una
    // shadow locale è esattamente la collisione che app.js documenta di aver già
    // pagato una volta.
    const timer = setTimeout(() => ctl.abort(), 4000);
    const r = await fetch(url, { cache: 'no-store', signal: ctl.signal, ...opts });
    clearTimeout(timer);
    return r.ok;
  } catch { return false; }
}

// Prima queste tre cablavano 'it-IT': è il genere di cosa che sopravvive a una
// traduzione e la fa sembrare fatta a metà. Ora delegano a d() e n() di i18n.js,
// che usano Intl con la lingua attiva.
function fmtDt(value) {
  return value ? d(value, { dateStyle: 'short', timeStyle: 'short' }) : t('tab.sistema.never');
}

function fmtAgo(value) {
  if (!value) return t('tab.sistema.never');
  const s = (Date.now() - new Date(value).getTime()) / 1000;
  if (s < 0) return fmtDt(value);
  if (s < 90) return t('tab.sistema.ago.now');
  if (s < 5400) return t('tab.sistema.ago.minutes', { count: Math.round(s / 60) });
  if (s < 172800) return t('tab.sistema.ago.hours', { count: Math.round(s / 3600) });
  return t('tab.sistema.ago.days', { count: Math.round(s / 86400) });
}

// Colore stabile per utente: stesso utente = stesso colore in tutte le barre.
//
// Erano sei esadecimali della palette Dracula, cablati: gli ultimi colori
// cablati rimasti in questo file, e i più insidiosi, perché nascono pensati per
// un fondo scuro e sulle barre del tema chiaro diventavano pastelli illeggibili.
// Ora sono riferimenti a token, che il tema chiaro ridefinisce già scuri e
// saturi (css/tokens.css). Restano stringhe CSS e non classi perché l'indice
// dipende da un hash del nome utente: servirebbero sei classi che dicono la
// stessa cosa di questo array.
//
// `--red` è ultimo di proposito: con quattro utenti nel registro non viene mai
// pescato, e un utente colorato di rosso in una barra di ripartizione si legge
// come un allarme.
const USER_COLORS = ['var(--cyan)', 'var(--violet)', 'var(--amber)',
                     'var(--green)', 'var(--accent-2)', 'var(--red)'];
function userColor(uid) {
  let h = 0;
  for (const c of String(uid)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return USER_COLORS[h % USER_COLORS.length];
}

// L'endpoint fa un GROUP BY su ~200k chunk e costa ~2,5s: si tiene in cache per
// 60s, così passare da una sezione all'altra è immediato senza mostrare numeri
// vecchi di mezz'ora quando si torna sulla scheda più tardi.
let overviewAt = 0;
async function getOverview() {
  if (!overview || Date.now() - overviewAt > 60000) {
    overview = await api('/v1/ingest/overview');
    overviewAt = Date.now();
  }
  return overview;
}

// 30 s cache per user; any error → null (callers fall back to old behaviour)
let integrations = null, integrationsFor = '', integrationsAt = 0;
async function getIntegrations(uid) {
  if (integrations && integrationsFor === uid && Date.now() - integrationsAt < 30000) return integrations;
  try {
    integrations = await assist(`/v1/integrations?user_id=${encodeURIComponent(uid)}`, { space: false });
  } catch {
    integrations = null;
  }
  integrationsFor = uid;
  integrationsAt = Date.now();
  return integrations;
}

// ── Router di sezione ────────────────────────────────────────────────────────
// One legacy section drawn into any element: the old layout draws it into #set-body, the new one (settings-shell.js)
// into the expanded body of a card. Nothing here knows which.
async function renderLegacyInto(id, body) {
    if (id === 'collegamenti') await renderCollegamenti(body);
    else if (id === 'funzioni')   await renderFeatures(body, { copyable });
    else if (id === 'chat')       await renderChatPrefs(body);
    else if (id === 'proattivo')  await renderProattivo(body);
    else if (id === 'telefono')   await renderAppSettings(body);
    else if (id === 'panoramica')  await renderPanoramica(body);
    else if (id === 'servizi')     await renderServizi(body);
    else if (id === 'modelli')     await renderModelli(body);
    else if (id === 'mymodels')    await renderPaidModels(body);
    else if (id === 'utenti')      await renderUtenti(body);
    else if (id === 'visibilita')  await renderVisibilita(body);
    else if (id === 'accessi')     await renderAccessi(body);
    else if (id === 'automazioni') renderAutomazioni(body);
    else if (id === 'aggiornamenti') await renderAggiornamenti(body, { fmtDt, fmtAgo, copyable });
    else if (id === 'istanza')     await renderIstanza(body);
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
      body.innerHTML = '<div></div>';
      await (await import('./accessi.js')).init(body.firstElementChild);
    }
}

async function renderSection() {
  if (v2On()) return shell?.rerenderOpen();   // new layout: draw the open cards again
  const body = root?.querySelector('#set-body');
  if (!body) return;
  body.innerHTML = spinner();
  root.querySelectorAll('#set-nav button').forEach(b => {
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

// ── 1. Panoramica ────────────────────────────────────────────────────────────
// Lo stato dei servizi arriva da GET /v1/health/services (endpoint del 30/07),
// che ne interroga otto — compresi Postgres, SiYuan, brain-assist, Monica e il
// reranker, che dal browser non sono nemmeno raggiungibili — e restituisce la
// latenza in ms. Prima la scheda faceva tre fetch dal browser e ne copriva tre
// su otto: un backend con Postgres irraggiungibile risultava "tutto verde",
// perché nessuno chiedeva a Postgres.
//
// Il ripiego sulle tre probe locali resta, e non per prudenza generica: le
// immagini si aggiornano una alla volta, e una dashboard nuova contro un mem0-api
// vecchio riceve 404 su quell'endpoint. Senza ripiego la card più importante
// della sezione resterebbe vuota proprio durante un aggiornamento.
async function serviceStatus() {
  try {
    const d = await api('/v1/health/services');
    if (Array.isArray(d?.services) && d.services.length) return d.services;
  } catch { /* backend precedente: si ripiega sotto */ }
  const [memOk, ragOk, amOk] = await Promise.all([
    probe('/api/health'),
    probe(`${RAG}/sources?user_id=${encodeURIComponent(state.user || state.primary || 'owner')}`),
    probe('/api/agentmemory/agentmemory/health'),
  ]);
  return [
    { name: 'mem0-api', ok: memOk },
    { name: 'eri-rag-api', ok: ragOk },
    { name: 'agentmemory', ok: amOk },
  ];
}

async function renderPanoramica(body) {
  const [ov, services] = await Promise.all([getOverview(), serviceStatus()]);

  const d = ov.distill_totals || {};
  const failed = d.failed || 0;
  const queued = d.queued || 0;
  const mute = ov.sources.filter(s => s.configured && s.docs === 0 && s.kind !== 'derivato');
  const never = ov.sources.filter(s => !s.configured);
  const down = services.filter(s => !s.ok).map(s => s.name);

  const kpi = (num, lbl, cls = '') =>
    `<div class="kpi ${escHtml(cls)}"><div class="kpi-num">${escHtml(num)}</div><div class="kpi-lbl">${escHtml(lbl)}</div></div>`;

  const alerts = [];
  for (const name of down)
    alerts.push(['bad', t('tab.sistema.alert.service_down', { service: name })]);
  if (failed)  alerts.push(['warn', t('tab.sistema.alert.distill_failed', { count: failed })]);
  // `count` per il plurale e `total` già formattato per la cifra: interpolare il
  // numero grezzo eviterebbe i separatori delle migliaia (docs/i18n.md §3).
  if (queued)  alerts.push(['warn', t('tab.sistema.alert.distill_queued', { count: queued, total: n(queued) })]);
  for (const src of mute)
    alerts.push(['warn', t('tab.sistema.alert.source_mute', { source: src.label })]);
  for (const src of never)
    alerts.push(['off', t('tab.sistema.alert.source_never', { source: src.label })]);

  body.innerHTML = `
    <div class="kpi-strip">
      ${kpi(n(ov.totals.docs), t('tab.sistema.kpi.docs'))}
      ${kpi(n(ov.totals.chunks), t('tab.sistema.kpi.chunks'))}
      ${kpi(n(ov.totals.memories), t('tab.sistema.kpi.memories'))}
      ${kpi(n(queued), t('tab.sistema.kpi.queued'), queued ? 'kpi--warn' : '')}
      ${kpi(n(failed), t('tab.sistema.kpi.failed'), failed ? 'kpi--bad' : '')}
    </div>

    ${sect(t('tab.sistema.todo'), `<ul class="set-todo">${alerts.length ? alerts.map(([lvl, msg]) =>
      `<li class="set-todo-row"><span class="tdot" data-tone="${lvl === 'bad' ? 'rose' : lvl === 'warn' ? 'amber' : ''}" aria-hidden="true"></span>${escHtml(msg)}</li>`).join('')
      : `<li class="set-todo-row set-todo-row--ok"><span class="tdot" data-tone="aqua" aria-hidden="true"></span>${escHtml(t('tab.sistema.no_issues'))}</li>`}</ul>`)}

    ${sect(t('tab.sistema.services'), services.map(serviceRow).join('') + `
      <div class="svc-row">
        <span class="svc-row-name">${escHtml(t('tab.sistema.last_ingest'))}</span>
        <span class="svc-row-val">${escHtml(fmtAgo(lastRun(ov)))}</span>
        <span class="set-chip">${escHtml(fmtDt(lastRun(ov)))}</span>
      </div>`)}

    ${recentFailures(ov)}

    ${sect(t('tab.sistema.memories_by_user'), memoriesTable(ov))}

    <div class="settings-note">${escHtml(t('tab.sistema.numbers_note'))}</div>`;
}

// Pallino, nome mono, valore mono, chip di stato bordata del colore: è la riga
// SERVIZI della specifica. `ms` manca sul ripiego, e allora la colonna sparisce
// invece di mostrare uno zero che sembrerebbe una latenza misurata.
function serviceRow(s) {
  const ok = !!s.ok;
  return `<div class="svc-row">
    <span class="svc-row-name"><span class="status-dot status-${ok ? 'ok' : 'bad'}"></span>${escHtml(s.name)}</span>
    <span class="svc-row-val">${escHtml(typeof s.ms === 'number' ? t('tab.sistema.latency_ms', { ms: n(s.ms) }) : '')}</span>
    <span class="sbadge" data-tone="${ok ? 'aqua' : 'rose'}">${escHtml(t(ok ? 'tab.sistema.online' : 'tab.sistema.offline').toUpperCase())}</span>
  </div>`;
}

// `recent_failures` era nel payload di /v1/ingest/overview da sempre e nessuna
// schermata lo mostrava: si vedeva «24 distillazioni fallite» senza mai poter
// sapere PERCHÉ. Il messaggio d'errore è la sola cosa che rende quel numero
// azionabile, ed è il caso in cui vale la pena di aggiungere un riquadro.
function recentFailures(ov) {
  const fails = Array.isArray(ov.recent_failures) ? ov.recent_failures.slice(0, 8) : [];
  if (!fails.length) return '';
  return sect(t('tab.sistema.recent_failures'), fails.map(f => `
    <div class="settings-row">
      <span class="settings-key settings-mono">${escHtml(f.source || '—')}</span>
      <span class="settings-val">
        <span class="settings-err">${escHtml(String(f.error || '').slice(0, 300))}</span>
        <span class="settings-dim"> · ${escHtml(fmtAgo(f.at))}</span>
      </span>
    </div>`).join(''));
}

function lastRun(ov) {
  const ts = ov.sources.map(s => s.last_completed_at).filter(Boolean).sort();
  return ts.length ? ts[ts.length - 1] : null;
}

function memoriesTable(ov) {
  const byUser = ov.memories_by_user || {};
  const uids = Object.keys(byUser).sort();
  if (!uids.length) return `<div class="settings-row"><span class="settings-val">${escHtml(t('tab.sistema.no_memories'))}</span></div>`;
  const types = ['memory', 'journal', 'coding_session'];
  return `<div class="set-scroll"><table class="set-table">
    <tr><th>${escHtml(t('tab.sistema.col.user'))}</th>${types.map(ty => `<th class="num">${escHtml(t(`tab.sistema.memtype.${ty}`))}</th>`).join('')}
        <th class="num">${escHtml(t('tab.sistema.col.total'))}</th><th class="num">${escHtml(t('tab.sistema.col.superseded'))}</th></tr>
    ${uids.map(u => {
      const e = byUser[u];
      return `<tr><td><span class="status-dot" style="background:${userColor(u)}"></span>${escHtml(u)}</td>
        ${types.map(ty => `<td class="num">${n(e.by_type[ty] || 0)}</td>`).join('')}
        <td class="num"><b>${n(e.total)}</b></td>
        <td class="num settings-dim">${n(e.superseded)}</td></tr>`;
    }).join('')}
  </table></div>
  <div class="settings-note">${escHtml(t('tab.sistema.superseded_note'))}</div>`;
}

// ── 2. Sorgenti ──────────────────────────────────────────────────────────────
async function renderSorgenti(body) {
  const ov = await getOverview();

  const cards = ov.sources.map(s => {
    const cls = !s.configured ? 'conn--off'
      : (s.last_error || (s.docs === 0 && s.kind !== 'derivato')) ? 'conn--warn' : 'conn--ok';
    const dist = s.distill || {};
    const distStr = Object.keys(dist).length
      ? Object.entries(dist).map(([k, v]) => `${k} ${n(v)}`).join(' · ') : '—';
    return `
      <div class="conn ${escHtml(cls)}">
        <div class="conn-head">
          <span>${escHtml(s.icon)}</span>
          <span class="conn-name">${escHtml(s.label)}</span>
          <span class="conn-kind">${escHtml(s.kind)}</span>
        </div>
        <div class="conn-nums">
          <div class="conn-num"><b>${n(s.docs)}</b><span>${escHtml(t('tab.sistema.kpi.docs'))}</span></div>
          <div class="conn-num"><b>${n(s.chunks)}</b><span>${escHtml(t('tab.sistema.conn.chunks'))}</span></div>
          ${s.tombstones ? `<div class="conn-num"><b>${n(s.tombstones)}</b><span>${escHtml(t('tab.sistema.conn.removed'))}</span></div>` : ''}
        </div>
        ${splitBar(s.by_user)}
        <div class="conn-meta">
          <b>${escHtml(t('tab.sistema.conn.last_run'))}</b> ${escHtml(fmtAgo(s.last_completed_at))}<br>
          <b>${escHtml(t('tab.sistema.conn.routing'))}</b> ${escHtml(s.routing)}<br>
          <b>${escHtml(t('tab.sistema.conn.credentials'))}</b> ${s.creds === 'registry'
            ? escHtml(t('tab.sistema.conn.creds_registry'))
            : s.creds === 'env' ? escHtml(t('tab.sistema.conn.creds_env')) : '—'}<br>
          <b>${escHtml(t('tab.sistema.conn.distillation'))}</b> ${escHtml(distStr)}
        </div>
        ${s.last_error ? `<div class="conn-err">${escHtml(s.last_error)}</div>` : ''}
      </div>`;
  }).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.pipeline'), ov.sources.map(pipeRow).join('') +
      `<div class="settings-note">${escHtml(t('tab.sistema.pipeline_note'))}</div>`)}

    ${sect(t('tab.sistema.connectors'), `<div class="conn-grid">${cards}</div>
      <div class="settings-note">${escHtml(t('tab.sistema.conn.legend'))}</div>`)}

    ${sect(t('tab.sistema.coverage_by_user'), coverageTable(ov))}

    ${sect(t('tab.sistema.siyuan.title'), `
      <p class="settings-note">${escHtml(t('tab.sistema.siyuan.note'))}</p>
      <div id="siyuan-notebook-list">${spinner()}</div>`)}`;

  await loadSiyuanNotebookOwners();
}

// La riga PIPELINE DI INGEST della specifica: pallino, nome, riga mono con la
// cadenza, ultimo run a destra.
//
// Due scostamenti, entrambi per mancanza di dato e non per scelta estetica.
// 1) La cadenza non è per sorgente: l'ingest è UN job di cron ogni sei ore che
//    le percorre tutte in fila (vedi Automazioni). Mostrare "ogni 6h" su
//    quattordici righe sarebbe quattordici volte la stessa informazione
//    presentata come se fosse per riga; la cadenza sta nella nota sotto, e al
//    suo posto la riga mono porta il dato che davvero varia — tipo, ambito e
//    stato dell'ultima esecuzione.
// 2) Niente bottone «Esegui ora»: non esiste alcun endpoint che lanci un ingest
//    (l'OpenAPI di mem0-api ha /v1/ingest/overview e /v1/ingest/recent, e basta).
//    Un bottone che non fa partire niente è peggio di un bottone assente.
function pipeRow(s) {
  const state_ = !s.configured ? 'off'
    : s.last_error ? 'bad'
    : (s.docs === 0 && s.kind !== 'derivato') ? 'warn' : 'ok';
  const chip = state_ === 'ok' ? 'set-chip--ok' : state_ === 'warn' ? 'set-chip--warn'
    : state_ === 'bad' ? 'set-chip--bad' : '';
  return `<div class="pipe-row">
    <span class="status-dot status-${escHtml(state_)}"></span>
    <span class="pipe-main">
      <span class="pipe-name">${escHtml(s.label)}</span>
      <span class="pipe-sched"> · ${escHtml(s.kind)} · ${escHtml(t(`tab.sistema.scope.${s.scope}`, null, s.scope))}</span>
    </span>
    <span class="set-chip ${escHtml(chip)}">${escHtml(t(`tab.sistema.pipe_state.${state_}`))}</span>
    <span class="pipe-last">${escHtml(fmtAgo(s.last_completed_at))}</span>
  </div>`;
}

function splitBar(byUser) {
  const entries = Object.entries(byUser || {}).filter(([, v]) => v.chunks > 0);
  if (entries.length < 1) return '';
  const tot = entries.reduce((a, [, v]) => a + v.chunks, 0);
  return `
    <div class="split">${entries.map(([u, v]) =>
      `<i style="width:${(v.chunks / tot * 100).toFixed(1)}%;background:${userColor(u)}"
          title="${escHtml(t('tab.sistema.split_title', { user: u, chunks: n(v.chunks) }))}"></i>`).join('')}</div>
    <div class="split-legend">${entries.map(([u, v]) =>
      `<span><i style="background:${userColor(u)}"></i>${escHtml(u)} ${n(v.docs)}</span>`).join('')}</div>`;
}

function coverageTable(ov) {
  const users = [...new Set(ov.sources.flatMap(s => Object.keys(s.by_user)))].sort();
  if (!users.length) return `<div class="empty">${escHtml(t('tab.sistema.no_docs'))}</div>`;
  const active = ov.sources.filter(s => s.docs > 0);
  return `<div class="set-scroll"><table class="set-table">
    <tr><th>${escHtml(t('tab.sistema.col.source'))}</th>${users.map(u => `<th class="num">${escHtml(u)}</th>`).join('')}<th class="num">${escHtml(t('tab.sistema.col.total'))}</th></tr>
    ${active.map(s => `<tr>
      <td>${escHtml(s.icon)} ${escHtml(s.label)}</td>
      ${users.map(u => {
        const e = s.by_user[u];
        return `<td class="num">${e ? `${n(e.docs)}<span class="settings-dim"> / ${n(e.chunks)}</span>` : '<span class="settings-dim">—</span>'}</td>`;
      }).join('')}
      <td class="num"><b>${n(s.docs)}</b></td></tr>`).join('')}
    <tr><td><b>${escHtml(t('tab.sistema.col.total'))}</b></td>
      ${users.map(u => {
        const docs = active.reduce((a, s) => a + (s.by_user[u]?.docs || 0), 0);
        return `<td class="num"><b>${n(docs)}</b></td>`;
      }).join('')}
      <td class="num"><b>${n(ov.totals.docs)}</b></td></tr>
  </table></div>
  <div class="settings-note">${escHtml(t('tab.sistema.coverage_note'))}</div>`;
}

// ── SiYuan notebook ownership ────────────────────────────────────────────────
async function loadSiyuanNotebookOwners() {
  const el = root?.querySelector('#siyuan-notebook-list');
  if (!el) return;
  try {
    const [data, usersData] = await Promise.all([api('/v1/siyuan/notebooks'), api('/v1/users/?active=true')]);
    const users = usersData.results || [];
    const options = users.map(u =>
      `<option value="${escHtml(u.user_id)}">${escHtml(u.user_id)} — ${escHtml(u.display_name)}</option>`).join('');
    const notebooks = data.notebooks || [];
    if (!notebooks.length) {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.siyuan.none'))}</div>`;
      return;
    }
    el.innerHTML = notebooks.map(nb => `
      <div class="settings-row settings-row--center">
        <span class="settings-key settings-strong settings-key--auto">${escHtml(nb.name)}</span>
        <select class="search-input set-select" data-siyuan-owner="${escHtml(nb.id)}"
                aria-label="${escHtml(t('tab.sistema.siyuan.owner_aria', { notebook: nb.name }))}">
          <option value="">${escHtml(t('tab.sistema.siyuan.unassigned'))}</option>${options}
        </select>
        <label class="set-inline-label">
          <input type="checkbox" data-siyuan-distill="${escHtml(nb.id)}" ${nb.distill_to_memory ? 'checked' : ''}> ${escHtml(t('tab.sistema.siyuan.distill'))}
        </label>
        <button class="btn btn-sm" data-action="save-siyuan-owner" data-notebook-id="${escHtml(nb.id)}">${escHtml(t('common.save'))}</button>
        <code class="settings-dim">${escHtml(nb.id)}</code>
      </div>`).join('');
    notebooks.forEach(nb => {
      const sel = el.querySelector(`[data-siyuan-owner="${CSS.escape(nb.id)}"]`);
      if (sel) sel.value = nb.owner_id || '';
    });
  } catch (e) {
    el.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.siyuan.unreachable', { message: e.message }))}</div>`;
  }
}

async function saveSiyuanNotebookOwner(notebookId) {
  const owner = root?.querySelector(`[data-siyuan-owner="${CSS.escape(notebookId)}"]`)?.value;
  const distill = !!root?.querySelector(`[data-siyuan-distill="${CSS.escape(notebookId)}"]`)?.checked;
  if (!owner) { toast(t('tab.sistema.siyuan.pick_owner')); return; }
  try {
    await api(`/v1/siyuan/notebooks/${encodeURIComponent(notebookId)}`,
      { method: 'PUT', body: { owner_id: owner, distill_to_memory: distill } });
    toast(t('tab.sistema.siyuan.saved'));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// ── Form dei connettori, generato dal catalogo ───────────────────────────────
// Nessun campo è scritto qui: label, tipo, obbligatorietà e testi di aiuto
// arrivano da packages/brain_core/connectors/. Aggiungere un servizio al progetto non
// richiede di toccare questo file.

function connectorCard(key, c, st, it) {
  const cfg = st?.config || {};
  const fromEnv = new Set(st?.from_env || []);
  const elsewhere = st?.elsewhere;
  // «Fornito dal server»: l'istanza del server (es. media-agent) è già collegata; i campi personali sono solo
  // un'alternativa facoltativa, quindi non si dichiara «Mancano: Chiave API» (la scheda diceva il contrario di sé stessa).
  const serverProvided = !!(it && it.state === 'provided_by_server');
  const missing = serverProvided ? [] : (st?.missing || []);
  const ok = st?.configured && !missing.length;
  let badgeHtml = '';
  if (it) {
    const badgeCls = it.state === 'needs_action' ? 'settings-warn' : (it.state === 'off' || it.state === 'unavailable') ? 'svc-unset' : 'svc-set';
    badgeHtml = `<span class="${escHtml(badgeCls)}">● ${escHtml(t(integrationStateKey(it.state)))}</span>`;
  } else {
    badgeHtml = elsewhere ? `<span class="svc-set">● ${escHtml(t('tab.sistema.svc.badge_env'))}</span>`
      : ok ? `<span class="svc-set">● ${escHtml(t('tab.sistema.svc.badge_linked'))}</span>`
      : st?.configured ? `<span class="settings-warn">● ${escHtml(t('tab.sistema.svc.badge_incomplete'))}</span>`
      : `<span class="svc-unset">○ ${escHtml(t('tab.sistema.svc.badge_unset'))}</span>`;
  }

  const integrationNoteHtml = it && (it.state === 'provided_by_server' || it.reason === 'reuses') ? `<div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>` : '';
  const unlocksHtml = !it && !st?.configured && !elsewhere && c.unlocks ? `<div class="settings-note settings-tight svc-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const envWarningHtml = !it && elsewhere ? `<div class="settings-note settings-warn settings-tight">${escHtml(t('tab.sistema.svc.env_warning'))}</div>` : '';
  const docsHtml = c.docs ? ` <a href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  return `
    <div class="svc" data-svc="${escHtml(key)}">
      <div class="svc-head">
        <span>${escHtml(c.icon)}</span><span>${escHtml(cText(key, 'label', c.label))}</span>
        <span style="margin-left:auto;font-size:var(--f-xs)">${badgeHtml}</span>
      </div>
      <div class="settings-note settings-tight">
        ${escHtml(cText(key, 'summary', c.summary))}${docsHtml}
      </div>
      ${integrationNoteHtml}${unlocksHtml}${envWarningHtml}
      <div class="svc-fields">
        ${(c.fields || []).map(f => {
          const k = f.key;
          const cur = cfg[k];
          return `
          <div class="svc-field">
            <label for="svc-${escHtml(key)}-${escHtml(k)}">
              ${escHtml(cField(key, f, 'label'))}${f.required ? ' *' : ''}
              ${cur !== undefined
                ? `<span class="${escHtml(fromEnv.has(k) ? 'svc-env' : 'svc-set')}">— ${escHtml(
                     t(fromEnv.has(k) ? 'tab.sistema.svc.from_env' : 'tab.sistema.svc.current',
                       { value: String(cur) }))}</span>`
                : `<span class="svc-unset">— ${escHtml(t('tab.sistema.svc.empty'))}</span>`}
            </label>
            <input class="search-input" id="svc-${escHtml(key)}-${escHtml(k)}"
                   data-field="${escHtml(k)}"
                   type="${f.secret ? 'password' : f.type === 'int' ? 'number' : 'text'}"
                   autocomplete="off"
                   placeholder="${escHtml(cur !== undefined ? t('tab.sistema.svc.keep_current')
                                                            : (f.placeholder || f.default || ''))}">
            ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}
          </div>`;
        }).join('')}
      </div>
      ${missing.length ? `<div class="settings-note settings-warn">
        ${escHtml(t('tab.sistema.svc.missing', { fields: missing.join(', ') }))}</div>` : ''}
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3)">
        <button class="btn btn-primary btn-sm" data-action="save-service" data-svc="${escHtml(key)}">${escHtml(t('common.save'))}</button>
        ${c.testable && c.scope === 'per_user' && Object.keys(cfg).length ? `<button class="btn btn-sm" data-action="test-service"
           data-svc="${escHtml(key)}">${escHtml(t('tab.sistema.svc.test'))}</button>` : ''}
        ${Object.keys(cfg).length ? `<button class="btn btn-danger btn-sm" data-action="clear-service"
           data-svc="${escHtml(key)}" data-label="${escHtml(cText(key, 'label', c.label))}">${escHtml(t('tab.sistema.svc.unlink'))}</button>` : ''}
      </div>
    </div>`;
}

// ── Connettori a più account (es. Email: N caselle per persona) ─────────────
// Ogni istanza ha un id scelto dalla persona (`personale`, `lavoro`) e vive in
// /v1/users/<u>/services/<key>/instances/<id>. Stessi campi del catalogo, stessa
// regola dei segreti: il GET li maschera, il PATCH scrive solo ciò che è pieno.
// Un campo di un'istanza: ogni valore passa da escHtml() qui dentro.
function instanceField(key, iid, cfg, f) {
  {
    const k = f.key;
    const cur = cfg[k];
    const id = `svc-${key}-${iid}-${k}`;
    if (f.type === 'bool') {
      const on = ['1', 'true', 'si', 'yes'].includes(String(cur ?? '').toLowerCase());
      return `<div class="svc-field"><label class="set-inline-label">
          <input type="checkbox" id="${escHtml(id)}" data-field="${escHtml(k)}" data-bool="1" ${on ? 'checked' : ''}>
          ${escHtml(cField(key, f, 'label'))}</label>
          ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}</div>`;
    }
    return `<div class="svc-field">
        <label for="${escHtml(id)}">${escHtml(cField(key, f, 'label'))}${f.required ? ' *' : ''}
          ${cur !== undefined ? `<span class="svc-set">— ${escHtml(t('tab.sistema.svc.current', { value: String(cur) }))}</span>` : ''}
        </label>
        <input class="search-input" id="${escHtml(id)}" data-field="${escHtml(k)}"
               type="${f.secret ? 'password' : f.type === 'int' ? 'number' : 'text'}" autocomplete="off"
               placeholder="${escHtml(cur !== undefined ? t('tab.sistema.svc.keep_current') : (f.placeholder || f.default || ''))}">
        ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}
      </div>`;
  }
}

function multiConnectorCard(key, c, st, it) {
  const inst = st?.instances || {};
  const ids = Object.keys(inst);
  const label = cText(key, 'label', c.label);
  let badgeHtml = '';
  if (it) {
    const badgeCls = it.state === 'needs_action' ? 'settings-warn' : (it.state === 'off' || it.state === 'unavailable') ? 'svc-unset' : 'svc-set';
    badgeHtml = `<span class="${escHtml(badgeCls)}">● ${escHtml(t(integrationStateKey(it.state)))}</span>`;
  } else {
    badgeHtml = ids.length
      ? `<span class="svc-set">● ${escHtml(t('tab.sistema.svc.multi_count', { count: ids.length }))}</span>`
      : `<span class="svc-unset">○ ${escHtml(t('tab.sistema.svc.badge_unset'))}</span>`;
  }
  const rows = ids.map(iid => {
    const cfg = inst[iid].config || {};
    const missing = inst[iid].missing || [];
    const isDefault = ['1', 'true'].includes(String(cfg.default || '').toLowerCase());
    return `<details class="svc-inst" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">
      <summary><b>${escHtml(iid)}</b> · ${escHtml(String(cfg.address || ''))}
        ${isDefault ? ` · ${escHtml(t('tab.sistema.svc.multi_default'))}` : ''}
        ${missing.length ? ` · <span class="settings-warn">${escHtml(t('tab.sistema.svc.missing', { fields: missing.join(', ') }))}</span>` : ''}
      </summary>
      <div class="svc-fields">${(c.fields || []).map(f => instanceField(key, iid, cfg, f)).join('')}</div>
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3)">
        <button class="btn btn-primary btn-sm" data-action="save-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('common.save'))}</button>
        <button class="btn btn-sm" data-action="test-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('tab.sistema.svc.multi_test'))}</button>
        <button class="btn btn-danger btn-sm" data-action="delete-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('tab.sistema.svc.unlink'))}</button>
      </div>
    </details>`;
  }).join('');
  const room = ids.length < (c.max_instances || 10);
  const integrationNoteHtml = it && (it.state === 'provided_by_server' || it.reason === 'reuses') ? `<div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>` : '';
  const unlocksHtml = !it && !ids.length && c.unlocks ? `<div class="settings-note settings-tight svc-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const docsHtml = c.docs ? ` <a href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  return `
    <div class="svc" data-svc="${escHtml(key)}" data-multi="1">
      <div class="svc-head">
        <span>${escHtml(c.icon)}</span><span>${escHtml(label)}</span>
        <span style="margin-left:auto;font-size:var(--f-xs)">${badgeHtml}</span>
      </div>
      <div class="settings-note settings-tight">
        ${escHtml(cText(key, 'summary', c.summary))}${docsHtml}
      </div>
      ${integrationNoteHtml}${unlocksHtml}
      ${rows}
      ${room ? `<details class="svc-inst" data-svc="${escHtml(key)}" data-inst="">
        <summary>＋ ${escHtml(t('tab.sistema.svc.multi_add', { service: label }))}</summary>
        <div class="svc-field">
          <label for="svc-${escHtml(key)}-new-id">${escHtml(t('tab.sistema.svc.multi_id'))} *</label>
          <input class="search-input" id="svc-${escHtml(key)}-new-id" data-new-id="1" type="text"
                 autocomplete="off" placeholder="personale" pattern="[a-z0-9][a-z0-9_-]{0,31}">
          <div class="settings-note">${escHtml(t('tab.sistema.svc.multi_id_help'))}</div>
        </div>
        <div class="svc-fields">${(c.fields || []).map(f => instanceField(key, '_new', {}, f)).join('')}</div>
        <button class="btn btn-primary btn-sm" data-action="save-instance" data-svc="${escHtml(key)}" data-inst="">${escHtml(t('common.save'))}</button>
      </details>` : ''}
    </div>`;
}

// An administrator looking at somebody ELSE's mailboxes (SPEC §311.1): read-only rows and «Remove» only.
// The server refuses add/edit/test (403 mail.owner_only), so the controls are not drawn at all.
function mailAdminCard(key, c, st) {
  const rows = adminMailboxRows(st?.instances).map(r => `<div class="settings-row" style="display:block" data-mbox="${escHtml(r.id)}">
      <div class="settings-strong">${escHtml(r.name)}${r.provider ? ` <span class="settings-dim">· ${escHtml(r.provider)}</span>` : ''}</div>
      <div class="settings-note" role="status">${escHtml(t(r.status.key))}</div>
      <div class="set-form-row"><button class="btn btn-sm btn-danger" data-action="admin-remove-mailbox"
        data-svc="${escHtml(key)}" data-inst="${escHtml(r.id)}" data-name="${escHtml(r.name)}">${escHtml(t('tab.sistema.mail.admin_remove'))}</button></div></div>`).join('');
  return `<div class="svc" data-svc="${escHtml(key)}" data-multi="1" data-admin-readonly="1">
      <div class="svc-head"><span>${escHtml(c.icon)}</span><span>${escHtml(t('tab.sistema.mail.title'))}</span></div>
      <div class="settings-note settings-tight">${escHtml(t('tab.sistema.mail.admin_note'))}</div>
      ${rows || `<p class="settings-note">${escHtml(t('tab.sistema.mail.empty'))}</p>`}</div>`;
}

async function adminRemoveMailbox(key, iid, name) {
  if (!confirm(t('tab.sistema.mail.admin_confirm_remove', { name: name || iid }))) return;
  try {
    await api(instPath(key, iid), { method: 'DELETE' });
    toast(t('tab.sistema.svc.unlinked', { service: name || iid }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

const instPath = (key, iid) =>
  `/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}/instances/${encodeURIComponent(iid)}`;

async function saveInstance(key, iid) {
  const box = root?.querySelector(`.svc-inst[data-svc="${CSS.escape(key)}"][data-inst="${CSS.escape(iid)}"]`);
  if (!box || !svcTargetUser) return;
  let id = iid;
  if (!id) {
    id = (box.querySelector('input[data-new-id]')?.value || '').trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id)) { toast(t('tab.sistema.svc.multi_id_help')); return; }
  }
  const patch = {};
  box.querySelectorAll('input[data-field]').forEach(i => {
    if (i.dataset.bool) { patch[i.dataset.field] = i.checked ? 'true' : 'false'; return; }
    const v = i.value.trim();
    if (v) patch[i.dataset.field] = v;     // vuoto = non toccare (segreti mascherati)
  });
  if (!iid && !patch.label) patch.label = id;
  try {
    await api(instPath(key, id), { method: 'PATCH', body: { config: patch } });
    toast(t('tab.sistema.svc.saved', { service: `${cText(key, 'label', catalog?.[key]?.label) || key} · ${id}` }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

async function testInstance(key, iid) {
  try {
    const d = await api(`${instPath(key, iid)}/test`, { method: 'POST', body: {} });
    const v = { service: iid, imap: d?.imap || '—', smtp: d?.smtp || '—' };
    toast(d?.ok ? t('tab.sistema.svc.multi_test_ok', v)
      : d?.reason === 'incomplete' ? t('tab.sistema.svc.multi_test_incomplete', v)
      : t('tab.sistema.svc.multi_test_failed', v));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

async function deleteInstance(key, iid) {
  if (!confirm(t('tab.sistema.svc.confirm_unlink', { service: iid }))) return;
  try {
    await api(instPath(key, iid), { method: 'DELETE' });
    toast(t('tab.sistema.svc.unlinked', { service: iid }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// L'utente di cui si stanno modificando i collegamenti: se stessi nella sezione
// self-service, chiunque nella sezione amministrativa.
let svcTargetUser = '';

// «Stai configurando come: X» — whenever an administrator edits somebody
// else's connectors, wherever the form is. The server records every such
// read and change (GET /v1/users/<u>/audit), and the person sees it.
function actingAsBanner(uid) {
  if (!me || !uid || uid === me.user_id) return '';
  const u = (state.users || []).find(x => x.user_id === uid);
  const name = u?.display_name || uid;
  return `<div class="settings-note settings-warn" role="status" data-acting-as="${escHtml(uid)}">
    ⚠ ${escHtml(t('tab.gestisci.acting_as', { user: name, id: uid }))}
    <span class="settings-dim">— ${escHtml(t('tab.gestisci.acting_as_note'))}</span></div>`;
}

async function renderConnectorForms(uid, container) {
  svcTargetUser = uid;
  container.innerHTML = spinner();
  let services = {}, intData = null;
  try {
    // getIntegrations never throws: without it the cards keep their old badges
    const [svcs, ints] = await Promise.all([api(`/v1/users/${encodeURIComponent(uid)}/services`),
                                            getIntegrations(uid)]);
    services = svcs.services || {};
    intData = ints;
  } catch (e) {
    container.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.svc.unavailable', { message: e.message }))}</div>`;
    return;
  }
  const ints = integrationsById(intData);
  // her own page: the guided «Mail» card replaces the raw multi-account form (an administrator
  // looking at somebody else's modules keeps the generic one, with redacted addresses)
  const ownPage = container.id === 'my-connectors';
  const cards = connectorsByScope('per_user').filter(([key]) => !(ownPage && key === 'email')).map(([key, c]) =>
    key === 'email' && !ownPage && uid !== me?.user_id ? mailAdminCard(key, c, services[key])
      : (c.multi ? multiConnectorCard : connectorCard)(key, c, services[key], ints[key]));
  const orphans = Object.entries(services).filter(([k, v]) => v.unknown)
    .map(([k, v]) => `<div class="settings-note settings-warn">
      ${escHtml(t('tab.sistema.svc.orphan', { key: k, config: JSON.stringify(v.config) }))}</div>`);
  container.innerHTML = actingAsBanner(uid) + cards.join('') + orphans.join('');
}

// ── Registro «per conto di» ─────────────────────────────────────────────────
const AUDIT_ACTIONS = ['view', 'service.update', 'service.replace', 'service.unlink', 'service.test',
  'instance.update', 'instance.delete', 'instance.test', 'user.create', 'user.update',
  'user.deactivate', 'grant.add', 'grant.revoke',
  'impersonation.start', 'impersonation.end', 'impersonation.action', 'impersonation.denied'];

function auditWhat(e) {
  const d = e.detail || {};
  const bits = [];
  if (d.what) bits.push(d.what);
  if (d.service) bits.push(d.instance ? `${d.service} · ${d.instance}` : d.service);
  if (d.keys?.length) bits.push(t('tab.gestisci.audit_keys', { keys: d.keys.join(', ') }));
  if (d.fields?.length) bits.push(t('tab.gestisci.audit_keys', { keys: d.fields.join(', ') }));
  if (d.object) bits.push(`${d.subject} → ${d.object} (${d.mode})`);
  if (d.method && d.path) bits.push(`${d.method} ${d.path}`);
  if (d.reason) bits.push(d.reason);
  if (d.ok !== undefined) bits.push(d.ok ? '✓' : '✗');
  return bits.join(' · ');
}

async function renderAudit(container, uid) {
  if (!container) return;
  container.innerHTML = spinner();
  let events = [];
  try {
    events = (await api(`/v1/users/${encodeURIComponent(uid)}/audit?limit=100`)).events || [];
  } catch (e) {
    container.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.error', { message: e.message }))}</div>`;
    return;
  }
  if (!events.length) {
    container.innerHTML = `<div class="settings-note">${escHtml(t('tab.gestisci.audit_empty'))}</div>`;
    return;
  }
  container.innerHTML = events.map(e => {
    const action = AUDIT_ACTIONS.includes(e.action) ? t(`tab.gestisci.action.${e.action.replace(/\./g, '_')}`) : e.action;
    return `<div class="settings-row">
      <span class="settings-key">${escHtml(fmtDt(e.at))}</span>
      <span class="settings-val"><b>${escHtml(e.actor)}</b> — ${escHtml(action)}
        <span class="settings-dim">${escHtml(auditWhat(e))}</span></span></div>`;
  }).join('');
}

// ── Gestisci utente (scheda accanto ad «Accessi»: js/tabs/gestisci.js) ───────
// Un amministratore sceglie una persona e ne vede/modifica i moduli collegati
// «come lei»; sotto, il registro di ciò che gli amministratori hanno fatto sul
// suo profilo. Chi non amministra vede solo il proprio registro. Le regole sono
// del server (mem0-api: self_or_admin + brain_admin_audit), qui solo la vista.
async function renderGestisci(body) {
  const who = await getMe();
  if (!who.is_admin) {
    body.innerHTML = `
      ${sect(t('tab.gestisci.my_audit_title'), `
        <p class="settings-note">${escHtml(t('tab.gestisci.my_audit_note'))}</p>
        <div id="mg-audit"></div>`)}
      <div class="settings-note">${escHtml(t('tab.gestisci.admin_only'))}</div>`;
    await renderAudit(body.querySelector('#mg-audit'), who.user_id);
    return;
  }
  let users = [];
  try {
    users = (await api('/v1/users/?active=true')).results || [];
  } catch { users = state.users || []; }
  // Opens on the signed-in person and loads ONLY her own forms: another
  // person's configuration is read after an explicit «Configure as» (audited).
  manageTarget = defaultTarget(who);
  const others = enterableUsers(users, who);
  const shared = sharedSpaces(users);
  body.innerHTML = `
    ${sect(t('tab.gestisci.title'), `
      <p class="settings-note">${escHtml(t('tab.gestisci.note'))}</p>
      <div class="set-form-row set-form-row--top"><span class="settings-dim">${escHtml(t('tab.gestisci.configuring_self', { user: who.display_name || who.user_id }))}</span></div>
      ${others.length || shared.length ? `<ul class="settings-list" aria-label="${escHtml(t('tab.gestisci.people'))}">${others.map(u => `
        <li class="settings-row"><span class="settings-key">${escHtml(u.display_name || u.user_id)} <span class="settings-dim">(${escHtml(u.user_id)})</span></span>
        <button type="button" class="btn" data-action="mg-enter" data-user="${escHtml(u.user_id)}" data-admin="${needsConfirm(u) ? '1' : ''}">${escHtml(t('tab.gestisci.enter_as', { user: u.display_name || u.user_id }))}</button></li>`).join('')}${shared.map(u => `
        <li class="settings-row"><span class="settings-key">${escHtml(t('tab.gestisci.shared_row', { name: u.display_name || u.user_id }))}</span>
        <button type="button" class="btn" data-action="mg-shared" data-user="${escHtml(u.user_id)}">${escHtml(t('tab.gestisci.configure_shared'))}</button></li>`).join('')}</ul>` : ''}
      <div id="mg-connectors"></div>`)}` + sect(t('tab.gestisci.audit_title'), '<div id="mg-audit"></div>');
  await drawManage(body, manageTarget);
}

async function drawManage(body, uid) {
  manageTarget = uid;
  await Promise.all([renderConnectorForms(uid, body.querySelector('#mg-connectors')),
    renderAudit(body.querySelector('#mg-audit'), uid)]);
}

// «Configure as <person>» (SPEC 321): the explicit act that opens a recorded,
// time-limited session on somebody else's profile. The hard limits are read
// first, in plain language; the server enforces them whatever this page does.
async function enterAs(uid, isAdminTarget) {
  const u = (state.users || []).find(x => x.user_id === uid);
  const name = u?.display_name || uid;
  const limits = HARD_LIMIT_KEYS.map(k => '• ' + t(`tab.gestisci.limits.${k}`)).join('\n');
  const intro = t(isAdminTarget ? 'tab.gestisci.enter_confirm_admin' : 'tab.gestisci.enter_confirm', { user: name });
  if (!confirm(`${intro}\n\n${t('tab.gestisci.limits_title')}\n${limits}\n\n${t('tab.gestisci.limits_sit')}`)) return;
  try {
    await startSession(uid, isAdminTarget);
  } catch (e) {
    toast(t('tab.gestisci.start_failed', { message: e.message }));
    return;
  }
  // The cookie must really be there (a Secure cookie is dropped on plain http): ask the server.
  const st = await sessionStatus();
  if (!st.active) { toast(t('tab.gestisci.start_failed', { message: t('tab.gestisci.no_cookie') })); return; }
  try { localStorage.setItem('sb-tab', 'sistema'); localStorage.setItem('sb-set-section', 'collegamenti'); localStorage.removeItem('sb-user'); } catch { /* private mode */ }
  location.assign('/');
}

let manageTarget = '';

// Entry point of the «Gestisci utente» tab: the same module (connector forms,
// click handling), drawn as one page without the settings sub-navigation.
export async function initManage(el) {
  root = el;
  el.innerHTML = spinner();
  el.removeEventListener('click', handleClick);
  el.addEventListener('click', handleClick);
  me = null; catalog = null;
  await getMe();
  try { await getCatalog(); } catch { catalog = {}; }
  el.innerHTML = '<section><div id="mg-body"></div></section>';
  await renderGestisci(el.querySelector('#mg-body'));
}

async function saveService(key) {
  const box = root?.querySelector(`.svc[data-svc="${CSS.escape(key)}"]`);
  if (!box || !svcTargetUser) return;
  const patch = {};
  box.querySelectorAll('input[data-field]').forEach(i => {
    const v = i.value.trim();
    if (v) patch[i.dataset.field] = v;   // vuoto = non toccare: il GET maschera i segreti
  });
  if (!Object.keys(patch).length) { toast(t('tab.sistema.svc.nothing_to_update')); return; }
  const shared = (catalog?.[key]?.scope === 'shared');
  const path = shared ? `/v1/services/${encodeURIComponent(key)}`
                      : `/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}`;
  try {
    await api(path, { method: 'PATCH', body: { config: patch } });
    toast(t('tab.sistema.svc.saved', { service: cText(key, 'label', catalog?.[key]?.label) || key }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// «Prova»: una richiesta autenticata fatta da mem0-api con la configurazione
// SALVATA (prima si salva, poi si prova). Torna solo esito e codice HTTP.
async function testService(key) {
  if (!svcTargetUser) return;
  const label = cText(key, 'label', catalog?.[key]?.label) || key;
  try {
    const d = await api(`/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}/test`,
      { method: 'POST', body: {} });
    const v = { service: label, status: d?.status ?? '—' };
    toast(d?.ok ? t('tab.sistema.svc.test_ok', v)
      : d?.reason === 'rejected' ? t('tab.sistema.svc.test_rejected', v)
      : d?.reason === 'unreachable' ? t('tab.sistema.svc.test_unreachable', v)
      : d?.reason === 'incomplete' ? t('tab.sistema.svc.test_incomplete', v)
      : t('tab.sistema.svc.test_failed', v));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

async function clearService(key, label) {
  if (!confirm(t('tab.sistema.svc.confirm_unlink', { service: label }))) return;
  const shared = (catalog?.[key]?.scope === 'shared');
  try {
    if (shared) {
      const cur = await api(`/v1/services/${encodeURIComponent(key)}`);
      const wipe = {}; Object.keys(cur.config || {}).forEach(k => { wipe[k] = ''; });
      await api(`/v1/services/${encodeURIComponent(key)}`, { method: 'PATCH', body: { config: wipe } });
    } else {
      await api(`/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}`,
        { method: 'PUT', body: { config: {} } });
    }
    toast(t('tab.sistema.svc.unlinked', { service: label }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

async function reloadCurrentForms() {
  const mg = root?.querySelector('#mg-connectors');
  if (mg) {
    await renderConnectorForms(svcTargetUser, mg);
    return renderAudit(root.querySelector('#mg-audit'), svcTargetUser);
  }
  const own = root?.querySelector('#my-connectors');
  if (own) return renderConnectorForms(svcTargetUser, own);
  const admin = root?.querySelector('#svc-list');
  if (admin) return renderConnectorForms(svcTargetUser, admin);
  const sh = root?.querySelector('#shared-list');
  // Si ridisegna con lo STESSO filtro con cui è stato disegnato: ricaricarlo
  // senza filtro farebbe comparire i due modelli in fondo a «Connettori» dopo
  // il primo salvataggio, e sparire di nuovo al cambio di sezione.
  if (sh) return renderSharedConnectors(sh, sharedFilter);
}

// ── 1b. Servizi — connettori, server add-on, sorgenti ──────────────────────
// Sezione unificata: il catalogo dei connettori (cosa il brain sa collegare),
// gli add-on server (Kiwix, mappe, OCR), e lo stato delle sorgenti di ingest
// (cosa la pipeline ha indicizzato). È una sola domanda amministrativa:
// «come parla con il mondo esterno?» — connettori, estensioni, e flussi dati.
async function renderServizi(body) {
  const me = await getMe();
  body.innerHTML = '<div id="svc-cat"></div><div id="svc-addons"></div><div id="svc-ingest"></div>';
  await renderConnettori(body.querySelector('#svc-cat'));
  const intData = await getIntegrations(me.user_id);
  const addons = ((intData && intData.items) || []).filter(it => it.kind === 'addon');
  if (addons.length) {
    body.querySelector('#svc-addons').innerHTML = sect(t('tab.sistema.int.addons_title'), `<p class="settings-note">${escHtml(t('tab.sistema.servizi.addons_note'))}</p>` + integrationRowsHtml(addons));
  }
  // the ingest pipelines and what they indexed (its own titled sections)
  await renderSorgenti(body.querySelector('#svc-ingest'));
}

// ── 1c. Connettori — il catalogo ─────────────────────────────────────────────
// Non duplica più «Sorgenti»: lì si vede cosa ciascuna pipeline HA INDICIZZATO
// (documenti, chunk, ultimo run), qui cosa il brain SA COLLEGARE e a che punto
// sta ciascun pacchetto. È la differenza fra il registro di magazzino e il
// catalogo dei fornitori, e il design la fa esplicitamente.
//
// Le credenziali dei connettori condivisi (Paperless, SiYuan, AFFiNE) vivevano
// in fondo alla sezione «Utenti». Nessuna funzione è stata tolta: sono state
// spostate qui, dove la domanda che rispondono è la domanda della sezione.

// Colore del quadrato con le iniziali. Le categorie arrivano dal backend
// (packages/brain_core/connectors/) e una sconosciuta ricade su 'other':
// un connettore di terze parti deve poter comparire in questa griglia senza che
// nessuno aggiorni questa mappa.
const CAT_TONE = {
  ai: 'ai', documenti: 'doc', wiki: 'note', note: 'note', contatti: 'people',
  posizione: 'place', foto: 'place', salute: 'life', finanza: 'life',
  eventi: 'other', notifiche: 'other', cucina: 'life', casa: 'place', media: 'note', posta: 'people',
};

// Due lettere, non una: con quattordici connettori le iniziali singole
// collidono subito (Monica/Immich/Nextcloud → M/I/N, ma anche Paperless e
// hermes-push finirebbero per somigliarsi). Su una etichetta di una sola
// lettera si prende quella che c'è.
function catMark(label) {
  const clean = String(label || '?').replace(/[^\p{L}\p{N}]/gu, '');
  return clean.slice(0, 2) || '?';
}

function catCard(key, c, src, it) {
  const tone = CAT_TONE[c.category] || 'other';
  const configured = !!src?.configured;
  // Il catalogo non ha un flag `beta` e non lo inventiamo: le uniche due
  // condizioni che sappiamo distinguere davvero sono «collegato» e «non
  // collegato», più l'errore dell'ultimo run se c'è stato.
  const linkState = src?.last_error ? 'error' : configured ? 'linked' : 'unlinked';
  let chipCls = linkState === 'error' ? 'set-chip--bad' : linkState === 'linked' ? 'set-chip--ok' : '';
  let chipText = t(`tab.sistema.cat.state_${linkState}`);
  // When integration item exists, use its state instead
  if (it) {
    chipCls = integrationChipClass(it.state);
    chipText = t(integrationStateKey(it.state));
  }
  // Dove si configura questo connettore dipende dal suo ambito, ed è la sola
  // informazione che l'utente non può dedurre guardando la card.
  const target = c.category === 'ai' ? 'modelli'
    : c.scope === 'shared' ? 'servizi' : 'collegamenti';

  const itReasonHtml = it ? `<div class="cat-desc">${escHtml(integrationReason(it, t))}</div>` : '';
  const unset = it ? (it.state === 'off' || it.state === 'unavailable') : linkState === 'unlinked';
  const unlocksHtml = unset && c.unlocks ? `<div class="cat-desc cat-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const docsHtml = unset && c.docs ? `<a class="cat-docs" href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  return `
    <div class="cat-card">
      <div class="cat-head">
        <span class="cat-mark cat-mark--${escHtml(tone)}" aria-hidden="true">${escHtml(catMark(cText(key, 'label', c.label)))}</span>
        <span class="cat-name">${escHtml(cText(key, 'label', c.label))}</span>
      </div>
      <div><span class="set-chip ${escHtml(chipCls)}">${escHtml(chipText)}</span></div>
      <div class="cat-desc">${escHtml(cText(key, 'summary', c.summary))}</div>
      ${itReasonHtml}${unlocksHtml}${docsHtml}
      <div class="cat-foot">
        <span class="cat-meta">${escHtml(t(`tab.sistema.scope.${c.scope}`, null, c.scope))} · ${escHtml(c.category ? t(`tab.sistema.cat.kind.${c.category}`, null, c.category) : '—')}</span>
        <button class="cat-cfg" data-action="set-section" data-section="${escHtml(target)}"
                data-focus="${escHtml(key)}">${escHtml(t('tab.sistema.cat.configure'))}</button>
      </div>
    </div>`;
}

async function renderConnettori(body) {
  const me = await getMe();
  const [cat, ov, intData] = await Promise.all([
    getCatalog(),
    getOverview(),
    getIntegrations(me.user_id),
  ]);
  const byKey = Object.fromEntries((ov.sources || []).map(s => [s.key, s]));
  const ints = integrationsById(intData);
  // Ordinato sul testo tradotto, come connectorsByScope: un elenco ordinato
  // sull'inglese in una pagina italiana sembra non ordinato affatto.
  const entries = Object.entries(cat).sort((a, b) => cText(a[0], 'label', a[1].label)
    .localeCompare(cText(b[0], 'label', b[1].label), lang));

  body.innerHTML = `
    ${sect(t('tab.sistema.cat.title'), `
      <p class="cat-intro">${escHtml(t('tab.sistema.cat.intro'))}</p>
      <div class="cat-grid">
        ${entries.map(([k, c]) => catCard(k, c, byKey[k], ints[k])).join('')}
        <div class="cat-slot">
          <span class="cat-slot-title">${escHtml(t('tab.sistema.cat.add'))}</span>
          <span class="cat-slot-hint">${escHtml(t('tab.sistema.cat.sdk'))}</span>
        </div>
      </div>`)}

    ${sect(t('tab.sistema.shared_svc.title'), `
      <p class="settings-note">${escHtml(t('tab.sistema.shared_svc.note'))}</p>
      <div id="shared-list">${spinner()}</div>`)}`;

  // I due connettori `ai` non sono qui: hanno una sezione loro. Il filtro è
  // passato esplicitamente e non dedotto dalla sezione corrente, così la
  // funzione resta utilizzabile da entrambe senza sapere chi la chiama.
  await renderSharedConnectors(body.querySelector('#shared-list'), c => c.category !== 'ai');
}

// ── 1d. Modelli ──────────────────────────────────────────────────────────────
// Il design chiede una tabella RUOLO / MODELLO / HARNESS / STATO con sei righe
// (assistente conversazionale, distillazione, embedding, trascrizione vocale,
// agente di coding, riflessione lunga). Qui ne compaiono quattro e senza la
// colonna HARNESS, e il motivo è che le altre non esistono in questo impianto:
//
//  · HARNESS non è esposto da nessun endpoint. mem0-api parla a un URL
//    compatibile OpenAI e non sa — né può sapere — se dietro c'è llama.cpp,
//    vLLM o un servizio remoto. Una colonna riempita a mano sarebbe la prima
//    cosa a diventare falsa, e in una pagina di impostazioni una riga falsa è
//    peggio di una riga mancante.
//  · trascrizione vocale, agente di coding e riflessione lunga non hanno un
//    connettore: la trascrizione passa da pocket-tts-proxy configurato in
//    compose, le altre due semplicemente non sono ruoli di questo backend.
//
// I quattro ruoli mostrati sono invece campi VERI del connettore `llm` e del
// connettore `embeddings`, letti dal registro.
const MODEL_ROLES = [
  { role: 'chat',     service: 'llm',        field: 'model' },
  { role: 'distill',  service: 'llm',        field: 'distill_model' },
  { role: 'autotag',  service: 'llm',        field: 'autotag_model' },
  { role: 'embed',    service: 'embeddings', field: 'model' },
];

async function renderModelli(body) {
  await getCatalog();
  // Il GET maschera i segreti ma restituisce gli altri campi in chiaro: è la
  // stessa chiamata che alimenta i form qui sotto, quindi una sola per servizio.
  const cfg = {};
  for (const key of ['llm', 'embeddings']) {
    try { cfg[key] = (await api(`/v1/services/${encodeURIComponent(key)}`)).config || {}; }
    catch { cfg[key] = null; }
  }

  const rows = MODEL_ROLES.map(r => {
    const c = cfg[r.service];
    const value = c ? c[r.field] : null;
    // Distinguere i tre casi conta: un ruolo VUOTO nel registro non è un ruolo
    // spento — quasi tutta questa installazione prende il modello dalle
    // variabili d'ambiente di compose, e dire "non configurato" sarebbe falso.
    const origin = c === null ? 'unknown' : value ? 'set' : 'env';
    const chip = origin === 'set' ? 'set-chip--ok' : origin === 'env' ? 'set-chip--beta' : 'set-chip--warn';
    // La distillazione ripiega sul modello di chat quando il campo è vuoto: è
    // il comportamento del backend, e senza dirlo la riga sembrerebbe inattiva.
    const fallback = r.role === 'distill' || r.role === 'autotag';
    return `<tr>
      <td>${escHtml(t(`tab.sistema.role.${r.role}`))}</td>
      <td class="mono mono--model">${escHtml(value || (origin === 'env'
        ? t(fallback ? 'tab.sistema.model.inherited' : 'tab.sistema.model.from_env')
        : '—'))}</td>
      <td class="mono settings-dim">${escHtml(r.service)}.${escHtml(r.field)}</td>
      <td><span class="set-chip ${escHtml(chip)}">${escHtml(t(`tab.sistema.model.state_${origin}`))}</span></td>
    </tr>`;
  }).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.models.roles_title'), `
      <div class="set-scroll"><table class="set-table">
        <tr><th>${escHtml(t('tab.sistema.models.col_role'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_model'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_field'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_state'))}</th></tr>
        ${rows}
      </table></div>
      <div class="settings-note">${escHtml(t('tab.sistema.models.note'))}</div>`)}

    ${sect(t('tab.sistema.models.context_title'), `<div id="context-limits-box" class="settings-inline"></div>`)}

    ${sect(t('tab.sistema.models.config_title'), `<div id="shared-list">${spinner()}</div>`)}`;

  renderContextLimits(body.querySelector('#context-limits-box'));
  await renderSharedConnectors(body.querySelector('#shared-list'), c => c.category === 'ai');
}

// Finestra di contesto della chat (brain-assist, SPEC §34): tetto per i modelli
// locali e per quelli cloud, margine di sicurezza, soglia di condensazione.
// Come i limiti dell'estrazione: il web prima, campo vuoto = ambiente/default
// (mostrato come placeholder). La validazione vera sta nel server.
const CONTEXT_FIELDS = [
  ['max_tokens', 'max_local'], ['max_tokens_cloud', 'max_cloud'],
  ['margin_pct', 'margin_local'], ['margin_cloud_pct', 'margin_cloud'],
  ['condense_at_pct', 'condense_at'],
];

async function renderContextLimits(host) {
  if (!host) return;
  let cfg = { defaults: {}, limits: {} };
  try { cfg = await api('/v1/settings/context'); } catch { /* default sotto */ }
  const defaults = cfg.defaults || {};
  const limits = cfg.limits || {};
  host.innerHTML = CONTEXT_FIELDS.map(([key, label]) => {
    const [lo, hi] = limits[key] || [0, 1000000];
    return `<label class="settings-field">
      <span>${escHtml(t(`tab.sistema.models.ctx_${label}`))}</span>
      <input id="ctx-${escHtml(key)}" type="number" inputmode="numeric" min="${escHtml(String(lo))}" max="${escHtml(String(hi))}" size="9"
             placeholder="${escHtml(String(defaults[key] ?? ''))}"
             value="${cfg[key] == null ? '' : escHtml(String(cfg[key]))}">
    </label>`;
  }).join('') + `
    <button id="context-limits-save" class="sb-btn" type="button">${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.models.ctx_note'))}</div>`;
  host.querySelector('#context-limits-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const body = {};
    for (const [key] of CONTEXT_FIELDS) {
      const raw = host.querySelector(`#ctx-${key}`)?.value?.trim() || '';
      body[key] = raw === '' ? null : Number(raw);
    }
    btn.disabled = true;
    try {
      await api('/v1/settings/context', { method: 'PATCH', body });
      toast(t('tab.sistema.models.ctx_saved'));
    } catch (e) {
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}

// ── 2a. Server and tools integrations ────────────────────────────────────────
function integrationRowsHtml(items) {
  return items.map(it => {
    const noteHtml = it.note
      ? '<div class="settings-note settings-tight settings-dim">' + escHtml(it.note) + '</div>'
      : '';
    const envHtml = it.configure_at?.route === 'server.env'
      ? '<div class="settings-note settings-dim">' + escHtml(t('tab.sistema.int.server_env')) + '</div>'
      : '';
    return `<div class="svc" data-int="${escHtml(it.id)}">
      <div class="svc-head">
        <span>${escHtml(it.name)}</span>
        <span style="margin-left:auto;font-size:var(--f-xs)"><span class="set-chip ${escHtml(integrationChipClass(it.state))}">${escHtml(t(integrationStateKey(it.state)))}</span></span>
      </div>
      <div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>
      ${noteHtml}${envHtml}</div>`;
  }).join('');
}

async function renderIntegrationExtras(container, target) {
  if (!container) return;
  const intData = await getIntegrations(target);
  if (!intData) return;

  const items = Array.isArray(intData.items) ? intData.items : [];
  const github = items.filter(it => it.id === 'github_app' || it.id === 'github_connect' || it.id.startsWith('forge:'));
  const tools = items.filter(it => it.kind === 'tool_server');
  const addons = items.filter(it => it.kind === 'addon');

  if (!github.length && !tools.length && !addons.length) return;

  const renderGroup = (title, items) => {
    if (!items.length) return '';
    return sect(title, integrationRowsHtml(items));
  };

  let html = '';
  html += renderGroup(t('tab.sistema.int.github_title'), github);
  html += renderGroup(t('tab.sistema.int.tools_title'), tools);
  html += renderGroup(t('tab.sistema.int.addons_title'), addons);

  container.innerHTML = html;
}

// ── 2b. I miei collegamenti (self-service, visibile a chiunque) ──────────────
async function renderCollegamenti(body) {
  const who = await getMe();
  // Chi amministra può agire per conto di chiunque, quindi la sezione segue il
  // selettore utente in alto: su un'installazione di casa, senza autenticazione
  // davanti, l'attore sarebbe sempre l'utente primario e la pagina mostrerebbe
  // sempre gli stessi collegamenti. Chi non amministra resta vincolato a sé.
  const target = who.user_id;   // never another person: «Configura come» is the only way (Gestisci utenti)
  const label = target === who.user_id ? (who.display_name || who.user_id) : target;
  body.innerHTML = `
    ${sect(t('tab.sistema.links.title', { user: label }), `
      <p class="settings-note">${escHtml(t('tab.sistema.links.note'))}</p>
      <div id="my-connectors">${spinner()}</div>`)}
    ${who.is_admin ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.links.shared_note'))}</div>`}
    <div id="code-forges"></div>
    <div id="github-app"></div>
    <div id="int-extra"></div>
    ${target === who.user_id ? sect(t('tab.gestisci.my_audit_title'), '<div id="my-audit"></div>') : ''}`;
  // «Connetti GitHub» (SPEC §89): everyone's, first — Chat, Lavoro and ERI Code use it
  if (target === who.user_id) {
    body.insertAdjacentHTML('afterbegin', '<div id="github-connect"></div><div id="google-connect" data-int="google"></div>');
    await renderGithubConnect(body.querySelector('#github-connect'));
    // «Connect Google» (SPEC §310): her OWN Google accounts, not the admin's view of anybody's
    await renderGoogleConnect(body.querySelector('#google-connect'), who);
    // «Mail» (SPEC §311): her OWN mailboxes, guided; replaces the raw e-mail form below for her
    body.querySelector('#google-connect').insertAdjacentHTML('afterend', '<div id="mail-connect" data-int="email"></div>');
    await renderMailConnect(body.querySelector('#mail-connect'), who);
  }
  await renderConnectorForms(target, body.querySelector('#my-connectors'));
  if (target === who.user_id) await renderAudit(body.querySelector('#my-audit'), who.user_id);
  // ERI Code: GitHub / Forgejo tokens (only their own). The API models have
  // their own section, «I miei modelli» (SPEC §73).
  if (target === who.user_id) await renderCodeForges(body.querySelector('#code-forges'));
  // «Collega GitHub»: the install's GitHub App for ERI Code (SPEC §88), administrators
  if (target === who.user_id && who.is_admin) await renderGithubApp(body.querySelector('#github-app'));
  await renderIntegrationExtras(body.querySelector('#int-extra'), target);
}

// ── 3. Utenti (amministrazione) ──────────────────────────────────────────────
async function renderUtenti(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.users.title'), `
      <div id="users-admin-list">${spinner()}</div>
      <div class="set-form-row">
        <input class="search-input set-w-id" id="nu-id" type="text" placeholder="user_id"
               aria-label="user_id">
        <input class="search-input set-w-name" id="nu-name" type="text"
               placeholder="${escHtml(t('tab.sistema.users.display_name'))}"
               aria-label="${escHtml(t('tab.sistema.users.display_name'))}">
        <select class="search-input set-w-kind" id="nu-kind"
                aria-label="${escHtml(t('tab.sistema.users.kind_aria'))}">
          <option value="human">${escHtml(t('user.kind.human'))}</option>
          <option value="shared">${escHtml(t('user.kind.shared'))}</option>
          <option value="agent">${escHtml(t('user.kind.agent'))}</option>
        </select>
        <input class="search-input set-w-mail" id="nu-email" type="text"
               placeholder="${escHtml(t('tab.sistema.users.oidc_email'))}"
               aria-label="${escHtml(t('tab.sistema.users.oidc_email'))}">
        <label class="set-inline-label">
          <input type="checkbox" id="nu-admin"> ${escHtml(t('tab.sistema.users.admin'))}
        </label>
        <button class="btn btn-primary btn-sm" data-action="create-user">${escHtml(t('tab.sistema.users.create'))}</button>
      </div>
      <div class="settings-note">${escHtml(t('tab.sistema.users.note'))}</div>`)}

    ${sect(t('tab.sistema.other_links.title'), `
      <div class="set-form-row set-form-row--top">
        <label class="settings-dim" for="svc-user">${escHtml(t('tab.sistema.col.user'))}</label>
        <select class="search-input set-w-user" id="svc-user"></select>
      </div>
      <div id="svc-list">${spinner()}</div>`)}

    <div class="settings-note">${escHtml(t('tab.sistema.shared_svc.moved'))}</div>`;

  await loadUsersAdmin();
  await initServiceEditor();
}

// `filter` sceglie QUALI connettori condivisi disegnare: la sezione Modelli
// vuole i due di categoria `ai`, la sezione Connettori tutti gli altri. Il
// default disegna tutto, così la funzione resta corretta anche se un giorno
// esiste un terzo posto che li vuole insieme.
let sharedFilter = () => true;

async function renderSharedConnectors(container, filter = () => true) {
  if (!container) return;
  sharedFilter = filter;
  container.innerHTML = spinner();
  const out = [];
  for (const [key, c] of connectorsByScope('shared').filter(([, c2]) => filter(c2))) {
    let st = { config: {}, missing: [] };
    try { st = await api(`/v1/services/${encodeURIComponent(key)}`); } catch {}
    const routing = c.routing || {};
    out.push(connectorCard(key, c, { ...st,
        configured: sharedConfigured(st.config) }) +
      (routing.label ? `<div class="settings-note" style="margin:-6px 0 var(--s-3) var(--s-3)">
         <b>${escHtml(t('tab.sistema.conn.routing'))}</b> ${escHtml(t(`connector.${key}.routing.label`, null, routing.label))}${
           routing.help ? ' — ' + escHtml(t(`connector.${key}.routing.help`, null, routing.help)) : ''}
         ${routing.env ? `<br>${escHtml(t('tab.sistema.conn.routing_env', { env: routing.env }))}` : ''}
       </div>` : ''));
  }
  container.innerHTML = out.join('');
}

async function initServiceEditor() {
  const sel = root?.querySelector('#svc-user');
  if (!sel) return;
  // Non ci si appoggia a state.users: se il registro non è ancora stato caricato
  // quella lista è vuota, il selettore resta senza valore e la lista gira a vuoto.
  let users = [];
  try {
    users = (await api('/v1/users/?active=true')).results || [];
  } catch {
    users = state.users || [];
  }
  // Another person's modules are reached only through «Configura come» (recorded session).
  const selfId = (await getMe()).user_id;
  // the person herself and the assistant agents (not people: nobody to configure as)
  users = users.filter(u => u.user_id === selfId || u.kind === 'agent');
  const list = root?.querySelector('#svc-list');
  if (!users.length) {
    sel.innerHTML = `<option value="">${escHtml(t('tab.sistema.users.none'))}</option>`;
    if (list) list.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.users.registry_down'))}</div>`;
    return;
  }
  sel.innerHTML = users.map(u =>
    `<option value="${escHtml(u.user_id)}">${escHtml(u.user_id)} — ${escHtml(u.display_name)}</option>`).join('');
  const self = (await getMe()).user_id;
  sel.value = users.some(u => u.user_id === self) ? self : users[0].user_id;   // opens on the signed-in person
  sel.addEventListener('change', () => renderConnectorForms(sel.value, list));
  await renderConnectorForms(sel.value, list);
}

// ── 3b. Visibilità — chi vede chi ────────────────────────────────────────────
// Il modello è una sola tabella di grant espliciti, con due modi:
//   member → il soggetto entra in un gruppo condiviso (alice → family): è così
//            che due persone si "uniscono sotto famiglia".
//   reader → il soggetto può leggere i dati dell'oggetto (alice → assistant): è
//            così che un assistente AI, che ha memorie e persona proprie, è
//            visibile a una persona e non a un'altra. Con la sola appartenenza
//            ai gruppi non era esprimibile: chi stava in family vedeva tutto
//            ciò che stava in family, punto.
// L'isolamento è il default: senza grant nessuno vede nessun altro.
//
// CONVIVENZA COL PULSANTE «gruppi» DELLA SEZIONE UTENTI.
// Sono due viste sulla stessa riga di tabella, non due archivi da tenere in
// sincronia. Quel pulsante fa PATCH /v1/users/{uid} {memberships:[…]} e il
// registro riscrive esattamente i grant `member` di quell'utente (verificato:
// assistant ha memberships ['family'] e uno e un solo grant assistant→family/member).
// Differenze pratiche, ed è il motivo per cui entrambe restano:
//   · «gruppi» sostituisce l'insieme in un colpo solo, comodo per un utente nuovo;
//   · qui si aggiunge o si revoca un grant per volta, e si vedono i `reader`,
//     che quel pulsante non sa nemmeno rappresentare.
// Nessuna delle due tiene stato locale: dopo ogni azione si rilegge dal server,
// quindi non possono divergere sullo schermo.
//
// Nota sul POST: è un upsert. Ri-concedere un grant già esistente non fallisce,
// ma ne riscrive `granted_by` con `api:<attore>`. Per questo la UI non propone
// mai un oggetto già concesso: non serve a nulla e cancella la provenienza.

// I tre `kind` sono identificatori dell'API: la traduzione vive sotto user.kind.*
// (docs/i18n.md §3), non in una mappa parallela qui.
const VIS_ICON = { human: '👤', shared: '⚭', agent: '🤖' };

// `granted_by` è l'unico indizio su *perché* un permesso esiste: distinguere una
// riga nata dalla migrazione iniziale da una concessa a mano evita di revocare
// per sbaglio qualcosa che il sistema si aspetta di trovare.
function grantOrigin(g) {
  const by = String(g.granted_by || '');
  // Una frase intera per caso, non frammenti concatenati: l'ordine delle parole
  // non è universale (docs/i18n.md §3).
  const when = g.created_at ? fmtDt(g.created_at) : '';
  if (by.startsWith('migration:'))
    return t('tab.sistema.grant.origin_migration', { source: by.slice(10) });
  if (by.startsWith('api:'))
    return when ? t('tab.sistema.grant.origin_api_when', { actor: by.slice(4), when })
                : t('tab.sistema.grant.origin_api', { actor: by.slice(4) });
  // `origin_generic` e non `origin_other`: `_other` è una categoria plurale CLDR
  // riservata, e il linter leggerebbe la chiave come forma plurale di `origin`
  // pretendendo le altre forme. Il linter lo ha segnalato prima del commit.
  if (!by) return t('tab.sistema.grant.origin_unknown');
  return when ? t('tab.sistema.grant.origin_generic_when', { origin: by, when })
              : t('tab.sistema.grant.origin_generic', { origin: by });
}

async function loadVisibilita() {
  const users = ((await api('/v1/users/')).results || []).filter(u => u.active);
  // Una chiamata per utente: sono unità, non migliaia, e ognuna porta con sé
  // gli `scopes` già calcolati dal server — che è il dato che conta davvero.
  const payloads = await Promise.all(users.map(u =>
    api(`/v1/users/${encodeURIComponent(u.user_id)}/grants`).catch(e => ({ error: e.message }))));
  const by = {};
  users.forEach((u, i) => { by[u.user_id] = payloads[i] || {}; });
  return { users, by };
}

const outgoing = (p, mode) => (p?.grants || []).filter(g => g.direction === 'outgoing' && g.mode === mode);
const incoming = (p, mode) => (p?.grants || []).filter(g => g.direction === 'incoming' && g.mode === mode);

async function renderVisibilita(body) {
  const { users, by } = await loadVisibilita();
  const byId = Object.fromEntries(users.map(u => [u.user_id, u]));
  // Colonne ordinate persone → gruppi → assistenti: le colonne degli assistenti
  // stanno in fondo, tutte vicine, perché è lì che si guarda per la domanda
  // «questo agente chi lo vede?».
  const ord = { human: 0, shared: 1, agent: 2 };
  const cols = [...users].sort((a, b) => (ord[a.kind] ?? 9) - (ord[b.kind] ?? 9)
    || a.user_id.localeCompare(b.user_id));
  const rows = cols.filter(u => u.kind !== 'shared');

  body.innerHTML = `
    ${sect(t('tab.sistema.vis.matrix_title'), visMatrix(rows, cols, by) + `
      <div class="settings-note">${escHtml(t('tab.sistema.vis.matrix_legend'))}</div>`)}

    ${visCards(rows, cols, by, byId)}

    ${sect(t('tab.sistema.vis.groups_title'), cols.filter(u => u.kind === 'shared')
      .map(g => visGroupCard(g, by[g.user_id])).join('') ||
      `<div class="settings-note">${escHtml(t('tab.sistema.vis.no_groups'))}</div>`)}

    <div class="settings-note">${escHtml(t('tab.sistema.vis.isolation_note'))}</div>`;
}

function visMatrix(rows, cols, by) {
  if (!rows.length) return `<div class="empty">${escHtml(t('tab.sistema.vis.no_subjects'))}</div>`;
  const cell = (subj, obj) => {
    if (subj === obj) return `<td class="num vis-self" title="${escHtml(t('tab.sistema.vis.self'))}">·</td>`;
    const p = by[subj] || {};
    const g = (p.grants || []).find(x => x.direction === 'outgoing' && x.object === obj);
    if (g) {
      const isM = g.mode === 'member';
      return `<td class="num ${isM ? 'vis-m' : 'vis-r'}"
        title="${escHtml(t('tab.sistema.vis.cell_title', { subject: subj, object: obj,
          mode: t(isM ? 'tab.sistema.vis.member' : 'tab.sistema.vis.reader'),
          origin: grantOrigin(g) }))}"
        >${isM ? '⚭' : '👁'}</td>`;
    }
    // Nessun grant diretto ma lo scope c'è comunque: derivato, non revocabile qui.
    if ((p.scopes || []).includes(obj))
      return `<td class="num vis-ind" title="${escHtml(t('tab.sistema.vis.derived'))}">◦</td>`;
    return '<td class="num vis-no">—</td>';
  };
  return `<div class="set-scroll"><table class="set-table vis-matrix">
    <tr><th>${escHtml(t('tab.sistema.vis.col_subject'))}</th>${cols.map(c =>
      `<th class="num${c.kind === 'agent' ? ' vis-th-agent' : ''}">${escHtml(VIS_ICON[c.kind] || '')} ${escHtml(c.user_id)}</th>`).join('')}
      <th class="num">${escHtml(t('tab.sistema.vis.col_scope'))}</th></tr>
    ${rows.map(r => `<tr>
      <td>${escHtml(VIS_ICON[r.kind] || '')} ${escHtml(r.user_id)}</td>
      ${cols.map(c => cell(r.user_id, c.user_id)).join('')}
      <td class="num"><b>${n((by[r.user_id]?.scopes || []).length)}</b></td></tr>`).join('')}
  </table></div>`;
}

// Una scheda per soggetto: le tre domande («in quali gruppi sono», «quali
// assistenti leggo», «chi legge me») più l'insieme di scope risultante, che è
// l'unica verifica che conti — se dopo una concessione lo scope non compare lì,
// la concessione non ha avuto l'effetto voluto.
function visCards(rows, cols, by, byId) {
  return rows.map(u => {
    const p = by[u.user_id] || {};
    if (p.error) return sect(`${VIS_ICON[u.kind] || ''} ${u.user_id}`,
      `<div class="settings-err">${escHtml(t('tab.sistema.vis.grants_unreadable', { message: p.error }))}</div>`);

    const memb = outgoing(p, 'member');
    const read = outgoing(p, 'reader');
    const inR  = incoming(p, 'reader');

    // Opzioni legali soltanto: `member` vale unicamente verso un utente
    // kind='shared', e un grant verso sé stessi il server lo rifiuta con 422.
    const freeGroups = cols.filter(c => c.kind === 'shared'
      && c.user_id !== u.user_id && !memb.some(g => g.object === c.user_id));
    // Per `reader` si escludono i gruppi: il server li accetterebbe, ma un
    // lettore di un gruppo è un modo ambiguo di dire "membro" e avremmo due
    // strade per la stessa cosa. Una intenzione, una azione.
    const freeRead = cols.filter(c => c.kind !== 'shared'
      && c.user_id !== u.user_id && !read.some(g => g.object === c.user_id));

    const grantLine = (g, verbo) => `
      <div class="vis-grant">
        <span class="vis-obj">${escHtml(VIS_ICON[byId[g.object]?.kind] || '')} ${escHtml(g.object)}</span>
        <span class="vis-origin">${escHtml(grantOrigin(g))}</span>
        <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                data-subject="${escHtml(g.subject)}" data-object="${escHtml(g.object)}"
                data-mode="${escHtml(g.mode)}" data-what="${escHtml(verbo)}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
      </div>`;

    const adder = (mode, opts, label, hint) => opts.length ? `
      <div class="vis-add">
        <select class="search-input" data-grant-select="${escHtml(u.user_id)}-${mode}"
                aria-label="${escHtml(label)}">
          ${opts.map(o => `<option value="${escHtml(o.user_id)}">${escHtml(VIS_ICON[o.kind] || '')} ${escHtml(o.user_id)} — ${escHtml(o.display_name)}</option>`).join('')}
        </select>
        <button class="btn btn-primary btn-sm" data-action="grant-add"
                data-uid="${escHtml(u.user_id)}" data-mode="${mode}">${escHtml(label)}</button>
        <span class="settings-note" style="margin:0">${escHtml(hint)}</span>
      </div>` : `<div class="settings-note">${escHtml(t('tab.sistema.vis.nothing_to_add', { hint }))}</div>`;

    return sect(t('tab.sistema.vis.card_title', { icon: VIS_ICON[u.kind] || '', user: u.user_id,
        name: u.display_name, kind: t(`user.kind.${u.kind}`, null, u.kind) }), `
      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.scopes'))}</span>
        <span class="settings-val">${(p.scopes || []).map(sc =>
          `<i class="vis-chip${sc === u.user_id ? ' vis-chip-self' : ''}">${escHtml(sc)}</i>`).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.none'))}</span>`}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.member_of'))}</span>
        <span class="settings-val">${memb.map(g => grantLine(g, t('tab.sistema.vis.what_membership'))).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_group'))}</span>`}
          ${adder('member', freeGroups, t('tab.sistema.vis.add_to_group'),
            t('tab.sistema.vis.add_to_group_hint'))}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.can_read'))}</span>
        <span class="settings-val">${read.map(g => grantLine(g, t('tab.sistema.vis.what_reading'))).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_reading'))}</span>`}
          ${adder('reader', freeRead, t('tab.sistema.vis.grant_reading'),
            t('tab.sistema.vis.grant_reading_hint'))}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.who_reads', { user: u.user_id }))}</span>
        <span class="settings-val">${inR.map(g =>
          `<div class="vis-grant">
             <span class="vis-obj">${escHtml(VIS_ICON[byId[g.subject]?.kind] || '')} ${escHtml(g.subject)}</span>
             <span class="vis-origin">${escHtml(grantOrigin(g))}</span>
             <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                     data-subject="${escHtml(g.subject)}" data-object="${escHtml(g.object)}"
                     data-mode="reader" data-what="${escHtml(t('tab.sistema.vis.what_reading'))}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
           </div>`).join('') ||
          `<span class="settings-dim">${escHtml(t(memb.length
            ? 'tab.sistema.vis.nobody_reads_but_groups'
            : 'tab.sistema.vis.nobody_reads', { user: u.user_id }))}</span>`}</span></div>`);
  }).join('');
}

// I gruppi non ricevono comandi: un gruppo non "concede", lo si popola dal lato
// dei suoi membri. Qui si mostra solo chi ci sta dentro, con la revoca, così
// «togli Bob da famiglia» si può fare anche partendo dal gruppo.
function visGroupCard(g, p) {
  const membri = incoming(p, 'member');
  return `<div class="settings-row"><span class="settings-key">${escHtml(VIS_ICON.shared)} ${escHtml(g.user_id)}</span>
    <span class="settings-val">
      <div class="settings-note settings-tight">${escHtml(g.display_name)}</div>
      ${membri.map(x => `
        <div class="vis-grant">
          <span class="vis-obj">${escHtml(x.subject)}</span>
          <span class="vis-origin">${escHtml(grantOrigin(x))}</span>
          <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                  data-subject="${escHtml(x.subject)}" data-object="${escHtml(x.object)}"
                  data-mode="member" data-what="${escHtml(t('tab.sistema.vis.what_membership'))}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
        </div>`).join('') || `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_members'))}</span>`}
    </span></div>`;
}

async function addGrant(uid, mode) {
  const sel = root?.querySelector(`[data-grant-select="${CSS.escape(uid + '-' + mode)}"]`);
  const object = sel?.value;
  if (!object) { toast(t('tab.sistema.vis.no_recipient')); return; }
  try {
    await api(`/v1/users/${encodeURIComponent(uid)}/grants`, { body: { object, mode } });
    toast(t(mode === 'member' ? 'tab.sistema.vis.now_member' : 'tab.sistema.vis.now_reader',
            { subject: uid, object }));
    await renderSection();   // si rilegge dal server: mai fidarsi dello stato locale
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

async function revokeGrant(subject, object, mode, what) {
  // Conferma obbligatoria: una revoca fa sparire dei dati dalle ricerche di
  // qualcuno, ed è un effetto che non si nota finché non serve.
  if (!confirm(
      t('tab.sistema.vis.confirm_revoke', { what, object, subject }) + '\n' +
      t(mode === 'member' ? 'tab.sistema.vis.confirm_member_effect'
                          : 'tab.sistema.vis.confirm_reader_effect', { subject, object }) + '\n' +
      t('tab.sistema.vis.confirm_no_data_lost'))) return;
  try {
    await api(`/v1/users/${encodeURIComponent(subject)}/grants/${encodeURIComponent(object)}?mode=${encodeURIComponent(mode)}`,
      { method: 'DELETE' });
    toast(t('tab.sistema.vis.revoked', { subject, object }));
    await renderSection();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

// ── 4. Accessi ───────────────────────────────────────────────────────────────
async function renderAccessi(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.mcp.brain_title'), `
      ${row(escHtml(t('tab.sistema.mcp.public_url')), copyable(mcpPublicUrl('brain')))}
      ${row(escHtml(t('tab.sistema.mcp.lan_url')), copyable(mcpLanUrl(8767)))}
      ${row(escHtml(t('tab.sistema.mcp.auth')), 'header <b>Authorization: Bearer &lt;token&gt;</b>')}
      ${row('Claude Code', copyable(`claude mcp add -t http brain ${mcpPublicUrl('brain')} -H "Authorization: Bearer <token>"`))}`)}

    ${sect(t('tab.sistema.mcp.coding_title'), `
      ${row(escHtml(t('tab.sistema.mcp.public_url')), copyable(mcpPublicUrl('coding')))}
      ${row(escHtml(t('tab.sistema.mcp.lan_url')), copyable(mcpLanUrl(8768)))}
      ${row('Claude Code', copyable(`claude mcp add -t http coding ${mcpPublicUrl('coding')} -H "Authorization: Bearer <token>"`))}`)}

    ${sect(t('tab.sistema.mcp.tokens_title'), `
      <div id="mcp-token-new"></div>
      <div id="mcp-token-list">${spinner()}</div>
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3);align-items:center;flex-wrap:wrap">
        <input class="search-input" id="mcp-token-name" type="text" style="max-width:280px"
               placeholder="${escHtml(t('tab.sistema.mcp.client_name'))}">
        <select class="search-input" id="mcp-token-scope" style="max-width:180px"
                title="${escHtml(t('tab.sistema.mcp.scope_hint'))}">
          <option value="@me">${escHtml(t('tab.sistema.mcp.scope_me'))}</option>
        </select>
        <button class="btn btn-primary btn-sm" data-action="create-token">${escHtml(t('tab.sistema.mcp.generate'))}</button>
      </div>
      <div class="settings-note">
        ${escHtml(t('tab.sistema.mcp.token_note'))}<br>
        ${escHtml(t('tab.sistema.mcp.scope_note'))}
      </div>`)}`;

  await loadMcpTokens();
  await loadTokenScopes();
}

// ── 5. Automazioni ───────────────────────────────────────────────────────────
// La specifica vuole una griglia di card con un interruttore per automazione.
// L'interruttore c'è ed è disegnato come chiede il design, ma è DISABILITATO e
// sempre acceso, perché queste dieci voci sono job di cron dell'host: vivono in
// crontab e in compose, e mem0-api non ha (e non deve avere) un endpoint per
// spegnere un cron del sistema operativo. Un interruttore che si muove senza
// spegnere niente sarebbe una bugia in una pagina di impostazioni; uno disabilitato
// con un titolo che spiega dove si cambia davvero è la stessa informazione, vera.
const CRON_JOBS = ['ingest', 'backup', 'consolidation',
  'graph', 'code_graph', 'hygiene', 'digest', 'health', 'drill', 'sessions'];

function autoCard(job) {
  return `<div class="auto-card">
    <div class="auto-head">
      <span class="auto-name">${escHtml(t(`tab.sistema.cron.${job}`))}</span>
      <button class="sb-toggle" type="button" aria-pressed="true" disabled
              title="${escHtml(t('tab.sistema.cron.readonly'))}"
              aria-label="${escHtml(t('tab.sistema.cron.readonly'))}"><i></i></button>
    </div>
    <div class="auto-sched">${escHtml(t(`tab.sistema.cron.${job}_v`))}</div>
  </div>`;
}

// L'orario dell'ingest e' l'unica voce modificabile della pianificazione, ed e'
// modificabile perche' e' l'unica che tocca l'utente davvero: mentre l'ingest
// macina, la generazione del modello cala da 58 a 24 tok/s — le due si
// spartiscono la banda di memoria della GPU. Spostarlo di notte e' la
// differenza fra un ERI che risponde in 10 secondi e uno che ne prende 25.
// Le altre voci restano di sola lettura: stanno in cron di sistema, e mostrarle
// modificabili quando non lo sono sarebbe peggio che non mostrarle.
async function renderIngestHour(host) {
  if (!host) return;
  let cfg = { hour: '1' };
  try { cfg = await api('/v1/settings/ingest'); } catch { /* default sotto */ }
  host.innerHTML = `
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.ingest_hour'))}</span>
      <input id="ingest-hour" type="text" inputmode="numeric" size="8"
             value="${escHtml(String(cfg.hour ?? '1'))}">
    </label>
    <button id="ingest-hour-save" class="sb-btn" type="button">
      ${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.cron.ingest_hour_note'))}</div>`;
  host.querySelector('#ingest-hour-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const hour = host.querySelector('#ingest-hour')?.value?.trim() || '';
    btn.disabled = true;
    try {
      await api('/v1/settings/ingest', { method: 'PATCH', body: { hour } });
      toast(t('tab.sistema.cron.ingest_hour_saved'));
    } catch (e) {
      // Il messaggio del server dice *perche'* e' stato rifiutato (le ore
      // ammesse): mostrarlo invece di un generico "errore" evita il giro di
      // tentativi alla cieca. La validazione vera sta comunque nel server.
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}

// Limiti del job di estrazione dai documenti (brain-assist, SPEC §120):
// quanti documenti al massimo e quanti token per documento. Stessa regola
// delle altre impostazioni ERI, il web prima: un campo vuoto = "usa
// l'ambiente/il default" (mostrato come placeholder), non zero.
async function renderExtractLimits(host) {
  if (!host) return;
  let cfg = { max_docs: null, max_tokens_doc: null, defaults: { max_docs: 200, max_tokens_doc: 24000 } };
  try { cfg = await api('/v1/settings/extract'); } catch { /* default sotto */ }
  const defaults = cfg.defaults || { max_docs: 200, max_tokens_doc: 24000 };
  host.innerHTML = `
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.extract_max_docs'))}</span>
      <input id="extract-max-docs" type="number" inputmode="numeric" min="1" max="500" size="8"
             placeholder="${escHtml(String(defaults.max_docs))}"
             value="${cfg.max_docs == null ? '' : escHtml(String(cfg.max_docs))}">
    </label>
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.extract_max_tokens_doc'))}</span>
      <input id="extract-max-tokens-doc" type="number" inputmode="numeric" min="1000" max="100000" size="8"
             placeholder="${escHtml(String(defaults.max_tokens_doc))}"
             value="${cfg.max_tokens_doc == null ? '' : escHtml(String(cfg.max_tokens_doc))}">
    </label>
    <button id="extract-limits-save" class="sb-btn" type="button">
      ${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.cron.extract_note'))}</div>`;
  host.querySelector('#extract-limits-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const docsRaw = host.querySelector('#extract-max-docs')?.value?.trim() || '';
    const tokRaw = host.querySelector('#extract-max-tokens-doc')?.value?.trim() || '';
    btn.disabled = true;
    try {
      await api('/v1/settings/extract', {
        method: 'PATCH',
        body: { max_docs: docsRaw === '' ? null : Number(docsRaw),
                max_tokens_doc: tokRaw === '' ? null : Number(tokRaw) },
      });
      toast(t('tab.sistema.cron.extract_saved'));
    } catch (e) {
      // Come per l'orario dell'ingest: il messaggio del server dice il range
      // ammesso, la validazione vera resta lì.
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}

function renderAutomazioni(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.cron.title'), `
      <div class="auto-grid">${CRON_JOBS.map(autoCard).join('')}</div>
      <div id="ingest-hour-box" class="settings-inline"></div>
      <div class="settings-note">${escHtml(t('tab.sistema.cron.readonly'))}</div>
      <h4>${escHtml(t('tab.sistema.cron.extract_title'))}</h4>
      <div id="extract-limits-box" class="settings-inline"></div>`)}

    ${sect(t('tab.sistema.routing.title'), `
      ${row('Nextcloud', t('tab.sistema.routing.nextcloud'))}
      ${row('Paperless', t('tab.sistema.routing.paperless'))}
      ${row('AFFiNE', escHtml(t('tab.sistema.routing.affine')))}
      ${row('SiYuan', t('tab.sistema.routing.siyuan'))}
      ${row(escHtml(t('tab.sistema.routing.markdown_mirror')), '<span data-path="markdown_dir">…</span>')}
      <div class="settings-note">${escHtml(t('tab.sistema.routing.note'))}</div>`)}

    ${sect(t('tab.sistema.paths.title'), `
      ${row('Compose', '<span data-path="compose_dir">…</span>')}
      ${row(escHtml(t('tab.sistema.paths.services')), '<span data-path="install_dir">…</span>')}
      ${row(escHtml(t('tab.sistema.paths.env')), escHtml(t('tab.sistema.paths.env_v')))}
      <div class="settings-note">${escHtml(t('tab.sistema.paths.note'))}</div>`)}`;
  renderIngestHour(body.querySelector('#ingest-hour-box'));
  renderExtractLimits(body.querySelector('#extract-limits-box'));
  renderInstallPaths(body);
}

// I percorsi sull'host erano cablati su quelli dell'autore. Ora li dichiara
// l'impianto (BRAIN_INSTALL_DIR, BRAIN_COMPOSE_DIR, BRAIN_MARKDOWN_DIR su
// mem0-api) e GET /v1/system/paths li restituisce; vuoti = «non impostato».
async function renderInstallPaths(body) {
  let p = {};
  try { p = await api('/v1/system/paths'); } catch { /* resta «non impostato» */ }
  body.querySelectorAll('[data-path]').forEach(el => {
    const v = p?.[el.dataset.path] || '';
    el.outerHTML = v ? copyable(v)
      : `<span class="settings-dim">${escHtml(t('tab.sistema.paths.unset'))}</span>`;
  });
}

// SPEC §199: «Stile del modello locale», one menu for the chat and one for ERI Code.
function samplingMenus(sampling, prefs, select, option, t) {
  if (!sampling.profiles.length) return '';
  const menu = (ctx, field, current, labelKey) => {
    const def = sampling.defaults[ctx];
    const opts = sampling.profiles.map(p => option(p.id,
      p.id === def ? t('tab.sistema.chatprefs.sampling_default', { label: p.label }) : p.label,
      (current || def) === p.id)).join('');
    return select('chat-sampling-' + ctx, field, t(labelKey), opts);
  };
  return menu('chat', 'sampling_chat', prefs.samplingChat, 'tab.sistema.chatprefs.sampling_chat_label')
    + menu('code', 'sampling_code', prefs.samplingCode, 'tab.sistema.chatprefs.sampling_code_label')
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.sampling_note'))}</div>`;
}

// ── Chat preferences (SPEC §37.3): the same ones ERI Chat shows ─────────────
async function renderChatPrefs(body) {
  let prefs;
  try {
    prefs = normalizePrefs(await assist('/v1/app/chat/prefs'));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.chatprefs.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  // without the registry the two menus offer only the defaults
  let registry = null;
  try { registry = await assist('/v1/models/registry?use=chat'); } catch { /* menus: defaults only */ }
  // SPEC §199: the local model's sampling styles (chat / code); without them the menus are not shown
  let sampling = { profiles: [], defaults: {} };
  try { sampling = samplingChoices(await assist('/v1/app/chat/sampling')); } catch { /* no menus */ }
  // SPEC §126: where «Nuovo progetto» creates a project (only with a work space to choose)
  let spaceRows = [];
  // mem0-api: brain-assist has no /v1/spaces (the call always 404ed)
  try { spaceRows = (await api('/v1/spaces', { space: false })).spaces || []; } catch { /* no menu */ }
  // SPEC §152: the work projects a «Non va» report can become a ticket in
  const spaceProjects = await Promise.all(spaceRows
    .filter(sp => sp && sp.kind === 'work' && (sp.status || 'active') === 'active')
    .map(async sp => ({ space: sp, projects: await workProjects(sp.id).catch(() => []) })));

  const check = (field, label, on) => `
    <div class="settings-row settings-row--center"><label class="set-inline-label">
      <input type="checkbox" data-pref="${escHtml(field)}"${on ? ' checked' : ''}> ${escHtml(label)}
    </label></div>`;
  const option = (value, label, selected, disabled = false) =>
    `<option value="${escHtml(value)}"${selected ? ' selected' : ''}${disabled ? ' disabled' : ''}>${escHtml(label)}</option>`;
  const levelOpts = option('', t('tab.sistema.chatprefs.reasoning_level_default'), !prefs.reasoningLevel)
    + levelChoices(registry, prefs.defaultModel).map(l => option(l, l, prefs.reasoningLevel === l)).join('');
  // SPEC §197: the default model with its coloured tag (the same menu as the chat's); the hidden field carries the value
  const modelMenu = menuHtml({
    attr: 'pref-model', inputPref: 'default_model', current: prefs.defaultModel || '', down: true,
    label: t('tab.sistema.chatprefs.default_model_label'), t, escHtml,
    options: modelChoices(registry).map(m => {
      const label = m.label === null ? t('tab.sistema.chatprefs.default_model_auto') : m.label;
      return { key: m.id, location: m.location || null, available: m.available,
        label: m.available ? label : t('tab.sistema.chatprefs.unavailable_model', { label }) };
    }),
  });
  const spaceOpts = projectsSpaceChoices(spaceRows).map(c => option(c.id,
    c.id === '' ? t('tab.sistema.chatprefs.projects_space_auto')
      : c.id === 'personal' ? t('tab.sistema.chatprefs.projects_space_personal') : c.label,
    prefs.projectsSpace === c.id)).join('');
  const fbChoices = feedbackProjectChoices(spaceProjects);
  const fbOpts = fbChoices.length > 1 || prefs.feedbackProject
    ? fbChoices.map(c => option(c.id, c.id === '' ? t('tab.sistema.chatprefs.feedback_project_none') : c.label,
      prefs.feedbackProject === c.id)).join('') : '';
  const checks = check('show_thinking', t('tab.sistema.chatprefs.thinking_label'), prefs.showThinking)
    + check('ironic_tone', t('tab.sistema.chatprefs.ironic_label'), prefs.ironicTone)
    + check('reasoning_default', t('tab.sistema.chatprefs.reasoning_default_label'), prefs.reasoningDefault)
    // SPEC §131: «Modalità Lavoro» at start, for a device with no choice of its
    // own yet — only for a person with a work space
    + (hasWorkSpaces() ? check('work_mode', t('tab.sistema.chatprefs.work_mode_label'), prefs.workMode)
      + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.work_mode_note'))}</div>` : '');
  const select = (id, field, label, opts) => `
    <div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="${escHtml(id)}">${escHtml(label)}</label>
      <select id="${escHtml(id)}" data-pref="${escHtml(field)}" class="search-input set-select">` + opts + `</select>
    </div>`;
  const inner = `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.intro'))}</div>` + checks
    + select('chat-level', 'reasoning_level', t('tab.sistema.chatprefs.reasoning_level_label'), levelOpts)
    + select('chat-animations', 'animations', t('tab.sistema.chatprefs.animations_label'),
      ['playful', 'calm', 'off'].map(v => option(v, t(`tab.sistema.chatprefs.animations_${v}`), prefs.animations === v)).join(''))
    + '<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">'
      + escHtml(t('tab.sistema.chatprefs.default_model_label')) + '</span>' + modelMenu + '</div>'
    + samplingMenus(sampling, prefs, select, option, t)
    + (spaceOpts ? select('chat-projects-space', 'projects_space', t('tab.sistema.chatprefs.projects_space_label'), spaceOpts) : '')
    + (fbOpts ? select('chat-feedback-project', 'feedback_project', t('tab.sistema.chatprefs.feedback_project_label'), fbOpts)
      + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.feedback_project_note'))}</div>` : '')
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.note'))}</div>`;
  body.innerHTML = sect(t('tab.sistema.chatprefs.title'), inner) + '<div data-self-review></div>';
  // SPEC §168: the weekly review, next to the «Non va» project it writes to
  renderSelfReview(body.querySelector('[data-self-review]'), sect);

  body.querySelectorAll('[data-pref]').forEach(el => el.addEventListener('change', async () => {
    const field = el.dataset.pref;
    const value = el.type === 'checkbox' ? el.checked : el.value;
    try {
      await assist('/v1/app/chat/prefs', { method: 'PUT', body: prefsPatch(field, value) });
      toast(t('tab.sistema.chatprefs.saved'));
    } catch (e) {
      toast(errMessage(e));
    }
    renderChatPrefs(body);          // the server's view, also after a failure
  }));
}

// ── 6. Aspetto ───────────────────────────────────────────────────────────────
// Tema, accento, densità, tipografia e lingua. Cinque preferenze personali: è
// l'unica sezione, con «I miei collegamenti», che non amministra l'impianto, ed
// è per questo che sta dopo il separatore e la vede anche chi non è
// amministratore.
//
// LA PERSISTENZA NON È QUI. Sta in js/theme-boot.js, che è uno script classico
// bloccante in <head> e quindi l'unico posto in cui una preferenza può essere
// applicata PRIMA del primo paint. Questa sezione è solo l'interfaccia: legge
// `window.sbAppearance.get()` e chiama `.set()`. Le formule della densità, i
// valori dei quattro accenti e i due stack tipografici stanno lì, in una sola
// copia. Il perché è scritto per esteso in cima a quel file; la versione corta è
// che `--fs`, `--pad` e `--gap` cambiano le METRICHE, e applicarle da qui — cioè
// dopo il caricamento di app.js, delle traduzioni e della scheda — vorrebbe dire
// impaginare la pagina due volte a ogni apertura, con un salto visibile.
//
// Il TEMA invece non lo scrive nemmeno: delega al commutatore della sidebar.
// Vedi setTheme().
function renderAspetto(body) {
  const app = window.sbAppearance;
  if (!app) {
    // Succede solo se theme-boot.js non è stato caricato (browser con una copia
    // vecchia in cache, o il file non servito). Meglio dirlo che mostrare
    // controlli che non fanno nulla.
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.asp.unavailable'))}</div>`;
    return;
  }
  const pref = app.get();
  const theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  const m = app.metrics(pref.density);

  const chip = (action, value, on, label, extra = '') =>
    `<button class="asp-chip ${escHtml(extra)}" type="button" data-action="${escHtml(action)}"
             data-value="${escHtml(value)}" aria-pressed="${on ? 'true' : 'false'}">${label}</button>`;

  const accentChips = Object.keys(app.ACCENTS).map(name => chip(
    'asp-accent', name, name === pref.accent,
    `<span class="asp-swatch" style="background:${escHtml(app.ACCENTS[name])}" aria-hidden="true"></span>`
    + escHtml(t(`tab.sistema.asp.accent.${name}`)))).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.asp.title'), `
      <div class="asp-group" role="group" aria-labelledby="asp-l-theme">
        <div class="asp-label" id="asp-l-theme">${escHtml(t('tab.sistema.asp.theme'))}</div>
        <div class="asp-chips">
          ${chip('asp-theme', 'dark', theme === 'dark', escHtml(t('app.theme_dark')))}
          ${chip('asp-theme', 'light', theme === 'light', escHtml(t('app.theme_light')))}
        </div>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.theme_note'))}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-accent">
        <div class="asp-label" id="asp-l-accent">${escHtml(t('tab.sistema.asp.accent_label'))}</div>
        <div class="asp-chips">${accentChips}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-density">
        <div class="asp-label" id="asp-l-density">${escHtml(t('tab.sistema.asp.density'))}</div>
        <div class="asp-slider">
          <input class="asp-range" type="range" id="asp-density" min="1" max="10" step="1"
                 value="${escHtml(String(pref.density))}"
                 aria-labelledby="asp-l-density" aria-describedby="asp-density-out">
          <output class="asp-out" id="asp-density-out" for="asp-density">${escHtml(String(pref.density))}</output>
        </div>
        <div class="asp-scale" aria-hidden="true">
          <span>${escHtml(t('tab.sistema.asp.roomy'))}</span>
          <span>${escHtml(t('tab.sistema.asp.dense'))}</span>
        </div>
        <div class="asp-metrics" id="asp-metrics">${escHtml(
          t('tab.sistema.asp.metrics', { fs: m.fs, pad: m.pad, gap: m.gap }))}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-font">
        <div class="asp-label" id="asp-l-font">${escHtml(t('tab.sistema.asp.font'))}</div>
        <div class="asp-chips">
          ${chip('asp-font', 'mixed', pref.font === 'mixed', escHtml(t('tab.sistema.asp.font_mixed')), 'asp-chip--mixed')}
          ${chip('asp-font', 'mono', pref.font === 'mono', escHtml(t('tab.sistema.asp.font_mono')), 'asp-chip--mono')}
        </div>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.font_note'))}</div>
      </div>

      <div class="asp-group">
        <div class="asp-label" id="asp-l-lang">${escHtml(t('lang.label'))}</div>
        <div class="asp-lang" id="asp-lang"></div>
      </div>

      <div class="asp-group">
        <button class="btn btn-sm" data-action="asp-reset">${escHtml(t('tab.sistema.asp.reset'))}</button>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.reset_note'))}</div>
      </div>`)}`;

  // Il selettore di lingua è lo STESSO della sidebar (js/i18n.js): monta un
  // <select> che ricarica la pagina al cambio. Riscriverne uno qui vorrebbe dire
  // due punti in cui si sceglie la lingua con due comportamenti da mantenere
  // allineati.
  mountLanguagePicker(root?.querySelector('#asp-lang'));
}

// Il tema non si applica qui: si delega al commutatore della sidebar, che è già
// l'unico posto che sa scriverlo (app.js: applyTheme + renderThemeToggle, chiave
// `sb-theme`). Copiare quelle tre righe qui darebbe due sorgenti dello stesso
// stato, e il sintomo sarebbe sottile — il tema cambierebbe ma l'etichetta del
// bottone in sidebar resterebbe quella vecchia, perché renderThemeToggle() non è
// esportata. Un clic sintetico sul bottone vero è coerente per costruzione.
//
// Il ripiego serve al caso in cui quel bottone non esista (index.html è
// condiviso e potrebbe cambiare): meglio un tema che si applica senza aggiornare
// una etichetta che non c'è, che un controllo inerte.
function setTheme(next) {
  const cur = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  if (cur === next) return;
  const toggle = document.getElementById('theme-toggle');
  if (toggle) { toggle.click(); return; }
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('sb-theme', next); } catch { /* vedi theme-boot */ }
  const meta = document.querySelector('meta[name="theme-color"]');
  // Il valore non è ricopiato: si legge --bg-2 DOPO aver cambiato data-theme,
  // così resta allineato ai token anche se un giorno il fondo cambia.
  if (meta) meta.setAttribute('content',
    getComputedStyle(document.documentElement).getPropertyValue('--bg-2').trim());
}

// Aggiorna gli `aria-pressed` di un gruppo di chip senza ridisegnare la sezione.
// Ridisegnarla sarebbe più semplice ma sposterebbe il focus: chi sceglie
// l'accento con la tastiera si ritroverebbe all'inizio della pagina a ogni
// Invio, che è il modo classico di rendere inutilizzabile un gruppo di opzioni.
function markPressed(action, value) {
  root?.querySelectorAll(`[data-action="${action}"]`).forEach(b => {
    b.setAttribute('aria-pressed', String(b.dataset.value === value));
  });
}

// ── Users admin ──────────────────────────────────────────────────────────────
async function loadUsersAdmin() {
  const el = root?.querySelector('#users-admin-list');
  if (!el) return;
  try {
    const d = await api('/v1/users/');
    const all = d.results || [];
    const sharedIds = all.filter(u => u.kind === 'shared' && u.active).map(u => u.user_id);

    el.innerHTML = all.map(u => {
      const icon = u.kind === 'agent' ? '🤖 ' : u.kind === 'shared' ? '⚭ ' : '';
      const membStr = u.memberships?.length
        ? `<span class="settings-dim"> · ${escHtml(t('tab.sistema.users.groups', { list: u.memberships.join(', ') }))}</span>` : '';
      const emailStr = u.emails?.length
        ? `<span class="settings-dim"> · ${escHtml(u.emails.join(', '))}</span>` : '';
      const svcStr = u.services?.length
        ? `<span class="settings-dim"> · ${escHtml(t('tab.sistema.users.services', { list: u.services.join(', ') }))}</span>` : '';

      // data-current / data-shared trasportano JSON: escHtml per sopravvivere all'attributo
      const grpBtn = u.kind !== 'shared'
        ? `<button class="btn btn-sm" data-action="edit-groups"
              data-uid="${escHtml(u.user_id)}"
              data-current="${escHtml(JSON.stringify(u.memberships || []))}"
              data-shared="${escHtml(JSON.stringify(sharedIds))}">${escHtml(t('tab.sistema.users.groups_btn'))}</button>`
        : '';
      const personaBtn = `<button class="btn btn-sm" data-action="edit-persona"
          data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.persona_btn'))}</button>`;
      const adminBtn = u.kind === 'human'
        ? `<button class="btn btn-sm" data-action="toggle-admin"
              data-uid="${escHtml(u.user_id)}" data-to="${u.is_admin ? '0' : '1'}"
              title="${escHtml(t(u.is_admin ? 'tab.sistema.users.revoke_admin_hint' : 'tab.sistema.users.make_admin_hint'))}"
              >${escHtml(t(u.is_admin ? 'tab.sistema.users.revoke_admin' : 'tab.sistema.users.make_admin'))}</button>`
        : '';
      const statusBtn = u.active && !u.is_primary
        ? `<button class="btn btn-sm btn-danger" data-action="deactivate-user"
              data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.deactivate'))}</button>`
        : (!u.active
          ? `<button class="btn btn-sm" data-action="reactivate-user"
                data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.reactivate'))}</button>`
          : '');

      // Avatar 26px + id mono, come chiede la specifica per la tabella UTENTE.
      // L'iniziale è del nome visualizzato, non dell'id: è quella che si
      // riconosce a colpo d'occhio. Il glifo del `kind` resta accanto all'id
      // perché distingue una persona da un gruppo o da un agente, che è
      // l'informazione per cui questa riga esiste.
      return `<div class="settings-row settings-row--center${u.active ? '' : ' usr-off'}">
        <span class="settings-key settings-key--auto usr-head">
          <span class="usr-avatar" aria-hidden="true">${escHtml(String(u.display_name || u.user_id).slice(0, 1))}</span>
          <span class="usr-id">${escHtml(icon)}${escHtml(u.user_id)}${u.is_primary ? ' ★' : ''}</span>
        </span>
        <span class="settings-val">
          ${escHtml(u.display_name)}
          <span class="settings-cyan">[${escHtml(t(`user.kind.${u.kind}`, null, u.kind))}]</span>
          ${u.is_admin ? `<span class="settings-warn"> ⚿ ${escHtml(t('tab.sistema.users.admin_badge'))}</span>` : ''}
          ${membStr}${emailStr}${svcStr}
        </span>
        <span class="usr-actions">${grpBtn}${personaBtn}${adminBtn}${statusBtn}</span>
      </div>`;
    }).join('');
  } catch (e) {
    el.innerHTML = `<div class="settings-err">
      ${escHtml(t('tab.sistema.users.registry_error', { message: String(e) }))}</div>`;
  }
}

async function loadTokenScopes() {
  const sel = root?.querySelector('#mcp-token-scope');
  if (!sel) return;
  const who = await getMe();
  try {
    const all = (await api('/v1/users/')).results || [];
    if (who.is_admin) {
      // Solo un amministratore può emettere un assistente che vede tutti.
      // «Io e i miei gruppi» per primo: 'all' vede i dati di tutti gli utenti
      // e resta l'ultima scelta, da fare apposta (solo token di servizio).
      sel.innerHTML = `<option value="@me">${escHtml(t('tab.sistema.mcp.scope_me'))}</option>` +
        all.filter(u => u.active && u.kind !== 'shared').map(u =>
          `<option value="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.mcp.scope_only', { user: u.user_id }))}</option>`).join('') +
        all.filter(u => u.active && u.kind === 'shared').map(u =>
          `<option value="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.mcp.scope_only_group', { user: u.user_id }))}</option>`).join('') +
        `<option value="all">${escHtml(t('tab.sistema.mcp.scope_all'))}</option>`;
    } else {
      // Per sé e per i propri gruppi: il server applica la stessa regola, qui
      // si evita solo di proporre un'opzione che verrebbe rifiutata.
      const mine = [who.user_id, ...(who.memberships || [])];
      sel.innerHTML = mine.map(u =>
        `<option value="${escHtml(u)}">${escHtml(t('tab.sistema.mcp.scope_only', { user: u }))}</option>`).join('') +
        (who.memberships?.length
          ? `<option value="${escHtml(mine.join('+'))}">${escHtml(mine.join(' + '))}</option>` : '');
    }
  } catch {}
}

async function createRegistryUser() {
  const uid = root.querySelector('#nu-id')?.value.trim().toLowerCase();
  const name = root.querySelector('#nu-name')?.value.trim();
  const kind = root.querySelector('#nu-kind')?.value;
  const email = root.querySelector('#nu-email')?.value.trim();
  const isAdmin = !!root.querySelector('#nu-admin')?.checked;
  if (!uid || !name) { toast(t('tab.sistema.users.id_name_required')); return; }
  const sharedIds = state.users.filter(u => u.kind === 'shared').map(u => u.user_id);
  const body = {
    user_id: uid, display_name: name, kind,
    emails: email ? [email] : [],
    is_admin: isAdmin,
    memberships: kind === 'human' ? sharedIds.slice(0, 1) : [],
  };
  try {
    await api('/v1/users/', { body });
    toast(t('tab.sistema.users.created', { user: uid }));
    ['#nu-id', '#nu-name', '#nu-email'].forEach(sel => {
      const el = root.querySelector(sel); if (el) el.value = '';
    });
    const ad = root.querySelector('#nu-admin'); if (ad) ad.checked = false;
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

async function openEditGroupsModal(uid, currentRaw, sharedRaw) {
  let current, sharedIds;
  try { current = JSON.parse(currentRaw); } catch { current = []; }
  try { sharedIds = JSON.parse(sharedRaw); } catch { sharedIds = []; }
  if (!sharedIds.length) { toast(t('tab.sistema.users.no_shared_groups')); return; }

  const checks = sharedIds.map(gid => {
    const on = current.includes(gid);
    return `
    <label class="set-inline-label set-check-row">
      <input type="checkbox" name="grp" value="${escHtml(gid)}" ${on ? 'checked' : ''}>
      <span>${escHtml(gid)}</span>
    </label>`;
  }).join('');

  const bk = modal(`
    <h2 id="edit-groups-title" style="margin-bottom:var(--s-4)">${escHtml(t('tab.sistema.users.groups_of', { user: uid }))}</h2>
    <div style="margin-bottom:var(--s-4)">${checks}</div>
    <div style="display:flex;gap:var(--s-2);justify-content:flex-end">
      <button class="btn" data-action="modal-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="modal-save-groups">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-groups-title');

  bk.addEventListener('click', async e => {
    if (e.target.closest('[data-action="modal-cancel"]')) { bk.remove(); return; }
    if (e.target.closest('[data-action="modal-save-groups"]')) {
      const memberships = [...bk.querySelectorAll('input[name="grp"]:checked')].map(cb => cb.value);
      try {
        await api(`/v1/users/${uid}`, { method: 'PATCH', body: { memberships } });
        toast(t('tab.sistema.users.groups_saved'));
        bk.remove();
        await loadUsers();
        await loadUsersAdmin();
      } catch (err) { toast(t('tab.sistema.error', { message: errMessage(err) })); }
    }
  });
}

async function openEditPersonaModal(uid) {
  let currentPersona = '';
  try {
    const d = await api('/v1/users/');
    currentPersona = (d.results || []).find(x => x.user_id === uid)?.persona_prompt || '';
  } catch {}

  const bk = modal(`
    <h2 id="edit-persona-title" style="margin-bottom:var(--s-4)">${escHtml(t('tab.sistema.persona.title', { user: uid }))}</h2>
    <p class="settings-note">${escHtml(t('tab.sistema.persona.note'))}</p>
    <textarea id="persona-textarea" rows="6"
              style="width:100%;resize:vertical;margin-bottom:var(--s-4)"
              aria-label="${escHtml(t('tab.sistema.persona.aria'))}">${escHtml(currentPersona)}</textarea>
    <div style="display:flex;gap:var(--s-2);justify-content:flex-end">
      <button class="btn" data-action="modal-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="modal-save-persona">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-persona-title');
  setTimeout(() => bk.querySelector('#persona-textarea')?.focus(), 50);

  bk.addEventListener('click', async e => {
    if (e.target.closest('[data-action="modal-cancel"]')) { bk.remove(); return; }
    if (e.target.closest('[data-action="modal-save-persona"]')) {
      const persona_prompt = bk.querySelector('#persona-textarea')?.value.trim() || null;
      try {
        await api(`/v1/users/${uid}`, { method: 'PATCH', body: { persona_prompt } });
        toast(t('tab.sistema.persona.saved'));
        bk.remove();
        await loadUsersAdmin();
      } catch (err) { toast(t('tab.sistema.error', { message: errMessage(err) })); }
    }
  });
}

async function toggleAdmin(uid, to) {
  try {
    await api(`/v1/users/${uid}`, { method: 'PATCH', body: { is_admin: to } });
    toast(t(to ? 'tab.sistema.users.now_admin' : 'tab.sistema.users.no_longer_admin', { user: uid }));
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

async function deactivateUser(uid) {
  if (!confirm(t('tab.sistema.users.confirm_deactivate', { user: uid }))) return;
  try {
    await api(`/v1/users/${uid}`, { method: 'DELETE' });
    toast(t('tab.sistema.users.deactivated', { user: uid }));
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

async function reactivateUser(uid) {
  try {
    await api(`/v1/users/${uid}`, { method: 'PATCH', body: { active: true } });
    toast(t('tab.sistema.users.reactivated', { user: uid }));
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

// ── MCP tokens ───────────────────────────────────────────────────────────────
async function loadMcpTokens() {
  const el = root?.querySelector('#mcp-token-list');
  if (!el) return;
  try {
    const tokens = (await api('/v1/mcp-tokens/')).tokens || [];
    if (!tokens.length) {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.token.none'))}</div>`;
      return;
    }
    el.innerHTML = tokens.map(tok => `
      <div class="settings-row" style="align-items:center">
        <span class="settings-key settings-strong">${escHtml(tok.name)}</span>
        <span class="settings-val">
          <code>${escHtml(tok.token_prefix)}…</code>
          <span class="settings-cyan"> [${escHtml(tok.user_scope || 'all')}]</span>
          <span class="settings-dim"> · ${escHtml(t('tab.sistema.token.created_used', {
            created: fmtDt(tok.created_at), used: fmtDt(tok.last_used_at) }))}</span>
        </span>
        <button class="btn btn-danger btn-sm" style="white-space:nowrap"
          data-action="revoke-token" data-id="${escHtml(String(tok.id))}"
          data-name="${escHtml(tok.name)}">${escHtml(t('tab.sistema.token.revoke'))}</button>
      </div>`).join('');
  } catch {
    el.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.token.load_error'))}</div>`;
  }
}

async function createMcpToken() {
  const input = root?.querySelector('#mcp-token-name');
  const name = input?.value.trim();
  if (!name) { toast(t('tab.sistema.token.name_required')); return; }
  const scope = root?.querySelector('#mcp-token-scope')?.value || '@me';
  try {
    const d = await api('/v1/mcp-tokens/', { body: { name, user_scope: scope } });
    if (input) input.value = '';
    const newEl = root?.querySelector('#mcp-token-new');
    if (newEl) {
      newEl.innerHTML = `
        <div class="token-new">
          <div>${escHtml(t('tab.sistema.token.new_warning', { name: d.name }))}</div>
          <div class="token-new-row">
            <code>${escHtml(d.token)}</code>
            <button class="btn btn-ghost btn-sm" data-action="copy" data-text="${escHtml(d.token)}">${escHtml(t('common.copy'))}</button>
            <button class="btn btn-ghost btn-sm" data-action="dismiss-new-token">✕</button>
          </div>
        </div>`;
    }
    await loadMcpTokens();
  } catch (e) { toast(t('tab.sistema.token.create_error', { message: errMessage(e) })); }
}

async function revokeToken(id, name) {
  if (!confirm(t('tab.sistema.token.confirm_revoke', { name }))) return;
  try {
    await api(`/v1/mcp-tokens/${id}`, { method: 'DELETE' });
    toast(t('tab.sistema.token.revoked', { name }));
    await loadMcpTokens();
  } catch (e) { toast(t('tab.sistema.token.revoke_error', { message: errMessage(e) })); }
}

// Porta in vista il riquadro di un connettore dopo un salto di sezione. Il
// riquadro può non esserci (il catalogo elenca anche i connettori per-utente,
// che nella sezione di destinazione compaiono solo dopo la fetch dei servizi):
// in quel caso non succede nulla, che è il comportamento giusto — la sezione è
// comunque quella richiesta.
function focusService(key) {
  if (!key) return;
  const el = root?.querySelector(`.svc[data-svc="${CSS.escape(key)}"], [data-int="${CSS.escape(key)}"]`);
  // `block: 'center'` e non 'start': in cima alla colonna il riquadro finirebbe
  // sotto la topbar, che è sovrapposta e non scorre.
  if (el) el.scrollIntoView({ block: 'center' });
}

// ── Event delegation ─────────────────────────────────────────────────────────
// Lo slider di densità. Applica a ogni movimento — l'anteprima È la pagina — e
// riscrive solo il numero e la riga delle metriche: ridisegnare la sezione a
// ogni passo toglierebbe il focus allo slider, e da tastiera diventerebbe
// impossibile arrivare a 10 (una freccia, focus perso, si ricomincia).
function handleInput(e) {
  const el = e.target;
  if (el?.id !== 'asp-density') return;
  const app = window.sbAppearance;
  if (!app) return;
  const pref = app.set({ density: el.value });
  const out = root?.querySelector('#asp-density-out');
  if (out) out.textContent = String(pref.density);
  const met = root?.querySelector('#asp-metrics');
  const m = app.metrics(pref.density);
  if (met) met.textContent = t('tab.sistema.asp.metrics', { fs: m.fs, pad: m.pad, gap: m.gap });
}

function handleClick(e) {
  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  switch (btn.dataset.action) {
    case 'set-v2': try { localStorage.setItem(V2_KEY, '1'); } catch { /* private window */ } init(root); break;
    case 'set-section':
      if (v2On()) { shell?.openLegacy(canon(btn.dataset.section), btn.dataset.focus); break; }
      section = canon(btn.dataset.section);
      localStorage.setItem('sb-set-section', section);
      // `data-focus` arriva dalle card del catalogo: porta alla sezione giusta
      // *e* al riquadro del connettore, che in fondo a una pagina di quattordici
      // form non si troverebbe. Senza il focus il salto lascerebbe l'utente in
      // cima a una sezione diversa, a chiedersi cosa sia cambiato.
      renderSection().then(() => focusService(btn.dataset.focus));
      break;
    case 'mg-shared': { const b = root?.querySelector('#mg-body'); if (b) drawManage(b, btn.dataset.user); break; }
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
      // Qui sì si ridisegna: cambiano tre controlli in una volta e il bottone
      // premuto non è nessuno di essi, quindi non c'è un focus da conservare.
      renderSection();
      break;
    case 'copy': {
      const txt = btn.dataset.text;
      if (txt) navigator.clipboard?.writeText(txt).then(() => toast(t('common.copied'))).catch(() => {});
      break;
    }
    case 'dismiss-new-token': {
      const newEl = root?.querySelector('#mcp-token-new');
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
