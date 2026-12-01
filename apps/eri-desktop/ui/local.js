// SPDX-License-Identifier: AGPL-3.0-only
// A model of this computer or the person's own API account (SPEC §789). A bundled page: the only window with the `local_*` commands.
// The HTTP and the keys are in Rust; this page writes a key once and asks whether one exists, it never reads one. Everything shown is put on the
// page with textContent: the model's answer is text, never markup.
const T = window.__TAURI__.core;
const invoke = (c, a) => T.invoke(c, a);
const TEXT = {
  en: {
    runT: 'Start a model on this computer', runHint: 'Optional. Point the app at the llama-server you installed and a .gguf file you have, then Start. Nothing is downloaded and nothing starts by itself; it listens on this computer only (127.0.0.1:8181) and stops when you press Stop or quit the app. Suggested on a 24 GB Mac: Qwen3.6-35B-A3B UD-IQ3_XXS.', rServer: 'llama-server (full path)', rModel: 'Model file .gguf (full path)', rCtx: 'Context (tokens)', rSave: 'Save', rStart: 'Start', rStop: 'Stop',
    rMem: (free, need) => free == null ? `Free memory cannot be measured on this system, so nothing is started. About ${need} GB are needed.` : `Free memory: ${free} GB; about ${need} GB are needed. Start it when the Mac is idle.`, rStopped: 'Not running.', rAlive: 'Starting, loading the model…', rReady: 'Running: press Detect to use it.', rExited: c => `It stopped${c == null ? '' : ' (exit code ' + c + ')'}: see the end of its log below.`,
    check: 'Check this model', checking: 'Checking…', chkOk: ms => `Tool calls work (${ms} ms).`, chkNo: 'It answers in words and makes no tool call: fine for chat, not for tools.', chkText: 'The tool call comes out as text: start the server with --jinja.', chkBad: 'The tool call has bad arguments.', chkHttp: s => `The server refused (HTTP ${s}).`, chkGone: 'The model does not answer.',
    pick: 'Choose a model', thisComputer: 'This computer', api: 'API', server: 'Use the server', settings: 'Sources', send: 'Send', stop: 'Stop', ph: 'Write a message. /model changes the model.',
    empty: 'A plain chat with a model you choose. It does NOT have your Brain (memories, documents), ERI\'s tools or agents: it only knows what you write here.',
    none: 'No model yet. Start a model server on this computer (llama.cpp, Ollama, LM Studio, MLX) and press Detect, or add your own API key.',
    thisT: 'A model on this computer', thisHint: 'Suggested on a 24 GB Mac: Qwen3.6-35B-A3B UD-IQ3_XXS (needs about 15 GB free, start it when the Mac is idle). Looks at this computer only (ports 8080, 8181, 11434, 1234, 8000). Nothing is started or downloaded.', detect: 'Detect', detecting: 'Looking…', nothingFound: 'No model server answers. Start one, for example: llama-server -m model.gguf -c 32768 --jinja --port 8181',
    use: 'Use', ctx: 'context', ctxUnknown: 'context unknown', apiT: 'Your own API account', apiHint: 'Every message you send to an API model goes to that provider, with your key. It is paid. The key is kept in the system\'s credential store.',
    provider: 'Provider', custom: 'Other (OpenAI-compatible)', name: 'Name', url: 'Address (https://…/v1)', model: 'Model id', key: 'API key', keyStore: s => s === 'system' ? 'The key is kept in the system\'s credential store.' : 'This system has no credential store here: the key is kept in a private file (0600) of the app.',
    pin: 'USD / M tokens in', pout: 'out', capsT: 'Spending caps (API models)', capsHint: 'Dollars; 0 turns a cap off. The same values as `eri budget` in QuERI: change them here or there. Per-provider overrides: eri budget set --provider ID.', bconv: 'Per conversation $', bmonth: 'Per month $', savedOk: 'Saved.', save: 'Save', saved: 'Saved sources', remove: 'Remove', keyPresent: 'key set', keyMissing: 'no key', sysT: 'System prompt (yours; empty by default)',
    plain: 'Plain model, no Brain', cost: 'no cost', priceUnknown: 'price unknown', onNetwork: 'This address is on your network, not this computer.', notThis: 'not this computer',
    consent: p => `Every message you send here goes to ${p}, a third party, with your own key. ERI does not see it and cannot protect it. It is paid.`, agree: 'I understand, continue',
    smallCtx: n => `This server runs the model with a context of ${n} tokens: long conversations lose their beginning. Start it with a larger context (llama-server -c 32768).`,
    softCtx: n => `Context ${n} tokens: enough for chat, tight for long conversations.`, unkCtx: 'The server does not say its context: 4096 tokens are assumed and older turns are left out first.',
    trimmed: n => `${n} older message(s) are no longer sent: they do not fit the model's context.`, nearCap: 'You are near your spending cap.',
    err: { unreachable: 'The model does not answer. Is the server running?', unauthorized: 'The key was refused.', rate_limited: 'Too many requests: try again in a moment.', context_too_small: 'The conversation does not fit the model\'s context.', refused: 'The server refused the request.', server_error: 'The server had a problem.', cancelled: 'Stopped.',
           cap_conversation: 'Cap per conversation reached: raise it in Sources or change the model.', cap_month: 'Monthly cap reached: raise it in Sources or change the model.', consent: 'Confirm first.', no_key: 'No key for this source.', unknown_source: 'Unknown source.' },
    you: 'You', model_: 'Model', serverDown: 'The server does not answer.', conv: 'this conversation', month: 'this month', est: 'estimated',
  },
  it: {
    runT: 'Avvia un modello su questo computer', runHint: 'Facoltativo. Indica il llama-server che hai installato e un file .gguf che hai, poi Avvia. Non scarica nulla e non parte da solo; ascolta solo su questo computer (127.0.0.1:8181) e si ferma con Ferma o quando chiudi l\'app. Consigliato su un Mac da 24 GB: Qwen3.6-35B-A3B UD-IQ3_XXS.', rServer: 'llama-server (percorso completo)', rModel: 'File del modello .gguf (percorso completo)', rCtx: 'Contesto (token)', rSave: 'Salva', rStart: 'Avvia', rStop: 'Ferma',
    rMem: (free, need) => free == null ? `La memoria libera non si può misurare su questo sistema, quindi non parte nulla. Servono circa ${need} GB.` : `Memoria libera: ${free} GB; servono circa ${need} GB. Avvialo a Mac libero.`, rStopped: 'Non in esecuzione.', rAlive: 'Parte, carica il modello…', rReady: 'In esecuzione: premi Rileva per usarlo.', rExited: c => `Si è fermato${c == null ? '' : ' (codice ' + c + ')'}: guarda la fine del suo log qui sotto.`,
    check: 'Verifica questo modello', checking: 'Verifico…', chkOk: ms => `Le chiamate agli strumenti funzionano (${ms} ms).`, chkNo: 'Risponde a parole e non chiama strumenti: va bene per chattare, non per gli strumenti.', chkText: 'La chiamata allo strumento esce come testo: avvia il server con --jinja.', chkBad: 'La chiamata allo strumento ha argomenti errati.', chkHttp: s => `Il server ha rifiutato (HTTP ${s}).`, chkGone: 'Il modello non risponde.',
    pick: 'Scegli un modello', thisComputer: 'Questo computer', api: 'API', server: 'Usa il server', settings: 'Fonti', send: 'Invia', stop: 'Ferma', ph: 'Scrivi un messaggio. /model cambia il modello.',
    empty: 'Una chat semplice con un modello a tua scelta. NON ha il tuo Brain (memorie, documenti), né gli strumenti o gli agenti di ERI: sa solo ciò che scrivi qui.',
    none: 'Nessun modello. Avvia un server di modelli su questo computer (llama.cpp, Ollama, LM Studio, MLX) e premi Rileva, oppure aggiungi la tua chiave API.',
    thisT: 'Un modello su questo computer', thisHint: 'Consigliato su un Mac da 24 GB: Qwen3.6-35B-A3B UD-IQ3_XXS (servono circa 15 GB liberi, avvialo a Mac libero). Guarda solo questo computer (porte 8080, 8181, 11434, 1234, 8000). Non avvia né scarica nulla.', detect: 'Rileva', detecting: 'Cerco…', nothingFound: 'Nessun server di modelli risponde. Avviane uno, ad esempio: llama-server -m modello.gguf -c 32768 --jinja --port 8181',
    use: 'Usa', ctx: 'contesto', ctxUnknown: 'contesto sconosciuto', apiT: 'Il tuo account API', apiHint: 'Ogni messaggio inviato a un modello API va a quel fornitore, con la tua chiave. È a pagamento. La chiave sta nel portachiavi del sistema.',
    provider: 'Fornitore', custom: 'Altro (compatibile OpenAI)', name: 'Nome', url: 'Indirizzo (https://…/v1)', model: 'Id del modello', key: 'Chiave API', keyStore: s => s === 'system' ? 'La chiave sta nel portachiavi del sistema.' : 'Qui il sistema non ha un portachiavi: la chiave sta in un file privato (0600) dell\'app.',
    pin: 'USD / M token in', pout: 'out', capsT: 'Tetti di spesa (modelli API)', capsHint: 'Dollari; 0 spegne il tetto. Gli stessi valori di `eri budget` in QuERI: cambiali qui o là. Eccezioni per fornitore: eri budget set --provider ID.', bconv: 'Per conversazione $', bmonth: 'Al mese $', savedOk: 'Salvato.', save: 'Salva', saved: 'Fonti salvate', remove: 'Rimuovi', keyPresent: 'chiave presente', keyMissing: 'nessuna chiave', sysT: 'Prompt di sistema (tuo; vuoto di default)',
    plain: 'Modello semplice, senza Brain', cost: 'nessun costo', priceUnknown: 'prezzo sconosciuto', onNetwork: 'Questo indirizzo è sulla tua rete, non su questo computer.', notThis: 'non questo computer',
    consent: p => `Ogni messaggio che scrivi qui va a ${p}, una terza parte, con la tua chiave. ERI non lo vede e non può proteggerlo. È a pagamento.`, agree: 'Ho capito, continua',
    smallCtx: n => `Questo server esegue il modello con un contesto di ${n} token: le conversazioni lunghe perdono l'inizio. Avvialo con un contesto più grande (llama-server -c 32768).`,
    softCtx: n => `Contesto ${n} token: basta per chattare, stretto per conversazioni lunghe.`, unkCtx: 'Il server non dichiara il contesto: si assumono 4096 token e i turni più vecchi escono per primi.',
    trimmed: n => `${n} messaggi più vecchi non vengono più inviati: non stanno nel contesto del modello.`, nearCap: 'Sei vicino al tetto di spesa.',
    err: { unreachable: 'Il modello non risponde. Il server è acceso?', unauthorized: 'La chiave è stata rifiutata.', rate_limited: 'Troppe richieste: riprova fra poco.', context_too_small: 'La conversazione non sta nel contesto del modello.', refused: 'Il server ha rifiutato la richiesta.', server_error: 'Il server ha avuto un problema.', cancelled: 'Fermato.',
           cap_conversation: 'Tetto per conversazione raggiunto: alzalo in Fonti o cambia modello.', cap_month: 'Tetto mensile raggiunto: alzalo in Fonti o cambia modello.', consent: 'Conferma prima.', no_key: 'Nessuna chiave per questa fonte.', unknown_source: 'Fonte sconosciuta.' },
    you: 'Tu', model_: 'Modello', serverDown: 'Il server non risponde.', conv: 'questa conversazione', month: 'questo mese', est: 'stimato',
  },
};
const L = TEXT[(navigator.language || 'en').slice(0, 2)] || TEXT.en;
const $ = (id) => document.getElementById(id);
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const usd = (n) => '$' + (n < 0.01 ? n.toFixed(4) : n.toFixed(2));
const CTX_MIN = 16384, CTX_COMFORT = 32768;

let state = null, current = null, history = [], convId = rid(), busy = null, spent = 0, estimated = false;
function rid() { return Math.random().toString(36).slice(2, 12) + Date.now().toString(36); }

for (const [id, k] of [['t-run', 'runT'], ['t-run-hint', 'runHint'], ['t-r-server', 'rServer'], ['t-r-model', 'rModel'], ['t-r-ctx', 'rCtx'], ['r-save', 'rSave'], ['r-start', 'rStart'], ['r-stop', 'rStop'], ['t-this', 'thisT'], ['t-this-hint', 'thisHint'], ['detect', 'detect'], ['t-api', 'apiT'], ['t-api-hint', 'apiHint'], ['t-a-provider', 'provider'], ['t-a-name', 'name'], ['t-a-url', 'url'], ['t-a-model', 'model'],
  ['t-a-key', 'key'], ['t-a-pin', 'pin'], ['t-a-pout', 'pout'], ['t-caps', 'capsT'], ['t-caps-hint', 'capsHint'], ['t-b-conv', 'bconv'], ['t-b-month', 'bmonth'], ['b-save', 'save'], ['a-save', 'save'], ['t-saved', 'saved'], ['t-sys', 'sysT'], ['send', 'send'], ['stop', 'stop'], ['server', 'server'], ['gear', 'settings']]) $(id).textContent = L[k];
$('a-provider').querySelector('[value=custom]').textContent = L.custom;
$('input').placeholder = L.ph;

function note(id, text, bad) { const n = $(id); n.hidden = !text; n.textContent = text || ''; n.classList.toggle('bad', !!bad); }
const ctxOf = (s) => s.context_window || null;

function renderPicker() {
  const p = $('picker'); p.replaceChildren();
  const add = (label, rows) => { if (!rows.length) return; const g = document.createElement('optgroup'); g.label = label; for (const s of rows) { const o = el('option', null, `${s.label} · ${s.model}`); o.value = s.id; g.append(o); } p.append(g); };
  add(L.thisComputer, state.sources.filter((s) => s.kind === 'local'));
  add(L.api, state.sources.filter((s) => s.kind === 'api'));
  if (!state.sources.length) { const o = el('option', null, L.pick); o.value = ''; p.append(o); }
  p.value = current ? current.id : '';
}

function renderHeader() {
  const chip = $('chip');
  chip.hidden = !current;
  if (current) { chip.className = 'chip ' + current.kind; chip.textContent = current.kind === 'api' ? `${L.api} · ${current.label}` : L.thisComputer; }
  const bits = [L.plain];
  if (current) {
    if (current.kind === 'local') { bits.push(ctxOf(current) ? `${L.ctx} ${ctxOf(current)}` : L.ctxUnknown, L.cost); if (current.off_computer) bits.push(L.notThis); }
    else bits.push(current.price_in == null ? L.priceUnknown : `${usd(spent)} ${estimated ? '≈ ' + L.est + ' ' : ''}${L.conv} · ${usd(current.month_usd)} ${L.month}`);
  }
  $('meta').textContent = bits.join(' · ');
  const n = current && current.kind === 'local' ? ctxOf(current) : undefined;
  let w = '';
  if (current && current.kind === 'local') w = !n ? L.unkCtx : n < CTX_MIN ? L.smallCtx(n) : n < CTX_COMFORT ? L.softCtx(n) : '';
  if (current && current.off_computer && current.kind === 'local') w = (w ? w + ' ' : '') + L.onNetwork;
  note('ctx-note', w);
}

function renderLog() {
  const log = $('log'); log.replaceChildren();
  if (!history.length) { log.append(el('p', 'empty', state.sources.length ? L.empty : L.none)); return; }
  for (const m of history) { const d = el('div', 'msg ' + m.role); d.append(el('div', 'who', m.role === 'user' ? L.you : L.model_)); d.append(el('div', 'body', m.content)); log.append(d); }
  log.scrollTop = log.scrollHeight;
}

async function reload(keep) {
  state = await invoke('local_state');
  $('server').hidden = !state.server_configured;
  $('a-store').textContent = L.keyStore(state.key_store);
  $('b-conv').value = state.budget.per_conversation_usd; $('b-month').value = state.budget.per_month_usd; $('b-file').textContent = state.budget_file || '';
  const last = keep && current && state.sources.find((s) => s.id === current.id);
  // a saved API choice is never picked by itself (SPEC §789.5): the last LOCAL source, else nothing
  current = last || state.sources.find((s) => s.id === state.last_local) || state.sources.find((s) => s.kind === 'local') || null;
  renderPicker(); renderHeader(); renderLog(); renderSaved(); consentBox();
}

function consentBox() {
  if (!(current && current.kind === 'api' && !current.consent)) return note('notice', '');
  const n = $('notice'); n.hidden = false; n.classList.remove('bad'); n.replaceChildren(el('span', null, L.consent(current.label) + ' '));
  const b = el('button', null, L.agree); b.type = 'button';
  b.addEventListener('click', async () => { await invoke('local_consent', { id: current.id }); await reload(true); });
  n.append(b);
}

$('picker').addEventListener('change', async () => {
  current = state.sources.find((s) => s.id === $('picker').value) || null;
  history = []; spent = 0; estimated = false; convId = rid();
  if (current && current.kind === 'local') { try { await invoke('local_set_last', { id: current.id }); } catch (_) { /* not important */ } }
  renderHeader(); renderLog(); consentBox();
});

function renderSaved() {
  const ul = $('saved'); ul.replaceChildren();
  for (const s of state.sources) {
    const li = el('li'); li.append(el('strong', null, s.label), el('span', 'mute', `${s.kind === 'api' ? L.api : L.thisComputer} · ${s.model}${s.kind === 'api' ? ' · ' + (s.has_key ? L.keyPresent : L.keyMissing) : ''}`));
    const b = el('button', null, L.remove); b.type = 'button';
    b.addEventListener('click', async () => { await invoke('local_remove_source', { id: s.id }); if (current && current.id === s.id) { current = null; history = []; } await reload(true); });
    li.append(b);
    if (s.kind === 'local') {
      const c = el('button', null, L.check); c.type = 'button'; const r = el('span', 'mute');
      c.addEventListener('click', async () => {
        c.disabled = true; r.textContent = L.checking;
        try {
          const v = await invoke('local_check_model', { sourceId: s.id }); const t = v.tools;
          r.textContent = t.result === 'ok' ? L.chkOk(t.ms) : t.result === 'no_tool_call' ? L.chkNo : t.result === 'tool_as_text' ? L.chkText : t.result === 'bad_arguments' ? L.chkBad : t.result === 'http' ? L.chkHttp(t.status) : L.chkGone;
        } catch (x) { r.textContent = String(x); }
        c.disabled = false;
      });
      li.append(c, r);
    }
    ul.append(li);
  }
}

$('gear').addEventListener('click', () => { const open = $('panel').hidden; $('panel').hidden = !open; runWatch(open); $('gear').setAttribute('aria-expanded', String(open)); if (open && !$('found').children.length) detect(); });
$('server').addEventListener('click', async () => { $('server').disabled = true; const ok = await invoke('local_open_server'); if (!ok) { note('notice', L.serverDown, true); $('server').disabled = false; } });

// ── start and stop the person's own llama-server (SPEC §789.13) ──────────────
let runTimer = null, runLoaded = false;
async function runRefresh() {
  let v; try { v = await invoke('local_launch_state'); } catch (_) { return; }
  if (!runLoaded && v.launcher) { $('r-server').value = v.launcher.server_path; $('r-model').value = v.launcher.model_path; $('r-ctx').value = v.launcher.context; }
  runLoaded = true;
  const alive = v.state === 'alive';
  $('r-start').hidden = alive; $('r-stop').hidden = !alive; $('r-start').disabled = !v.launcher;
  $('r-state').textContent = v.ready ? L.rReady : alive ? L.rAlive : v.state === 'exited' ? L.rExited(v.code) : L.rStopped;
  $('r-mem').textContent = L.rMem(v.free_gb, v.need_gb);
  $('r-log').hidden = !v.log_tail; $('r-log').textContent = v.log_tail || '';
}
function runWatch(on) { clearInterval(runTimer); runTimer = on ? setInterval(runRefresh, 3000) : null; if (on) runRefresh(); }
$('r-save').addEventListener('click', async () => {
  try { await invoke('local_launch_set', { launcher: { server_path: $('r-server').value.trim(), model_path: $('r-model').value.trim(), context: parseInt($('r-ctx').value, 10) || 32768 } }); $('r-state').textContent = L.savedOk; setTimeout(runRefresh, 800); }
  catch (x) { $('r-state').textContent = String(x); }
});
$('r-start').addEventListener('click', async () => { $('r-start').disabled = true; try { await invoke('local_launch_start'); } catch (x) { $('r-state').textContent = String(x); } await runRefresh(); });
$('r-stop').addEventListener('click', async () => { await invoke('local_launch_stop'); await runRefresh(); });

// ── detect (SPEC §789.6) ────────────────────────────────────────────────────
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 24);
async function detect() {
  $('detect').disabled = true; $('detect-state').textContent = L.detecting; $('found').replaceChildren();
  let found = [];
  try { found = await invoke('local_detect'); } catch (_) { found = []; }
  $('detect').disabled = false; $('detect-state').textContent = found.length ? '' : L.nothingFound;
  for (const f of found) for (const m of f.models) {
    const li = el('li'); const port = (f.base_url.match(/:(\d+)\//) || [])[1] || 'x';
    li.append(el('strong', null, m.id), el('span', 'mute', `${f.kind} · :${port} · ${m.context ? L.ctx + ' ' + m.context : L.ctxUnknown}${m.warn === 'small' ? ' ⚠' : ''}`));
    const b = el('button', null, L.use); b.type = 'button';
    b.addEventListener('click', async () => {
      const id = ('local-' + port + '-' + slug(m.id)).slice(0, 24).replace(/-+$/, '');
      await invoke('local_save_source', { source: { id, kind: 'local', label: `${f.kind} :${port}`, base_url: f.base_url, model: m.id, context_window: m.context || null, price_in: null, price_out: null, consent: false }, key: null });
      state = await invoke('local_state'); current = state.sources.find((s) => s.id === id); history = []; convId = rid(); renderPicker(); renderHeader(); renderLog(); renderSaved(); $('panel').hidden = true;
    });
    li.append(b); $('found').append(li);
  }
}
$('detect').addEventListener('click', detect);

// ── an API source ───────────────────────────────────────────────────────────
$('a-provider').addEventListener('change', () => { $('a-custom').hidden = $('a-provider').value !== 'custom'; });
const num = (v) => { const n = parseFloat(String(v).replace(',', '.')); return Number.isFinite(n) ? n : null; };
$('a-save').addEventListener('click', async () => {
  const custom = $('a-provider').value === 'custom', err = $('a-error'); err.textContent = '';
  const pin = num($('a-pin').value), pout = num($('a-pout').value);
  const source = {
    id: custom ? slug($('a-name').value) : 'openrouter', kind: 'api', label: custom ? $('a-name').value.trim() || 'API' : 'OpenRouter',
    base_url: custom ? $('a-url').value.trim() : 'https://openrouter.ai/api/v1', model: $('a-model').value.trim(), context_window: null,
    price_in: pin, price_out: pout, consent: false,
  };
  try {
    await invoke('local_save_source', { source, key: $('a-key').value || null });
    $('a-key').value = ''; // the field is emptied at once: the page never keeps the key
    await reload(true); current = state.sources.find((s) => s.id === source.id) || current; renderPicker(); renderHeader(); consentBox(); $('panel').hidden = true;
  } catch (e) { err.textContent = String(e); }
});

$('b-save').addEventListener('click', async () => {
  const c = num($('b-conv').value), m = num($('b-month').value), st = $('b-state'); st.textContent = '';
  if (c === null || m === null || c < 0 || m < 0) { st.textContent = L.err.refused; return; }
  try { await invoke('local_set_budget', { budget: { ...state.budget, per_conversation_usd: c, per_month_usd: m } }); state = await invoke('local_state'); st.textContent = L.savedOk; }
  catch (x) { st.textContent = String(x); }
});

// ── a turn ──────────────────────────────────────────────────────────────────
function setBusy(b) { busy = b; $('send').hidden = !!b; $('stop').hidden = !b; $('input').disabled = !!b; }
$('stop').addEventListener('click', () => { if (busy) invoke('local_stop', { turnId: busy }); });
$('input').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('bar').requestSubmit(); } });

$('bar').addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('input').value.trim();
  if (!text || busy) return;
  if (/^\/model\b/.test(text)) { $('input').value = ''; $('picker').focus(); try { $('picker').showPicker(); } catch (_) { /* focus is enough */ } return; }
  if (!current) { note('notice', L.none, true); return; }
  if (current.kind === 'api' && !current.consent) return consentBox();
  $('input').value = ''; note('notice', '');
  history.push({ role: 'user', content: text });
  const reply = { role: 'assistant', content: '' }; history.push(reply); renderLog();
  const body = $('log').lastChild.querySelector('.body');
  const sys = $('system').value.trim();
  const send = [...(sys ? [{ role: 'system', content: sys }] : []), ...history.slice(0, -1)];
  const turnId = rid(); setBusy(turnId);
  const ch = new T.Channel();
  ch.onmessage = (ev) => {
    if (ev.t === 'delta') { reply.content += ev.text; body.textContent = reply.content; $('log').scrollTop = $('log').scrollHeight; }
    else if (ev.t === 'trimmed') note('notice', L.trimmed(ev.dropped));
    else if (ev.t === 'near_cap') note('notice', L.nearCap);
    else if (ev.t === 'usage') { spent = ev.conversation_usd; estimated = estimated || ev.estimated; current.month_usd = ev.month_usd; renderHeader(); }
    else if (ev.t === 'error') { note('notice', (L.err[ev.kind] || L.err.refused) + (ev.status ? ` (HTTP ${ev.status})` : ''), true); }
  };
  try { await invoke('local_chat', { turnId, sourceId: current.id, convId, messages: send, onEvent: ch }); }
  catch (x) { const k = String(x); note('notice', L.err[k] || L.err.refused, true); }
  if (!reply.content) { history.splice(history.indexOf(reply) - 1, 2); $('input').value = text; } // nothing came back: the question goes back to the box
  setBusy(null); renderLog(); $('input').focus();
});

reload(false).catch(() => { note('notice', L.err.server_error, true); });
