// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Real-time voice conversation with ERI (brain-assist; until 2026-10-08 Hermes).
 * Full-screen overlay opened from the FAB: mic → energy VAD → parakeet STT
 * (/voice) → ERI (brain-assist, /assist/v1/chat/completions, OIDC identity) →
 * sentence-chunker → pocket-tts streaming → playback queue. Barge-in with tap.
 * Ephemeral history (RAM). Never LiteLLM: it buffers the audio.
 */
import { lookingAtNow, spaceHeader } from './space-state.js';
import { assistantName, voiceSystemPrompt, voiceChatTts, DEFAULT_ASSISTANT_NAME } from './assistant.js';
import { setEriMode } from './orb-ui.js';

// i18n.js needs a full DOM and the catalog (top-level await): loaded when the overlay opens, so the module stays importable in node tests.
let t = k => k;

/** Tells the page (the chat composer's orb) that the voice overlay opened or closed. */
function announce(open) {
  try { window.dispatchEvent(new CustomEvent('eri-voice-chat', { detail: { open } })); } catch { /* no window */ }
}

/** A clear sentence for a failed microphone start (never a raw exception). */
export function micErrorKey(e) {
  const n = e && e.name;
  if (n === 'NotAllowedError' || n === 'SecurityError' || n === 'PermissionDeniedError') return 'voice.err.denied';
  if (n === 'NotFoundError' || n === 'DevicesNotFoundError' || n === 'OverconstrainedError') return 'voice.err.nomic';
  if (n === 'NotReadableError' || n === 'AbortError') return 'voice.err.busy';
  return 'voice.err.generic';
}

let UI_LANG = '';
let SYSTEM = voiceSystemPrompt(DEFAULT_ASSISTANT_NAME, UI_LANG);
const TTS = voiceChatTts(typeof window !== 'undefined' ? window.SB_CONFIG : null);

const VAD_SILENCE_MS = 800;    // silence that closes the turn
const VAD_MIN_SPEECH_MS = 300; // minimum speech for the turn to be valid
const VAD_MAX_TURN_MS = 60000;
const CALIBRATE_MS = 700;      // campionamento rumore ambiente all'avvio ascolto

let overlay = null;

export async function openVoiceChat() {
  if (overlay) return;
  try { const m = await import('./i18n.js'); t = m.t; UI_LANG = m.lang; } catch { /* keys are shown as is */ }
  if (overlay) return;
  assistantName().then(name => {
    SYSTEM = voiceSystemPrompt(name, UI_LANG);
    const h = document.getElementById('vc-title');
    if (h) h.textContent = `${name.toUpperCase()} — ${t('voice.title').toUpperCase()}`;
  });
  overlay = document.createElement('div');
  overlay.id = 'vc-overlay';
  overlay.innerHTML = `
    <style>
      #vc-overlay { position:fixed;inset:0;z-index:2000;background:rgba(8,8,24,.97);
        display:flex;flex-direction:column;color:var(--text,#cbd5e1);
        padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom); }
      #vc-head { display:flex;align-items:center;padding:var(--s-3,12px) var(--s-4,16px); }
      #vc-close { margin-left:auto;background:none;border:1px solid var(--border,#333);
        color:inherit;border-radius:8px;padding:6px 14px;font-size:14px;cursor:pointer; }
      #vc-log { flex:1;overflow-y:auto;padding:0 var(--s-4,16px);display:flex;
        flex-direction:column;gap:8px; }
      .vc-msg { max-width:85%;padding:8px 12px;border-radius:12px;font-size:14px;line-height:1.45; }
      .vc-user { align-self:flex-end;background:rgba(56,189,248,.15);border:1px solid rgba(56,189,248,.3); }
      .vc-assistant { align-self:flex-start;background:var(--surface,#16162c);border:1px solid var(--border,#333); }
      #vc-stage { display:flex;flex-direction:column;align-items:center;gap:10px;
        padding:var(--s-4,16px) 0 calc(var(--s-4,16px) + 8px);cursor:pointer;user-select:none; }
      #vc-status { font-size:12px;letter-spacing:1.5px;color:var(--text-dim,#64748b);text-transform:uppercase; }
    </style>
    <div id="vc-head">
      <span id="vc-title" style="font-size:13px;letter-spacing:2px">ERI — ${t('voice.title').toUpperCase()}</span>
      <button id="vc-close" aria-label="${t('voice.close')}">✕ ${t('voice.close')}</button>
    </div>
    <div id="vc-log" aria-live="polite"></div>
    <div id="vc-stage">
      <eri-orb id="vc-orb" size="160" mode="idle" interactive rings core="0.42" aria-hidden="true"></eri-orb>
      <div id="vc-status" role="status">${t('voice.starting')}</div>
    </div>`;
  document.body.appendChild(overlay);
  announce(true);

  const session = new VoiceSession(overlay);
  overlay.querySelector('#vc-close').addEventListener('click', () => {
    session.destroy(); overlay.remove(); overlay = null; announce(false);
    setEriMode('idle');
  });
  overlay.querySelector('#vc-stage').addEventListener('click', () => session.bargeIn());

  if (!navigator.mediaDevices?.getUserMedia) {
    session.setState('error', t('voice.err.insecure'));
    return;
  }
  try {
    await session.start();
  } catch (e) {
    session.setState('error', t(micErrorKey(e)));
  }
}

export class VoiceSession {
  constructor(el) {
    this.el = el;
    this.history = [];
    this.state = 'idle';
    this.destroyed = false;
    this.abort = null;         // AbortController del turno LLM/TTS in corso
    this.playQueue = [];       // AudioBuffer in attesa
    this.playing = null;       // AudioBufferSourceNode attivo
    this.streamDone = true;
  }

  setState(s, label) {
    if (this.destroyed) return;
    this.state = s;
    const orb = this.el.querySelector('#vc-orb');
    const st = this.el.querySelector('#vc-status');
    // The ERI orb (js/orb.js) shows the state; every live orb of the shell too.
    const mode = ['listening', 'thinking', 'speaking', 'error'].includes(s) ? s : 'idle';
    if (orb) orb.setAttribute('mode', mode);
    setEriMode(mode);
    if (st) st.textContent = label || { listening: t('voice.listening'), thinking: t('voice.thinking'), speaking: t('voice.speaking'), error: t('voice.error') }[s] || s;
  }

  addMsg(role, text) {
    const log = this.el.querySelector('#vc-log');
    const div = document.createElement('div');
    div.className = `vc-msg ${role === 'user' ? 'vc-user' : 'vc-assistant'}`;
    div.textContent = text;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }

  // ── Setup audio ────────────────────────────────────────────────────────────
  async start() {
    if (this.destroyed) return;
    this.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    await this.audioCtx.resume();   // inside the user gesture (iOS)
    if (this.destroyed) return;     // closed while waiting: destroy() has already closed audioCtx
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    // Overlay closed while the permission was pending: destroy() didn't see
    // this stream, so the microphone has to be turned off here.
    if (this.destroyed) { stream.getTracks().forEach(t => t.stop()); return; }
    this.stream = stream;
    const src = this.audioCtx.createMediaStreamSource(this.stream);
    this.analyser = this.audioCtx.createAnalyser();
    this.analyser.fftSize = 1024;
    src.connect(this.analyser);
    this.mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
      .find(m => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || '';
    this.listen();
  }

  rms() {
    const buf = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(buf);
    let s = 0;
    for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i];
    return Math.sqrt(s / buf.length);
  }

  // ── Listening with VAD ───────────────────────────────────────────────────────
  listen() {
    if (this.destroyed) return;
    this.setState('listening');
    const chunks = [];
    const rec = new MediaRecorder(this.stream, this.mime ? { mimeType: this.mime } : {});
    this.rec = rec;
    rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      if (this.destroyed || this._cancelTurn) { this._cancelTurn = false; return; }
      if (speechMs < VAD_MIN_SPEECH_MS) { this.listen(); return; }
      this.handleTurn(new Blob(chunks, { type: this.mime || 'audio/webm' }));
    };
    rec.start();

    // threshold calibration on ambient noise, then 50ms VAD loop
    let threshold = 0.015, speechMs = 0, silenceMs = 0, elapsed = 0;
    const ambient = [];
    const t0 = performance.now();
    this.vadTimer = setInterval(() => {
      if (this.destroyed || this.state !== 'listening') return;
      const v = this.rms();
      const now = performance.now() - t0;
      if (now < CALIBRATE_MS) { ambient.push(v); return; }
      if (ambient.length) {
        const avg = ambient.reduce((a, b) => a + b, 0) / ambient.length;
        threshold = Math.max(avg * 2.5, 0.012);
        ambient.length = 0;
      }
      elapsed += 50;
      if (v > threshold) { speechMs += 50; silenceMs = 0; }
      else if (speechMs > 0) silenceMs += 50;
      if ((speechMs >= VAD_MIN_SPEECH_MS && silenceMs >= VAD_SILENCE_MS) || elapsed >= VAD_MAX_TURN_MS) {
        clearInterval(this.vadTimer);
        if (rec.state !== 'inactive') rec.stop();
      }
    }, 50);
  }

  stopListening(cancel = false) {
    clearInterval(this.vadTimer);
    this._cancelTurn = cancel;
    if (this.rec && this.rec.state !== 'inactive') this.rec.stop();
  }

  // ── Turno: STT → brain-assist stream → TTS queue ─────────────────────────────────
  async handleTurn(blob) {
    this.setState('thinking', 'trascrivo…');
    this.abort = new AbortController();
    try {
      const fd = new FormData();
      const ext = (this.mime || '').includes('mp4') ? 'm4a' : 'webm';
      fd.append('file', blob, `turn.${ext}`);
      fd.append('model', 'whisper-1');
      const r = await fetch('/voice/v1/audio/transcriptions', {
        method: 'POST', body: fd, signal: this.abort.signal });
      if (!r.ok) throw new Error(`STT HTTP ${r.status}`);
      const text = ((await r.json()).text || '').trim();
      if (!text || text.length < 2) { this.listen(); return; }

      this.addMsg('user', text);
      this.history.push({ role: 'user', content: text });
      await this.askAssist();
    } catch (e) {
      if (e.name === 'AbortError') return;
      this.setState('error', e.message);
      setTimeout(() => !this.destroyed && this.listen(), 2500);
    }
  }

  async askAssist() {
    this.setState('thinking');
    const msgEl = this.addMsg('assistant', '…');
    let full = '', sentenceBuf = '';
    this.streamDone = false;
    this.ttsChain = Promise.resolve();   // orders the TTS generations

    const flushSentence = (force = false) => {
      const s = sentenceBuf.trim();
      if (!s) return;
      if (!force && s.length < 20) return;
      sentenceBuf = '';
      this.enqueueTts(s);
    };

    try {
      const r = await fetch('/assist/v1/chat/completions', {
        method: 'POST', headers: { 'Content-Type': 'application/json', ...spaceHeader((lookingAtNow() || {}).id) },  // the space looked at (SPEC §131)
        signal: this.abort.signal,
        body: JSON.stringify({ model: 'eri', stream: true,
          messages: [{ role: 'system', content: SYSTEM }, ...this.history] }),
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
          if (!line.startsWith('data: ') || line === 'data: [DONE]') continue;
          let tok = '';
          try { tok = JSON.parse(line.slice(6)).choices?.[0]?.delta?.content || ''; } catch {}
          if (!tok) continue;
          full += tok; sentenceBuf += tok;
          msgEl.textContent = full;
          if (/[.!?…\n]["»)]?\s*$/.test(sentenceBuf)) flushSentence();
          else if (sentenceBuf.length > 220 && /[,;:]\s*$/.test(sentenceBuf)) flushSentence(true);
        }
      }
      flushSentence(true);
      this.streamDone = true;
      if (!full.trim()) { msgEl.remove(); this.listen(); return; }
      this.history.push({ role: 'assistant', content: full });
      this.maybeResume();   // if the TTS queue is already empty
    } catch (e) {
      if (e.name === 'AbortError') { msgEl.remove(); return; }
      msgEl.textContent = `(errore: ${e.message})`;
      this.streamDone = true;
      this.setState('error', e.message);
      setTimeout(() => !this.destroyed && this.listen(), 2500);
    }
  }

  // ── TTS + playback sequenziale ─────────────────────────────────────────────
  enqueueTts(sentence) {
    const signal = this.abort?.signal;
    this.ttsChain = this.ttsChain.then(async () => {
      if (this.destroyed || signal?.aborted) return;
      try {
        const r = await fetch('/voice/v1/audio/speech', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
          body: JSON.stringify({ model: TTS.model, voice: TTS.voice,
            input: sentence, response_format: 'wav' }) });
        if (!r.ok) throw new Error(`TTS HTTP ${r.status}`);
        const buf = await this.audioCtx.decodeAudioData(await r.arrayBuffer());
        if (signal?.aborted || this.destroyed) return;
        this.playQueue.push(buf);
        this.playNext();
      } catch (e) { if (e.name !== 'AbortError') console.warn('TTS:', e); }
    });
  }

  playNext() {
    if (this.playing || !this.playQueue.length || this.destroyed) return;
    this.setState('speaking');
    const buf = this.playQueue.shift();
    const srcNode = this.audioCtx.createBufferSource();
    srcNode.buffer = buf;
    srcNode.connect(this.audioCtx.destination);
    srcNode.onended = () => { this.playing = null; this.playNext(); this.maybeResume(); };
    this.playing = srcNode;
    srcNode.start();
  }

  maybeResume() {
    // go back to listening only when the stream is finished and there is no more audio
    if (!this.destroyed && this.streamDone && !this.playing && !this.playQueue.length
        && this.state !== 'listening') this.listen();
  }

  // ── Barge-in: tap mentre parla/pensa ───────────────────────────────────────
  bargeIn() {
    if (this.state === 'speaking' || this.state === 'thinking') {
      this.abort?.abort();
      this.playQueue.length = 0;
      try { this.playing?.stop(); } catch {}
      this.playing = null;
      this.streamDone = true;
      this.listen();
    }
  }

  destroy() {
    this.destroyed = true;
    setEriMode('idle');
    this.abort?.abort();
    this.stopListening(true);
    try { this.playing?.stop(); } catch {}
    this.playQueue.length = 0;
    this.stream?.getTracks().forEach(t => t.stop());
    this.audioCtx?.close().catch(() => {});
  }
}
