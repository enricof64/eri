// SPDX-License-Identifier: MPL-2.0
/**
 * Assistant dock — text conversation in the third column, and on
 * mobile the «ERI» tab that takes its place (redesign 2026-10, step 4).
 *
 * Backend: brain-assist (`/assist/v1/chat/completions`) streaming over SSE, the same path as the voice chat, and the
 * choice is justified in UI refactor plan §4.2. Not `/v1/ask/answer`:
 * that answers ONE question about the results of a search and has no memory of the
 * conversation, whereas here we need turns. Streaming and the tool calls to the
 * brain belong to brain-assist, and its key is injected by nginx — no secret
 * enters the bundle.
 *
 * The history lives in RAM and dies with the page reload, as in the
 * voice chat. Persisting a conversation means deciding where, for how long and with
 * what visibility between users: it is a product choice, not a detail, and it is not
 * made in passing inside a layout phase.
 *
 * One conversation, two views: the dock (desktop, 380px column) and the
 * ERI tab (mobile, js/tabs/eri.js). They share the history: whoever switches from
 * one to the other finds the same conversation. The orb follows ERI's state
 * (js/orb-ui.js setEriMode): thinking while waiting, speaking while the
 * answer arrives, idle afterwards.
 *
 * «Sees page X»: the system prompt tells ERI which dashboard section
 * the person has in front of them (only the section name, no data). If the header
 * claims it, it must be true.
 */
import { lookingAtNow, spaceHeader } from './space-state.js';
import { escHtml, icon, orb, setEriMode, eriMode } from './ui.js';
import { t, lang as UI_LANG } from './i18n.js';
import { assistantName, onAssistantName, isolateName, dockSystemPrompt, DEFAULT_ASSISTANT_NAME } from './assistant.js';

// The system prompt names the assistant with the name decided by the server (assistant.js).
let NAME = DEFAULT_ASSISTANT_NAME;
let SYSTEM = dockSystemPrompt(NAME, UI_LANG);
// a rename (here or on another device) changes who the dock speaks as, without a reload
onAssistantName(name => {
  NAME = name;
  SYSTEM = dockSystemPrompt(name, UI_LANG);
  const b = document.getElementById('dock-name');
  if (b) b.textContent = isolateName(name);
});

// Three generic triggers. The spec wants them generated from context
// (`/v1/today` + insights): insights are an endpoint that doesn't exist yet
// (phase 5, and §8.1 discusses its value), so for now they are fixed prompts. They are
// PROMPTS and not data: a chip saying «Riassumi la settimana» asserts
// nothing about the world, unlike a subtitle declaring «214 persone».
// Suffixes and not whole keys: `t(k)` with a variable `k` is invisible to the linter,
// whereas `t(`dock.starter.${k}`)` shows it the static prefix and makes it
// cover all the keys under it. It is the rule in docs/i18n.md §12.3.
const STARTERS = ['week', 'open_threads', 'today'];
const STARTERS_WORK = ['decided_week', 'coding_sessions', 'next_steps'];
const STARTER_ICONS = { week: 'history', open_threads: 'flag', today: 'wb_sunny',
  decided_week: 'history', coding_sessions: 'terminal', next_steps: 'flag' };

let history = [];       // [{role, content}] ephemeral, the one that goes to the model
let log = [];           // [{role: user|assistant|error, text}] the one that is displayed
let streaming = false;
let abort = null;
let page = { id: '', label: '' };   // la sezione aperta (app.js setDockPage)

const views = new Map();            // 'dock' | 'page' → {root, log, input, sub}

const OPEN_KEY = 'sb-dock-open';
const WIDTH = '380px';

export function isOpen() {
  return document.documentElement.dataset.dock === 'open';
}

/** Apre, chiude o commuta. Persiste la scelta. */
export function toggleDock(force) {
  const open = force === undefined ? !isOpen() : !!force;
  document.documentElement.dataset.dock = open ? 'open' : 'closed';
  // Below 1400px the dock becomes a fixed overlay and the grid does not
  // shrink: desktop.css decides that, here only the variable changes.
  document.documentElement.style.setProperty('--dock-w', open ? WIDTH : '0px');
  try { localStorage.setItem(OPEN_KEY, open ? '1' : '0'); } catch { /* vedi theme-boot.js */ }
  const btn = document.getElementById('dock-btn');
  if (btn) btn.setAttribute('aria-expanded', String(open));
  if (open) {
    mountDock();
    views.get('dock')?.input?.focus();
  }
  return open;
}

/**
 * The section in front of the person: the dock's header says «vede la pagina
 * X», and the system prompt tells ERI the same (name only).
 */
export function setDockPage(id, label) {
  page = { id: String(id || ''), label: String(label || '') };
  renderSub();
}

/** Opens the dock and sends it a question. `false` if the dock is not usable.
 *
 * It exists because the «chiedi» bar in Today must be able to talk to the dock: with an
 * exported function, renaming an id here becomes an import error instead
 * of a silent fallback to the Search tab.
 *
 * On mobile the dock is `display:none`: the question goes to the ERI tab, which
 * takes its place (PWA handoff). `false` only for empty text.
 *
 * It does not wait for the answer: the stream lasts seconds and the caller must be able to
 * clear its own field immediately.
 */
export function askDock(text) {
  const q = String(text || '').trim();
  if (!q) return false;
  const host = document.getElementById('dock');
  if (!host || getComputedStyle(host).display === 'none') {
    import('./app.js').then(m => m.showTab('eri')).then(() => send(q));
    return true;
  }
  toggleDock(true);   // mounts on first open
  send(q);
  return true;
}

function stateLabel() {
  const m = eriMode();
  return t(`dock.state.${['listening', 'thinking', 'speaking', 'error'].includes(m) ? m : 'idle'}`);
}

function renderSub() {
  const v = views.get('dock');
  if (!v?.sub) return;
  v.sub.textContent = page.label
    ? t('dock.sees_page', { state: stateLabel(), page: page.label })
    : stateLabel();
}

function setMode(mode) {
  setEriMode(mode);
  renderSub();
}

function systemPrompt() {
  const where = page.label
    ? `\n\nThe person is looking at the «${page.label}» section of the dashboard.` : '';
  return SYSTEM + where;
}

// The dock acts in the space the person is looking at (SPEC §131): the page's
// work space, else personal — and offers its starters.
function starters() {
  return lookingAtNow() ? STARTERS_WORK : STARTERS;
}
const lookHeaders = () => spaceHeader((lookingAtNow() || {}).id);

/** Builds the dock the first time it is really needed. */
function mountDock() {
  if (views.get('dock')?.root?.isConnected) return;
  const el = document.getElementById('dock');
  if (!el) return;
  assistantName().then(name => {
    NAME = name;
    SYSTEM = dockSystemPrompt(name, UI_LANG);
    const b = document.getElementById('dock-name');
    if (b) b.textContent = isolateName(name);
  });
  el.innerHTML = `
    <header class="dock-head">
      <span class="dock-mark" aria-hidden="true">${orb(32, { nohalo: true, live: true })}</span>
      <span class="dock-id">
        <b id="dock-name">${escHtml(NAME)}</b>
        <span class="dock-sub" id="dock-sub"></span>
      </span>
      <button type="button" class="dock-close icon-btn" data-action="dock-close"
              aria-label="${escHtml(t('dock.close'))}">${icon('close')}</button>
    </header>
    <div class="dock-log" id="dock-log" role="log" aria-live="polite"
         aria-label="${escHtml(t('dock.conversation'))}"></div>
    <div class="dock-foot">
      <div class="dock-starters">
        ${starters().map(k => {
          const label = t(`dock.starter.${k}`);
          return `<button type="button" class="dock-chip" data-prompt="${escHtml(label)}">${escHtml(label)}</button>`;
        }).join('')}
      </div>
      <form class="dock-form" id="dock-form">
        <input id="dock-input" type="text" autocomplete="off"
               placeholder="${escHtml(t('dock.placeholder'))}"
               aria-label="${escHtml(t('dock.placeholder'))}">
        <button type="submit" class="dock-send" aria-label="${escHtml(t('dock.send'))}">${icon('arrow_upward')}</button>
      </form>
    </div>`;
  const v = { kind: 'dock', root: el, log: el.querySelector('#dock-log'),
    input: el.querySelector('#dock-input'), sub: el.querySelector('#dock-sub') };
  views.set('dock', v);
  el.querySelector('#dock-form').addEventListener('submit', e => {
    e.preventDefault();
    send(v.input.value);
  });
  el.addEventListener('click', e => {
    const chip = e.target.closest('[data-prompt]');
    if (chip) return send(chip.dataset.prompt);
    if (e.target.closest('[data-action="dock-close"]')) toggleDock(false);
  });
  renderSub();
  renderLog(v);

  // The model is READ, not written by hand: brain-assist exposes its own
  // id and not the model underneath, and showing anything else would be inventing. It stays in the
  // header's `title`; if the fetch fails it stays «locale», which is true.
  fetch('/assist/v1/models', { cache: 'no-store', headers: lookHeaders() })
    .then(r => r.ok ? r.json() : null)
    .then(d => {
      const id = d?.data?.[0]?.id;
      const node = document.getElementById('dock-sub');
      if (node) node.title = id ? `${id} · ${t('dock.local')}` : t('dock.local');
    })
    .catch(() => { /* no error to show for a title */ });
}

/**
 * The mobile «ERI» tab (js/tabs/eri.js): the same conversation, full screen,
 * with a composer floating above the bottom bar whose button is a microphone
 * while the field is empty (it opens the voice chat).
 */
export function mountPage(el) {
  assistantName().then(name => { NAME = name; SYSTEM = dockSystemPrompt(name, UI_LANG); });
  el.innerHTML = `
    <section class="eri-page" aria-label="${escHtml(t('dock.conversation'))}">
      <div class="dock-log eri-page-log" role="log" aria-live="polite"></div>
      <form class="eri-composer" id="eri-form">
        <input id="eri-input" type="text" autocomplete="off"
               placeholder="${escHtml(t('dock.placeholder'))}" aria-label="${escHtml(t('dock.placeholder'))}">
        <button type="submit" class="dock-send" id="eri-send" aria-label="${escHtml(t('dock.voice'))}">${icon('mic')}</button>
      </form>
    </section>`;
  const v = { kind: 'page', root: el, log: el.querySelector('.eri-page-log'), input: el.querySelector('#eri-input'),
    send: el.querySelector('#eri-send') };
  views.set('page', v);
  const syncSend = () => {
    const has = !!v.input.value.trim();
    v.send.innerHTML = icon(has ? 'arrow_upward' : 'mic');
    v.send.setAttribute('aria-label', t(has ? 'dock.send' : 'dock.voice'));
  };
  v.input.addEventListener('input', syncSend);
  el.querySelector('#eri-form').addEventListener('submit', e => {
    e.preventDefault();
    if (!v.input.value.trim()) {
      import('./voice-chat.js').then(m => m.openVoiceChat());
      return;
    }
    send(v.input.value);
    syncSend();
  });
  el.addEventListener('click', e => {
    const chip = e.target.closest('[data-prompt]');
    if (chip) send(chip.dataset.prompt);
  });
  renderLog(v);
}

// ── rendering ────────────────────────────────────────────────────────────────

function emptyState(v) {
  const big = v.kind === 'page';
  const blurb = lookingAtNow() ? t('dock.blurb_work') : t(big ? 'dock.blurb_page' : 'dock.blurb');
  const rows = big ? `<div class="eri-sugs">${starters().map(k => {
    const label = t(`dock.starter.${k}`);
    return `<button type="button" class="eri-sug" data-prompt="${escHtml(label)}">${icon(STARTER_ICONS[k] || 'auto_awesome')}<span>${escHtml(label)}</span></button>`;
  }).join('')}</div>` : '';
  return `<div class="dock-empty${big ? ' dock-empty--page' : ''}">
    ${orb(big ? 230 : 160, { interactive: true, rings: true, core: big ? 0.4 : 0.42, live: true })}
    <div class="dock-hello">${escHtml(t('dock.hello', { name: NAME }))}</div>
    <div class="dock-blurb">${escHtml(blurb)}</div>` + rows + '</div>';
}

function entryNode(entry, last) {
  if (entry.role === 'user') {
    const b = document.createElement('div');
    b.className = 'dock-msg dock-msg--user';
    b.textContent = entry.text;
    return b;
  }
  if (entry.role === 'thinking') {
    const b = document.createElement('div');
    b.className = 'dock-row dock-thinking';
    b.innerHTML = `<span class="dock-av">${orb(24, { mode: 'thinking', nohalo: true, core: 0.62 })}</span>
      <span class="dock-thinking-label">${escHtml(t('dock.thinking'))}</span>`;
    return b;
  }
  const row = document.createElement('div');
  row.className = `dock-row dock-row--${entry.role}`;
  const mode = entry.role === 'error' ? 'error' : (last && streaming ? 'speaking' : 'idle');
  row.innerHTML = `<span class="dock-av">${orb(24, { mode, nohalo: true, core: 0.62 })}</span>`;
  const msg = document.createElement('div');
  msg.className = `dock-msg dock-msg--${entry.role}`;
  msg.textContent = entry.text;
  row.appendChild(msg);
  return row;
}

function renderLog(v) {
  if (!v?.log) return;
  if (!log.length) { v.log.innerHTML = emptyState(v); return; }
  v.log.textContent = '';
  log.forEach((e, i) => v.log.appendChild(entryNode(e, i === log.length - 1)));
  v.log.scrollTop = v.log.scrollHeight;
}

function liveViews() {
  return [...views.values()].filter(v => v.root?.isConnected && v.log);
}

function push(entry) {
  log.push(entry);
  for (const v of liveViews()) {
    if (log.length === 1) v.log.textContent = '';   // out of the empty state
    v.log.appendChild(entryNode(entry, true));
    v.log.scrollTop = v.log.scrollHeight;
  }
}

function dropThinking() {
  const i = log.findIndex(e => e.role === 'thinking');
  if (i < 0) return;
  log.splice(i, 1);
  for (const v of liveViews()) v.log.querySelector('.dock-thinking')?.remove();
}

function updateLast(text) {
  const e = log[log.length - 1];
  e.text = text;
  for (const v of liveViews()) {
    const node = v.log.lastElementChild?.querySelector('.dock-msg');
    if (node) node.textContent = text;
    v.log.scrollTop = v.log.scrollHeight;
  }
}

/** The avatar of the last answer stops «speaking» when the stream ends. */
function settleLast() {
  for (const v of liveViews()) v.log.querySelectorAll('.dock-av eri-orb[mode="speaking"]').forEach(o => o.setAttribute('mode', 'idle'));
}

async function send(text) {
  const q = (text || '').trim();
  if (!q || streaming) return;
  for (const v of liveViews()) if (v.input) v.input.value = '';
  push({ role: 'user', text: q });
  history.push({ role: 'user', content: q });

  streaming = true;
  abort = new AbortController();
  push({ role: 'thinking', text: '' });
  setMode('thinking');
  let started = false;
  let full = '';

  try {
    const r = await fetch('/assist/v1/chat/completions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...lookHeaders() },
      signal: abort.signal,
      body: JSON.stringify({ model: 'eri', stream: true,
        messages: [{ role: 'system', content: systemPrompt() }, ...history] }),
    });
    if (!r.ok) throw new Error(`ERI HTTP ${r.status}`);
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let carry = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      carry += dec.decode(value, { stream: true });
      const lines = carry.split('\n');
      carry = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data:')) continue;
        const payload = line.slice(5).trim();
        if (payload === '[DONE]') continue;
        let delta;
        try { delta = JSON.parse(payload).choices?.[0]?.delta; } catch { continue; }
        if (!delta) continue;
        // Reasoning models send `reasoning_content` first: it is not
        // the answer, and showing it as such would be wrong.
        if (!delta.content && delta.reasoning_content) continue;
        const tok = delta.content;
        if (!tok) continue;
        if (!started) {
          started = true;
          dropThinking();
          push({ role: 'assistant', text: '' });
          setMode('speaking');
        }
        full += tok;
        updateLast(full);
      }
    }
    dropThinking();
    if (!full.trim()) {
      if (started) { log.pop(); for (const v of liveViews()) v.log.lastElementChild?.remove(); }
      push({ role: 'error', text: t('dock.empty_answer') });
    } else {
      history.push({ role: 'assistant', content: full });
    }
    setMode('idle');
  } catch (e) {
    dropThinking();
    if (e.name !== 'AbortError') {
      push({ role: 'error', text: t('dock.error', { message: e.message }) });
      setMode('error');
      setTimeout(() => { if (!streaming) setMode('idle'); }, 2400);
    } else setMode('idle');
  } finally {
    streaming = false;
    abort = null;
    settleLast();
    const v = views.get('dock');
    if (v?.root?.isConnected) v.input?.focus();
  }
}

/** Initial state. Called once at startup, it does not open anything by itself. */
export function initDock() {
  let open = false;
  try { open = localStorage.getItem(OPEN_KEY) === '1'; } catch { /* vedi theme-boot.js */ }
  toggleDock(open);
}

let followed = '';
/**
 * The page on screen is ready (js/app.js): when the space the person looks at
 * changed, the dock starts afresh in it — a conversation never crosses spaces.
 */
export function followSpace() {
  const id = (lookingAtNow() || {}).id || '';
  if (id === followed) return;
  followed = id;
  resetDock();
}

/** The space changed: a conversation never crosses spaces. */
export function resetDock() {
  abort?.abort();
  history = [];
  log = [];
  for (const v of liveViews()) renderLog(v);
  const dv = views.get('dock');
  if (dv?.root?.isConnected) {
    const st = dv.root.querySelector('.dock-starters');
    if (st) st.innerHTML = starters().map(k => {
      const label = t(`dock.starter.${k}`);
      return `<button type="button" class="dock-chip" data-prompt="${escHtml(label)}">${escHtml(label)}</button>`;
    }).join('');
  }
}
