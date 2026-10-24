/**
 * Voce → Journal — the recorder card at the top of Journal (redesign 2026-10,
 * DESIGN.md §4: «Merges Voce → Journal»). Record or upload an audio; the brain
 * transcribes it, files it in the journal and distils the durable facts into
 * memories. The orb (76) is the record button: listening while recording,
 * thinking while the audio is processed.
 * Endpoint: POST /api/v1/journal/audio  { audio_b64, filename, user_id, analyze }
 *           GET  /api/v1/journal/?user_id=&limit=
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3).
 *
 * NON è il modale vocale a schermo intero: quello è js/voice-chat.js, parla con
 * /assist in streaming (brain-assist) ed è fuori da questo file.
 *
 * TRE PEZZI DELLA SPECIFICA NON CORRISPONDONO A COME FUNZIONA LA PIPELINE.
 * README §Voce → Journal chiede, in fondo alla colonna destra, «Salva nel
 * journal» e «Scarta», e righe di estratto con tre etichette MEMORIA / EVENTO /
 * TASK. Verificato su mem0-api/server.py:1063-1126:
 *
 *  1. Non esiste una bozza. `POST /v1/journal/audio` trascrive, scrive la voce
 *     di journal e salva i fatti in un colpo solo: quando il browser riceve il
 *     testo, è già tutto archiviato. Due bottoni «Salva»/«Scarta» sarebbero
 *     l'uno inerte e l'altro bugiardo — «Scarta» non cancellerebbe niente.
 *     Il pannello mostra quindi il RISULTATO, non una proposta.
 *  2. Le etichette sono una sola. Il ciclo dei fatti chiama `memory.add` e
 *     nient'altro: ogni fatto distillato diventa una memoria. EVENTO e TASK
 *     non sono un ramo poco frequente, sono un ramo che non c'è.
 *  3. Il piede «whisper-large-v3 · locale · it-IT» è falso su tutti e tre i
 *     campi: il modello è l'alias `eri-orecchie` (parakeet-cpp dietro
 *     pocket-tts-proxy), configurabile con STT_MODEL e non esposto al browser,
 *     e la lingua non è fissata — il prompt di analisi risponde nella lingua
 *     della trascrizione. Resta ciò che è vero e verificabile da qui: la
 *     trascrizione è locale.
 */
import { api } from '../api.js';
import { escHtml, toast, empty, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, n } from '../i18n.js';

let host = null;           // the recorder card
let rec = null, chunks = [];
let timerId = null, startedAt = 0;
let onSaved = () => {};

/** The card's markup (journal.js puts it at the top of the page). */
export function recorderHtml() {
  return `<section class="voce-card" aria-label="${escHtml(t('tab.voce.region'))}">
      <button type="button" id="rec-btn" class="voce-orb" aria-pressed="false" aria-label="${escHtml(t('tab.voce.mic_start'))}">
        ${orb(76, { mode: 'idle', nohalo: true })}
      </button>
      <div class="voce-main">
        <div class="voce-kicker">${escHtml(t('tab.voce.kicker'))}</div>
        <div id="rec-state" class="voce-state" role="status">${escHtml(t('tab.voce.idle'))}</div>
        <p class="voce-foot">${escHtml(t('tab.voce.footer'))}</p>
      </div>
      <!-- Upload stays: getUserMedia needs a secure context, and this dashboard
           is often opened in HTTP on the server's LAN address. -->
      <label class="voce-upload">${icon('upload', { size: 17 })}<span>${escHtml(t('tab.voce.upload'))}</span>
        <input id="diary-file" type="file" accept="audio/*" class="visually-hidden">
      </label>
      <div id="diary-result" class="voce-result" hidden></div>
    </section>`;
}

/** Wires the card. `saved()` runs after a note is filed (the list reloads). */
export function bindRecorder(el, saved) {
  host = el;
  onSaved = saved || (() => {});
  el.querySelector('#rec-btn').addEventListener('click', toggleRec);
  el.querySelector('#diary-file').addEventListener('change', e => {
    if (e.target.files[0]) upload(e.target.files[0]);
  });
}

function setOrb(mode) {
  const o = host && host.querySelector('#rec-btn eri-orb');
  if (o) o.setAttribute('mode', mode);
}

/* MediaRecorder is the fragile part (permissions, the browser's mimeType,
 * tracks to stop by hand or the mic LED stays on): the order of the calls is
 * the one that worked before the redesign. */
async function toggleRec() {
  if (rec) { rec.stop(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    rec = new MediaRecorder(stream); chunks = [];
    rec.ondataavailable = e => chunks.push(e.data);
    rec.onstop = () => {
      stream.getTracks().forEach(t2 => t2.stop());
      const blob = new Blob(chunks, { type: rec.mimeType });
      rec = null;
      setRecordingUi(false);
      upload(new File([blob], 'nota-vocale.webm', { type: blob.type }));
    };
    rec.start();
    setRecordingUi(true);
  } catch {
    toast(t('tab.voce.mic_unavailable'));
  }
}

function setRecordingUi(on) {
  const btn = host.querySelector('#rec-btn');
  const st = host.querySelector('#rec-state');
  btn.classList.toggle('recording', on);
  btn.setAttribute('aria-pressed', String(on));
  btn.setAttribute('aria-label', t(on ? 'tab.voce.mic_stop' : 'tab.voce.mic_start'));
  setOrb(on ? 'listening' : 'idle');
  clearInterval(timerId); timerId = null;
  if (!on) { if (st) st.textContent = t('tab.voce.idle'); return; }
  startedAt = Date.now();
  const tick = () => {
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    // mm:ss: two parts formatted with n() and joined by a colon, the duration
    // separator of both languages.
    const pad = v => n(v, { minimumIntegerDigits: 2, useGrouping: false });
    if (st) st.textContent = t('tab.voce.recording', { time: `${pad(Math.floor(sec / 60))}:${pad(sec % 60)}` });
  };
  tick();
  timerId = setInterval(tick, 1000);
}

async function upload(file) {
  const out = host.querySelector('#diary-result');
  const st = host.querySelector('#rec-state');
  out.hidden = true;
  setOrb('thinking');
  if (st) st.textContent = t('tab.voce.uploading');
  try {
    const b64 = await new Promise((ok, ko) => {
      const r = new FileReader();
      r.onload = () => ok(r.result.split(',')[1]); r.onerror = ko; r.readAsDataURL(file);
    });
    const res = await api('/v1/journal/audio',
      { body: { audio_b64: b64, filename: file.name, user_id: state.user, analyze: true } });
    renderResult(res);
    if (st) st.textContent = t('tab.voce.idle');
    setOrb('idle');
    onSaved();
  } catch (e) {
    setOrb('error');
    if (st) st.textContent = t('tab.voce.idle');
    out.hidden = false;
    out.innerHTML = empty(t('tab.voce.error', { message: e.message }));
    setTimeout(() => setOrb('idle'), 2400);
  }
}

/* No draft exists: POST /v1/journal/audio transcribes, files the entry and
 * stores the facts in one go, so this shows the RESULT, not a proposal. The
 * server stores at most five facts and says how many: showing more would
 * claim as filed something that is not. */
function renderResult(res) {
  const out = host.querySelector('#diary-result');
  const a = res.analysis || {};
  const stored = res.facts_stored ?? 0;
  const facts = (a.facts || []).slice(0, stored);
  out.hidden = false;
  out.innerHTML = `
    <p class="voce-transcript">${escHtml(res.transcript || '')}</p>
    ${a.summary ? `<p class="voce-summary">${escHtml(a.summary)}</p>` : ''}
    <div class="voce-tags">
      ${a.mood ? `<span class="voce-tag">${escHtml(a.mood)}</span>` : ''}
      ${(a.themes || []).map(th => `<span class="voce-tag">#${escHtml(th)}</span>`).join('')}
      ${(a.people || []).map(p => `<span class="voce-tag">${escHtml(p)}</span>`).join('')}
    </div>
    <div class="voce-extract">
      ${facts.map(f => `<div class="voce-fact"><span class="sbadge" data-tone="lilac">${escHtml(t('tab.voce.tag_memory'))}</span>
        <span class="voce-fact-text">${escHtml(f)}</span></div>`).join('')}
      <p class="voce-stored">${escHtml(t('tab.voce.stored', { count: stored, n: n(stored) }))}</p>
    </div>`;
}

// Kept so that an old link or a stored `sb-tab` of «voce» still lands
// somewhere: the section itself is now the top of Journal (app.js aliases it).
export async function init(el) {
  el.innerHTML = recorderHtml();
  bindRecorder(el, () => {});
}
export function refresh() {}
